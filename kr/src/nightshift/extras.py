"""Small extra commands: ns whoami, ns cancel, ns status filters, ns completion, local-change preflight."""

from __future__ import annotations

import re
import shlex
import time

from .config import KrError
from .output import say

JOB_ID = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,63}\Z")  # same rule as kiro/kr-remote
JOBS_DIR = "/mnt/s3files/jobs"


# ------------------------------------------------------------------ ns whoami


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


# ------------------------------------------------------------------ ns cancel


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


def _exit_code_in_s3(ctx, job_id: str) -> bool:
    """True when the job's exit code is already in S3, so no shell is needed. Any S3 problem means False
    and the session path decides, as before."""
    from botocore.exceptions import BotoCoreError, ClientError

    from .aws import job_prefix, read_exit_code
    from .commands import _s3_get

    try:
        s3 = ctx.s3()
        bucket = ctx.cfg.bucket
        code, _ = read_exit_code(lambda key: _s3_get(s3, bucket, key), job_prefix(ctx.cfg.developer, job_id))
    except (BotoCoreError, ClientError, KrError, AttributeError):
        return False
    return bool(code)


def cmd_cancel(ctx, job_ref: str | None) -> int:
    """Stop one job and leave the rest of the session alone."""
    from .sessions import session_ended

    job = ctx.state.find_job(job_ref)
    if session_ended(ctx.state, job.session, ctx.cfg.idle_timeout, time.time()):
        say(f"Job {job.id[-4:]}: its session has ended, so nothing is running. "
            "ns did not start a session to check.")
        return 0
    if _exit_code_in_s3(ctx, job.id):
        say(f"Job {job.id[-4:]} had already finished.")
        return 0
    with ctx.tool_session(job.session) as remote:
        _, out = remote.run(cancel_script(job.id))
    if "KR_CANCELLED" in out:
        say(f"Sent SIGTERM to job {job.id[-4:]}. It saves its work and finishes with exit 143 within seconds. "
            f"Check with: ns status")
        return 0
    if "KR_FINISHED" in out:
        say(f"Job {job.id[-4:]} had already finished.")
        return 0
    if "KR_NOT_RUNNING" in out:
        say(f"Job {job.id[-4:]} is not running on this session (already stopped, or it never started).")
        return 0
    raise KrError(f"Couldn't tell whether job {job.id[-4:]} was cancelled. Output:\n{out.strip()[-500:]}")


# ------------------------------------------------------------------ ns status --running / --failed

def job_matches(job: dict, running: bool, failed: bool) -> bool:
    """True when a job record is wanted by --running / --failed. Works on the structured record."""
    state = str(job.get("state") or "")
    if state.startswith("finished:"):
        state = state.replace("finished:", "exit ")
    return (running and state in ("running", "stale")) or (
        failed and (state == "stopped" or (state.startswith("exit ") and state != "exit 0")))


def cmd_status(ctx, running: bool = False, failed: bool = False, as_json: bool = False) -> int:
    """ns status, narrowed to running and/or failed jobs among the ones it lists."""
    from . import commands as c

    if not (running or failed):
        return c.cmd_status(ctx, as_json=as_json) if as_json else c.cmd_status(ctx)
    what = " or ".join(name for name, on in (("running", running), ("failed", failed)) if on)
    hidden = []  # stale jobs a --failed-only listing leaves out (they may still be running)

    def select(job: dict) -> bool:
        if job_matches(job, running, failed):
            return True
        if failed and not running and job.get("state") == "stale":
            hidden.append(job)
        return False

    code = c.cmd_status(ctx, select=select, as_json=as_json,
                        none_note=f"No {what} jobs among the latest ones. Plain `ns status` lists all.")
    if hidden:
        say(f"{len(hidden)} stale job(s) not shown: no recent heartbeat, so they may still be running. "
            "`ns status --running` includes them.")
    return code


# ------------------------------------------------------------------ ns completion


def completion_script(shell: str, commands: dict[str, list[str]], values: dict[str, list[str]] | None = None) -> str:
    """A completion script for bash or zsh.

    commands maps a command path to the options and fixed words that complete after it: "run",
    "admin" (its subcommands) and "admin deploy-base" for a nested command. The key "" holds the
    top-level options (--help, --version). values maps "path --flag" to that flag's choices."""
    if shell not in ("bash", "zsh"):
        raise KrError("Supported shells: bash, zsh.")
    values = values or {}
    top = sorted({path.split()[0] for path in commands if path})
    top_words = sorted(set(top) | set(commands.get("", [])))

    def case(label: str, words: list[str]) -> str:
        pattern = f'"{label}"' if " " in label else label
        return f"    {pattern}) opts=\"{' '.join(sorted(words))}\";;"

    cases = "\n".join(case(path, options) for path, options in sorted(commands.items()) if path)
    nested = sorted(path for path in commands if " " in path)
    nested_check = "".join(f'      "{path}") key="{path}";;\n' for path in nested)
    value_cases = "".join(f'    "{key}") opts="{" ".join(sorted(choices))}";;\n'
                          for key, choices in sorted(values.items()) if key)
    script = (
        "_kr_complete() {\n"
        "  local cur=\"${COMP_WORDS[COMP_CWORD]}\" prev=\"\" key opts=\"\"\n"
        "  [ \"$COMP_CWORD\" -ge 1 ] && prev=\"${COMP_WORDS[COMP_CWORD-1]}\"\n"
        "  if [ \"$COMP_CWORD\" -eq 1 ]; then\n"
        f"    COMPREPLY=($(compgen -W \"{' '.join(top_words)}\" -- \"$cur\")); return\n"
        "  fi\n"
        "  key=\"${COMP_WORDS[1]}\"\n"
        "  if [ \"$COMP_CWORD\" -gt 2 ]; then\n"
        "    case \"$key ${COMP_WORDS[2]}\" in\n"
        f"{nested_check}"
        "      *) ;;\n"
        "    esac\n"
        "  fi\n"
        "  case \"$key $prev\" in\n"
        f"{value_cases}"
        "    *) opts=\"\";;\n"
        "  esac\n"
        "  if [ -n \"$opts\" ]; then\n"
        "    COMPREPLY=($(compgen -W \"$opts\" -- \"$cur\")); return\n"
        "  fi\n"
        "  case \"$key\" in\n"
        f"{cases}\n"
        "    *) opts=\"\";;\n"
        "  esac\n"
        "  COMPREPLY=($(compgen -W \"$opts\" -- \"$cur\"))\n"
        "}\n"
        "complete -F _kr_complete kr ns night\n"
    )
    if shell == "zsh":
        # bashcompinit's `complete` needs compdef, which exists only after compinit has run.
        script = ("(( $+functions[compdef] )) || { autoload -U +X compinit && compinit; }\n"
                  "autoload -U +X bashcompinit && bashcompinit\n") + script
    return script


