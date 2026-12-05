"""Small extra commands: kr whoami, kr cancel, kr status filters, kr completion, local-change preflight."""

from __future__ import annotations

import contextlib
import io
import re
import shlex
import time

from .config import KrError, progress_stream

JOB_ID = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")  # same rule as kiro/kr-remote
JOBS_DIR = "/mnt/s3files/jobs"


def say(message: str = "") -> None:
    print(message, file=progress_stream(), flush=True)


# ------------------------------------------------------------------ kr whoami


def cmd_whoami(ctx) -> int:
    """Print what this machine's kr will use. Reads local files only; no AWS call."""
    import os

    cfg = ctx.cfg
    env_profile = os.environ.get("AWS_PROFILE")
    profile = env_profile or cfg.profile or "(default credentials)"
    if env_profile and cfg.profile and env_profile != cfg.profile:
        profile += f"  ($AWS_PROFILE overrides the saved profile '{cfg.profile}')"
    session = ctx.state.session
    rows = [("developer", cfg.developer), ("github user", cfg.github_user), ("aws profile", profile),
            ("region", cfg.region), ("prefix", cfg.prefix), ("stack", cfg.stack), ("bucket", cfg.bucket),
            ("runtime", cfg.runtime_arn), ("idle timeout", f"{cfg.idle_timeout} s"),
            ("session", f"...{session[-6:]}" if session else "(none)")]
    for label, value in rows:
        print(f"{label:<13} {value}")
    return 0


# ------------------------------------------------------------------ kr cancel


def cancel_script(job_id: str, jobs_dir: str = JOBS_DIR) -> str:
    """A shell script that sends SIGTERM to the job's runner (`kr-remote _run <job>`). The runner then
    stops the job's process group, saves its work and writes exit_code 143 itself."""
    if not JOB_ID.match(job_id):
        raise KrError(f"Not a valid job ID: {job_id!r}.")
    d = shlex.quote(f"{jobs_dir}/{job_id}")
    return (
        f"d={d}\n"
        'if [ -s "$d/exit_code" ]; then echo KR_FINISHED; exit 0; fi\n'
        'read -r pid boot < "$d/pid" 2>/dev/null\n'
        'case "$pid" in ""|*[!0-9]*) echo KR_NOT_RUNNING; exit 0;; esac\n'
        f'if tr "\\0" " " < "/proc/$pid/cmdline" 2>/dev/null | grep -q -- "_run.*{job_id}"; then\n'
        '  kill -TERM "$pid" && echo KR_CANCELLED; exit 0\n'
        "fi\n"
        "echo KR_NOT_RUNNING\n"
    )


def cmd_cancel(ctx, job_ref: str | None) -> int:
    """Stop one job and leave the rest of the session alone."""
    from .sessions import session_ended

    job = ctx.state.find_job(job_ref)
    if session_ended(ctx.state, job.session, ctx.cfg.idle_timeout, time.time()):
        say(f"Job {job.id[-4:]}: its session has ended, so nothing is running. "
            "kr did not start a session to check.")
        return 0
    with ctx.tool_session(job.session) as remote:
        _, out = remote.run(cancel_script(job.id))
    if "KR_CANCELLED" in out:
        say(f"Sent SIGTERM to job {job.id[-4:]}. It saves its work and finishes with exit 143 within seconds. "
            f"Check with: kr status")
        return 0
    if "KR_FINISHED" in out:
        say(f"Job {job.id[-4:]} had already finished.")
        return 0
    if "KR_NOT_RUNNING" in out:
        say(f"Job {job.id[-4:]} is not running on this session (already stopped, or it never started).")
        return 0
    raise KrError(f"Couldn't tell whether job {job.id[-4:]} was cancelled. Output:\n{out.strip()[-500:]}")


# ------------------------------------------------------------------ kr status --running / --failed

_ROW = re.compile(r"^.{6} (running|stale|stopped|exit -?\d+)\s")


def filter_status_lines(lines: list[str], running: bool, failed: bool) -> tuple[list[str], int]:
    """Keep the table rows that match, and every other line. Returns (lines, matching row count)."""
    kept, matches = [], 0
    for line in lines:
        row = _ROW.match(line)
        if row is None:
            kept.append(line)
            continue
        state = row.group(1)
        wanted = (running and state == "running") or (
            failed and (state == "stopped" or (state.startswith("exit ") and state != "exit 0")))
        if wanted:
            kept.append(line)
            matches += 1
    return kept, matches


def cmd_status(ctx, running: bool = False, failed: bool = False) -> int:
    """kr status, narrowed to running and/or failed jobs among the ones it lists."""
    from . import commands as c

    if not (running or failed):
        return c.cmd_status(ctx)
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        rc = c.cmd_status(ctx)
    lines, matches = filter_status_lines(buffer.getvalue().splitlines(), running, failed)
    if matches == 0:
        lines = [line for line in lines if not line.startswith("JOB ")]
    print("\n".join(lines), flush=True)
    if matches == 0:
        what = " or ".join(name for name, on in (("running", running), ("failed", failed)) if on)
        say(f"No {what} jobs among the latest ones. Plain `kr status` lists all.")
    return rc


# ------------------------------------------------------------------ kr completion


def completion_script(shell: str, commands: dict[str, list[str]]) -> str:
    """A completion script for bash or zsh. commands maps each subcommand to its options."""
    if shell not in ("bash", "zsh"):
        raise KrError("Supported shells: bash, zsh.")
    cases = "\n".join(f"    {name}) opts=\"{' '.join(sorted(options))}\";;" for name, options in sorted(commands.items()))
    script = (
        "_kr_complete() {\n"
        "  local cur=\"${COMP_WORDS[COMP_CWORD]}\" opts\n"
        "  if [ \"$COMP_CWORD\" -eq 1 ]; then\n"
        f"    COMPREPLY=($(compgen -W \"{' '.join(sorted(commands))}\" -- \"$cur\")); return\n"
        "  fi\n"
        "  case \"${COMP_WORDS[1]}\" in\n"
        f"{cases}\n"
        "    *) opts=\"\";;\n"
        "  esac\n"
        "  COMPREPLY=($(compgen -W \"$opts\" -- \"$cur\"))\n"
        "}\n"
        "complete -F _kr_complete kr\n"
    )
    if shell == "zsh":
        script = "autoload -U +X bashcompinit && bashcompinit\n" + script
    return script


# ------------------------------------------------------------------ preflight for kr run / kr fan


def local_changes_warning(cwd=None) -> str | None:
    """One line when the current checkout has uncommitted or unpushed work, which `kr run` can't see
    (it clones from GitHub). None when clean, when there is no upstream branch, or when git fails."""
    from .gitlocal import _git

    try:
        dirty = bool(_git("status", "--porcelain", cwd=cwd, check=False))
        ahead = _git("rev-list", "--count", "@{u}..HEAD", cwd=cwd, check=False)
    except (KrError, OSError):
        return None
    unpushed = int(ahead) if ahead.isdigit() else 0
    if not dirty and not unpushed:
        return None
    parts = []
    if dirty:
        parts.append("uncommitted changes")
    if unpushed:
        parts.append(f"{unpushed} unpushed commit(s)")
    return (f"Warning: you have {' and '.join(parts)}. They are not sent: Kiro works from the GitHub copy of "
            "the branch. Push first, or use `kr exec` to run a command on your local changes.")


def warn_local_changes(repo_arg: str | None) -> None:
    """Print the warning for an auto-detected repository (--repo means the user chose another one)."""
    if repo_arg:
        return
    message = local_changes_warning()
    if message:
        say(message)