# ------------------------------------------------------------------ preflight for ns run / ns fan


def local_changes_warning(cwd=None) -> str | None:
    """One line when the current checkout has uncommitted or unpushed work, which `ns run` can't see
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
    return (f"Warning: you have {' and '.join(parts)}. They are not sent: the agent works from the GitHub copy of "
            "the branch. Push first, or use `ns exec` to run a command on your local changes.")


def warn_local_changes(repo_arg: str | None) -> None:
    """Print the warning for an auto-detected repository (--repo means the user chose another one)."""
    if repo_arg:
        return
    message = local_changes_warning()
    if message:
        say(message)


_MIGRATED_NOTE = "MIGRATED"


def _skip_in_migration(name: str) -> bool:
    """Lock files, quarantined .bad files, leftovers of atomic writes and our own note are never copied."""
    return name == _MIGRATED_NOTE or ".lock" in name or ".bad" in name or name.endswith(".tmp")


def cmd_migrate(apply: bool) -> int:
    """Copy ~/.kiro-remote to ~/.nightshift. Dry run unless apply; never deletes or changes the old files."""
    import os

    from .config import atomic_write, atomic_write_bytes, legacy_config_dir, new_config_dir

    old, new = legacy_config_dir(), new_config_dir()
    if os.environ.get("KR_CONFIG_DIR"):
        say(f"Note: KR_CONFIG_DIR is set ({os.environ['KR_CONFIG_DIR']}), so ns reads that folder, not {new}. "
            f"The copy below fills {new} only; unset KR_CONFIG_DIR to use it.")
    if not old.is_dir():
        say(f"Nothing to migrate: {old} does not exist.")
        return 0
    files = sorted(p for p in old.rglob("*") if p.is_file() and not p.is_symlink() and not _skip_in_migration(p.name))
    todo: list = []  # (source, target) pairs that still need copying
    same: list = []
    differ: list = []
    for src in files:
        target = new / src.relative_to(old)
        if target.is_file():
            (same if target.read_bytes() == src.read_bytes() else differ).append(target)
        else:
            todo.append((src, target))
    conflict = new / "config.json"
    if conflict in differ:
        raise KrError(f"{conflict} already exists and differs from {old / 'config.json'}. Nothing was copied. "
                      "Compare the two files, keep the one you want in ~/.nightshift (or remove the other by hand), "
                      "then run `ns migrate` again.")
    for src, target in todo:
        say(f"{'copy' if apply else 'would copy'}: {src} -> {target}")
    for target in differ:
        say(f"keep (already in {new} and different, not overwritten): {target}")
    note = old / _MIGRATED_NOTE
    if apply:
        try:
            for src, target in todo:
                atomic_write_bytes(target, src.read_bytes(), os.stat(src).st_mode & 0o777)
        except OSError as error:
            raise KrError(f"Couldn't copy to {new}: {error}. Check that the folder is writable, then run "
                          "`ns migrate --apply` again.") from error
        todo_note = False
        if not note.exists():
            try:
                atomic_write(note, f"Settings were copied to {new} by `ns migrate`. This folder is no longer used once "
                                   f"{new} exists, and ns never deletes it; you may remove it yourself.\n")
                todo_note = True
            except OSError as error:  # a read-only old folder: the copy itself worked
                say(f"Note: {old} is read-only, so no note was left there ({error.strerror or error}).")
        if not todo and not todo_note:
            say(f"Already migrated: {new} has every file from {old}. Nothing changed.")
        else:
            say(f"Copied {len(todo)} file(s) to {new}. {old} was left untouched except for a {_MIGRATED_NOTE} note.")
    elif not todo and note.exists():
        say(f"Already migrated: {new} has every file from {old}. Nothing to change.")
    else:
        say(f"Dry run: {len(todo)} file(s) would be copied. Run `ns migrate --apply` to copy them.")
    say("No AWS calls were made: stack names, the bucket and the runtime are unchanged.")
    return 0
