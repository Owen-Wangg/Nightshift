"""ns eval: measure the agent on a few fixture tasks (list, setup, run).

A task is a folder under evals/tasks/<id>/ with task.yaml, repo/ (what the agent sees), hidden/ (tests that
stay on this machine) and solution/ (a known-good change, used only by the repository's own tests).

`ns eval setup` publishes each repo/ as an orphan branch `eval/<id>` of a GitHub repository you own, because
`ns run` only sees what is on GitHub. `ns eval run` starts one background job per task on that branch, waits,
clones each pushed agent branch into a temporary folder, puts hidden/ over it, runs the task's test command and
prints a table plus a results JSON (schema_version 1). Nothing here invents a number: every figure comes from a
job's result.json or from the grading run.

The runner takes a backend (start, read, cancel, grade) so the tests need no AWS.
"""

from __future__ import annotations

import contextlib
import dataclasses
import json
import math
import os
import re
import shlex
import shutil
import signal
import statistics
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Protocol

from . import __version__
from .config import KrError
from .output import say

SCHEMA_VERSION = 1
DEFAULT_MAX_USD_TOTAL = 10.0
DEFAULT_PARALLEL = 4
DEFAULT_TIMEOUT_MIN = 20.0
MAX_FIXTURE_BYTES = 200 * 1024
MAX_PROMPT_CHARS = 600
GRADE_TIMEOUT_S = 120
POLL_SECONDS = 20.0
MAX_FIXTURE_VERSIONS = 20

_TASK_KEYS = {"id", "prompt", "test", "timeout_min", "max_usd", "tags", "protect"}
_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,48}$")
_BRANCH = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,119}$")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_FIXED_DATE = "2000-01-01T00:00:00+0000"


# ------------------------------------------------------------------ tasks


@dataclasses.dataclass(frozen=True)
class Task:
    id: str
    prompt: str
    test: str                      # run from the cloned branch root after hidden/ is copied in; {python} = this interpreter
    max_usd: float                 # per-task cap passed to ns run --max-usd (claude only)
    timeout_min: float = DEFAULT_TIMEOUT_MIN
    tags: tuple[str, ...] = ()
    protect: tuple[str, ...] = ()  # paths of repo/ the agent must leave byte-identical
    path: Path = Path(".")

    @property
    def short(self) -> str:
        return self.id.split("-")[0]


def _number(value, where: str, errors: list[str]) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        errors.append(f"{where} must be a number")
        return None
    try:
        number = float(value)
    except ValueError:
        errors.append(f"{where} must be a number, got {value!r}")
        return None
    if not math.isfinite(number) or number <= 0:
        errors.append(f"{where} must be a number above 0, got {value!r}")
        return None
    return number


def _safe_rel(entry: str) -> bool:
    parts = entry.replace("\\", "/").split("/")
    return bool(entry) and not entry.startswith(("/", "~")) and ".." not in parts and ":" not in entry


def _tree_files(root: Path) -> list[Path]:
    return sorted(p for p in root.rglob("*") if p.is_file() or p.is_symlink())


def _tree_size(root: Path) -> int:
    return sum(p.lstat().st_size for p in _tree_files(root))


def _check_dir(folder: Path, name: str, errors: list[str], must_have_files: bool = True) -> None:
    if not folder.is_dir():
        errors.append(f"{name}/ is missing")
        return
    files = _tree_files(folder)
    if must_have_files and not files:
        errors.append(f"{name}/ is empty")
    if any(p.is_symlink() for p in files):
        errors.append(f"{name}/ must not contain symbolic links")


def parse_task(folder: Path) -> Task:
    """One validated task from folder/task.yaml. Raises KrError naming the folder and every problem found."""
    from .flow import parse_manifest_text

    where = f"{folder.name}"
    try:
        text = (folder / "task.yaml").read_text(encoding="utf-8")
    except OSError as error:
        raise KrError(f"Task {where}: can't read task.yaml ({error.strerror or error}).") from error
    warnings: list = []
    data = parse_manifest_text(text, warnings)
    errors: list[str] = []
    if warnings:
        errors.append("task.yaml has a # that cuts a value; remove it or the text after it")
    if not isinstance(data, dict):
        raise KrError(f"Task {where}: task.yaml must be a mapping of keys to values.")
    for key in sorted(set(data) - _TASK_KEYS):
        errors.append(f"unknown key {key!r}")
    task_id = data.get("id")
    if not isinstance(task_id, str) or not _ID.match(task_id):
        errors.append("id must be lowercase letters, digits and '-' (for example t01-off-by-one)")
        task_id = where
    elif task_id != folder.name:
        errors.append(f"id {task_id!r} must equal the folder name {folder.name!r}")
    prompt = data.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        errors.append("prompt must be a non-empty string")
        prompt = ""
    elif "\n" in prompt or "\r" in prompt:
        errors.append("prompt must be a single line")
    elif len(prompt) > MAX_PROMPT_CHARS:
        errors.append(f"prompt is longer than {MAX_PROMPT_CHARS} characters")
    test = data.get("test")
    if not isinstance(test, str) or not test.strip():
        errors.append("test must be a non-empty command string")
        test = ""
    max_usd = _number(data.get("max_usd"), "max_usd", errors) or 0.0
    timeout = DEFAULT_TIMEOUT_MIN
    if "timeout_min" in data:
        timeout = _number(data["timeout_min"], "timeout_min", errors) or DEFAULT_TIMEOUT_MIN
    tags = data.get("tags", [])
    if not isinstance(tags, list) or not all(isinstance(t, str) and t for t in tags):
        errors.append("tags must be a list of words")
        tags = []
    protect = data.get("protect", [])
    if not isinstance(protect, list) or not all(isinstance(p, str) and _safe_rel(p) for p in protect):
        errors.append("protect must be a list of relative paths without '..'")
        protect = []
    _check_dir(folder / "repo", "repo", errors)
    _check_dir(folder / "hidden", "hidden", errors)
    if (folder / "solution").exists():
        _check_dir(folder / "solution", "solution", errors)
    if (folder / "repo").is_dir():
        if _tree_size(folder / "repo") > MAX_FIXTURE_BYTES:
            errors.append(f"repo/ is larger than {MAX_FIXTURE_BYTES // 1024} KB")
        if (folder / "repo" / "hidden").exists():
            errors.append("repo/ must not contain a 'hidden' entry (it would be replaced when grading)")
        for entry in protect:
            if not (folder / "repo" / entry).exists():
                errors.append(f"protect path {entry!r} does not exist in repo/")
    if errors:
        raise KrError(f"Task {where}: " + "; ".join(errors) + ".")
    return Task(task_id, prompt.strip(), test.strip(), max_usd, timeout, tuple(tags), tuple(protect), folder)


def load_tasks(eval_dir: Path) -> list[Task]:
    """Every task under eval_dir/tasks, sorted by id. Refuses an empty folder and duplicate ids."""
    root = eval_dir / "tasks"
    if not root.is_dir():
        raise KrError(f"No tasks folder at {root}.")
    folders = sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith("."))
    if not folders:
        raise KrError(f"{root} holds no task folders.")
    tasks = [parse_task(folder) for folder in folders]
    seen: set[str] = set()
    for task in tasks:
        if task.id in seen:
            raise KrError(f"Duplicate task id {task.id!r}.")
        seen.add(task.id)
    return tasks


def find_eval_dir(arg: str | None) -> Path:
    """--dir, else <git root of the current folder>/evals, else ./evals. The tasks live in a checkout."""
    if arg:
        found = Path(arg)
    else:
        top = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True, check=False)
        base = Path(top.stdout.strip()) if top.returncode == 0 and top.stdout.strip() else Path.cwd()
        found = base / "evals"
    if not (found / "tasks").is_dir():
        raise KrError(f"No evals/tasks folder at {found}. ns eval reads the tasks from a Nightshift checkout: "
                      "run it from there, or pass --dir PATH.")
    return found


def select_tasks(tasks: Sequence[Task], spec: str | None) -> list[Task]:
    """All tasks, or those named in a comma list. A name is a full id or its first part (t01)."""
    if not spec:
        return list(tasks)
    chosen: list[Task] = []
    for word in (w.strip() for w in spec.split(",")):
        if not word:
            raise KrError(f"--tasks has an empty item: {spec!r}.")
        found = [t for t in tasks if word in (t.id, t.short)]
        if not found:
            raise KrError(f"Unknown task {word!r}. `ns eval list` shows them: " + ", ".join(t.id for t in tasks))
        if found[0] not in chosen:
            chosen.append(found[0])
    return chosen


# ------------------------------------------------------------------ budget


def worst_case_usd(tasks: Sequence[Task]) -> float:
    """What the run can cost at most if every task reaches its own cap (an estimate: the cap itself is estimated)."""
    return round(sum(t.max_usd for t in tasks), 2)


def check_budget(tasks: Sequence[Task], engine: str, max_total: float, yes: bool) -> str:
    """The plan text to print, or a KrError that refuses the run before any job starts."""
    lines = [f"{len(tasks)} task(s) on engine {engine}: " + ", ".join(t.short for t in tasks)]
    if engine == "claude":
        worst = worst_case_usd(tasks)
        lines.append(f"Worst case: about ${worst:.2f} (each task is capped at its max_usd and the caps are estimates).")
        if worst > max_total:
            raise KrError("\n".join(lines) + f"\nRefusing: that is above --max-usd-total ${max_total:.2f}. "
                          "Run fewer tasks (--tasks) or raise the limit on purpose.")
    else:
        lines.append("Kiro jobs have no dollar cap and no dollar cost here: Kiro credits are capped in the Kiro account.")
    if not yes:
        raise KrError("\n".join(lines) + "\nRefusing to start without --yes (this spends real money on AWS). "
                      "Check the plan with --dry-run; add --yes to run it.")
    return "\n".join(lines)


# ------------------------------------------------------------------ fixtures on GitHub


def _git_env() -> dict[str, str]:
    env = dict(os.environ)
    env.update({"GIT_TERMINAL_PROMPT": "0", "GIT_AUTHOR_NAME": "ns-eval", "GIT_AUTHOR_EMAIL": "ns-eval@localhost",
                "GIT_COMMITTER_NAME": "ns-eval", "GIT_COMMITTER_EMAIL": "ns-eval@localhost",
                "GIT_AUTHOR_DATE": _FIXED_DATE, "GIT_COMMITTER_DATE": _FIXED_DATE})
    return env


def _git(*args: str, cwd: Path | None = None) -> str:
    if shutil.which("git") is None:
        raise KrError("git isn't installed or isn't on PATH.")
    done = subprocess.run(["git", *args], cwd=cwd, env=_git_env(), capture_output=True, text=True, check=False)
    if done.returncode != 0:
        tail = ((done.stderr or done.stdout).strip().splitlines() or ["no output"])[-1]
        raise KrError(f"git {args[0]} failed: {tail}"[:300])
    return done.stdout.strip()


def fixtures_remote(repo_arg: str | None) -> str:
    """A clone URL for --repo owner/name (or a GitHub URL). An existing local folder (a bare repository) is
    accepted too, which is how the tests run. There is no default: the fixtures go to a repository you name."""
    from .gitlocal import https_url, parse_github

    repo_arg = repo_arg or os.environ.get("NS_EVAL_REPO")
    if not repo_arg:
        raise KrError("Name the fixtures repository: --repo OWNER/NAME (a repository you own; "
                      "`ns eval setup` publishes the tasks there). $NS_EVAL_REPO works too.")
    parsed = parse_github(repo_arg)
    if parsed:
        return https_url(*parsed)
    if Path(repo_arg).is_dir():
        return str(Path(repo_arg).resolve())
    raise KrError(f"--repo must be owner/name or a GitHub URL, not {repo_arg!r}.")


@contextlib.contextmanager
def built_fixture(task: Task) -> Iterator[tuple[str, Path]]:
    """(commit sha, folder) of a one-commit repository holding only the task's repo/. The commit is
    deterministic (fixed author and date), so the same files always give the same sha."""
    with tempfile.TemporaryDirectory(prefix="ns-eval-fixture-") as tmp:
        work = Path(tmp) / "fixture"
        shutil.copytree(task.path / "repo", work, symlinks=True)
        base = ["-c", "core.autocrlf=false", "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null"]
        _git("init", "-q", cwd=work)
        _git(*base, "add", "--force", "-A", cwd=work)
        _git(*base, "commit", "-q", "-m", f"eval fixture {task.id}", cwd=work)
        yield _git("rev-parse", "HEAD", cwd=work), work


def remote_eval_heads(remote: str) -> dict[str, str]:
    """branch name -> sha for the eval/* branches of the remote."""
    out = _git("ls-remote", "--heads", remote, "refs/heads/eval/*")
    heads: dict[str, str] = {}
    for line in out.splitlines():
        sha, _, ref = line.partition("\t")
        if ref.startswith("refs/heads/"):
            heads[ref[len("refs/heads/"):]] = sha.strip()
    return heads


def _version_names(task: Task) -> list[str]:
    return [f"eval/{task.id}"] + [f"eval/{task.id}-v{n}" for n in range(2, MAX_FIXTURE_VERSIONS + 1)]


@dataclasses.dataclass(frozen=True)
class Fixture:
    branch: str
    commit: str


def publish_fixtures(tasks: Sequence[Task], remote: str) -> list[tuple[Task, Fixture, str]]:
    """Push each task's repo/ as the orphan branch eval/<id>. Never forces and never touches another branch:
    an identical branch is left alone ("unchanged"), a branch whose content differs is kept and the new content
    goes to the next free eval/<id>-vN name ("new version"). Returns (task, fixture, status) per task."""
    heads = remote_eval_heads(remote)
    done: list[tuple[Task, Fixture, str]] = []
    for task in tasks:
        with built_fixture(task) as (sha, folder):
            names = _version_names(task)
            match = next((n for n in names if heads.get(n) == sha), None)
            if match:
                done.append((task, Fixture(match, sha), "unchanged"))
                continue
            free = next((n for n in names if n not in heads), None)
            if free is None:
                raise KrError(f"Task {task.id}: {MAX_FIXTURE_VERSIONS} fixture versions exist already on the remote. "
                              "Delete old eval/* branches there.")
            _git("push", "-q", remote, f"{sha}:refs/heads/{free}", cwd=folder)
            heads[free] = sha
            done.append((task, Fixture(free, sha), "created" if free == names[0] else "new version"))
    return done


def resolve_fixtures(tasks: Sequence[Task], remote: str) -> dict[str, Fixture]:
    """The remote branch that holds exactly each task's current repo/. Refuses when one is missing or stale."""
    heads = remote_eval_heads(remote)
    found: dict[str, Fixture] = {}
    missing: list[str] = []
    for task in tasks:
        with built_fixture(task) as (sha, _):
            match = next((n for n in _version_names(task) if heads.get(n) == sha), None)
        if match:
            found[task.id] = Fixture(match, sha)
        else:
            missing.append(task.id)
    if missing:
        raise KrError("The fixtures repository has no matching branch for: " + ", ".join(missing)
                      + ". Publish them with: ns eval setup --repo OWNER/NAME")
    return found


# ------------------------------------------------------------------ grading (untrusted code runs here)


def grading_env(home: str) -> dict[str, str]:
    """The environment of the hidden-test run: a few harmless variables, no AWS, GitHub or other credentials,
    and a throwaway HOME. Not a sandbox: the agent's code still runs as you."""
    env = {"PATH": os.environ.get("PATH", os.defpath), "HOME": home, "TMPDIR": home, "LANG": "C.UTF-8",
           "PYTHONDONTWRITEBYTECODE": "1", "PYTHONHASHSEED": "0", "NO_COLOR": "1"}
    for name in ("SYSTEMROOT", "SYSTEMDRIVE"):  # a Windows interpreter does not start without them
        if os.environ.get(name):
            env[name] = os.environ[name]
    return env


def _run_limited(command: list[str], cwd: Path, env: Mapping[str, str], timeout: float) -> tuple[int | None, str]:
    """(exit code or None on timeout, output). The whole process group is killed on timeout."""
    kwargs = {"start_new_session": True} if os.name == "posix" else {}
    proc = subprocess.Popen(command, cwd=cwd, env=dict(env), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, errors="replace", **kwargs)
    try:
        out, _ = proc.communicate(timeout=timeout)
        return proc.returncode, out or ""
    except subprocess.TimeoutExpired:
        with contextlib.suppress(OSError):
            if os.name == "posix":
                os.killpg(proc.pid, signal.SIGKILL)
            else:
                proc.kill()
        out, _ = proc.communicate()
        return None, out or ""


def _lf(path: Path) -> bytes:
    """The file bytes with Windows line endings folded, so git's autocrlf cannot make a tree look edited."""
    return path.read_bytes().replace(b"\r\n", b"\n")


def _same_tree(a: Path, b: Path) -> bool:
    if a.is_file() or b.is_file():
        return a.is_file() and b.is_file() and not a.is_symlink() and _lf(a) == _lf(b)
    left = {p.relative_to(a).as_posix(): p for p in _tree_files(a)}
    right = {p.relative_to(b).as_posix(): p for p in _tree_files(b)}
    if left.keys() != right.keys():
        return False
    return all(not left[k].is_symlink() and not right[k].is_symlink() and _lf(left[k]) == _lf(right[k])
               for k in left)


def _clean(text: str, limit: int = 60) -> str:
    text = _CONTROL.sub(" ", str(text)).strip()
    return text if len(text) <= limit else text[:limit - 1] + "..."


def grade_branch(task: Task, clone_url: str, branch: str, timeout: float = GRADE_TIMEOUT_S) -> tuple[bool, str | None]:
    """Clone the agent's branch into a temporary folder, put hidden/ over it and run the task's test command.

    (True, None) when the command exits 0; else (False, one line why). What keeps it contained: a shallow clone
    with hooks disabled and no submodules, .git deleted before anything runs, hidden/ replaced wholesale, a
    scrubbed environment with a throwaway HOME, a time limit, and a temporary folder removed afterwards.
    It is not a sandbox: the agent's code runs as your user. Read docs/evals.md before running a fork's tasks."""
    if not _BRANCH.match(branch or "") or ".." in branch:
        return False, "unsafe branch name"
    with tempfile.TemporaryDirectory(prefix="ns-eval-grade-") as tmp:
        home = Path(tmp) / "home"
        home.mkdir()
        work = Path(tmp) / "work"
        env = {k: v for k, v in os.environ.items() if not k.startswith("AWS_")}
        env["GIT_TERMINAL_PROMPT"] = "0"
        try:
            clone = subprocess.run(
                ["git", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "-c", "core.symlinks=false",
                 "clone", "-q", "--depth", "1", "--no-recurse-submodules", "--single-branch", "--branch", branch,
                 "--", clone_url, str(work)],
                env=env, capture_output=True, text=True, check=False, timeout=120)
        except subprocess.TimeoutExpired:
            return False, "cloning the agent branch timed out"
        if clone.returncode != 0:
            return False, "could not clone the agent branch"
        shutil.rmtree(work / ".git", ignore_errors=True)
        for entry in task.protect:
            if not _same_tree(work / entry, task.path / "repo" / entry):
                return False, f"edited protected path {entry}"
        target = work / "hidden"
        if target.is_symlink() or target.is_file():
            target.unlink()
        elif target.exists():
            shutil.rmtree(target)
        shutil.copytree(task.path / "hidden", target)
        command = [sys.executable if word == "{python}" else word for word in shlex.split(task.test)]
        code, out = _run_limited(command, work, grading_env(str(home)), timeout)
        if code is None:
            return False, f"hidden tests timed out after {timeout:g}s"
        if code == 0:
            return True, None
        last = next((line for line in reversed(out.splitlines()) if line.strip()), "")
        return False, _clean("hidden tests failed" + (f": {last}" if last else ""))


# ------------------------------------------------------------------ one job's result.json


def _num(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value)


@dataclasses.dataclass(frozen=True)
class Outcome:
    exit_code: int | None = None
    branch: str | None = None
    reason: str | None = None
    cost_usd: float | None = None
    cost_source: str = "unknown"
    turns: int | None = None
    duration_s: float | None = None
    error: str | None = None        # no exit code: crashed, unreadable, or never reported


def parse_result(data, exit_code: int | None = None) -> Outcome:
    """The fields the eval keeps from a job's result.json. Anything missing or of the wrong type stays None:
    a Kiro job reports no cost and no turns, and the table shows `-` for them, never 0."""
    if not isinstance(data, dict):
        return Outcome(exit_code=exit_code)
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    cost = _num(usage.get("cost_usd"))
    source = "reported" if usage.get("cost_source") == "reported" and cost is not None else "unknown"
    turns = _num(usage.get("turns"))
    began, ended = _num(data.get("began_at")), _num(data.get("ended_at"))
    duration = ended - began if began is not None and ended is not None and ended >= began else None
    if duration is None and _num(usage.get("duration_ms")) is not None:
        duration = usage["duration_ms"] / 1000
    code = data.get("exit_code") if exit_code is None else exit_code
    branch = data.get("branch")
    reason = data.get("reason")
    return Outcome(
        exit_code=code if isinstance(code, int) and not isinstance(code, bool) else None,
        branch=_clean(branch, 120) if isinstance(branch, str) and branch else None,
        reason=_clean(reason, 80) if isinstance(reason, str) and reason else None,
        cost_usd=cost if source == "reported" else None, cost_source=source,
        turns=int(turns) if turns is not None else None, duration_s=duration)


# ------------------------------------------------------------------ the run


class Backend(Protocol):
    def start(self, task: Task, fixture_branch: str) -> tuple[str | None, str | None]:
        """(job id, None) or (None, why it was not started)."""

    def read(self, job_id: str) -> Outcome | None:
        """The finished job's outcome, or None while it runs."""

    def cancel(self, job_id: str) -> None: ...

    def grade(self, task: Task, branch: str) -> tuple[bool, str | None]: ...


@dataclasses.dataclass(frozen=True)
class TaskResult:
    id: str
    job_id: str | None
    passed: bool
    reason: str | None
    exit_code: int | None
    cost_usd: float | None
    cost_source: str
    turns: int | None
    duration_s: float | None
    branch: str | None
    fixture_branch: str
    fixture_commit: str


def score(task: Task, job_id: str | None, outcome: Outcome, backend: Backend, fixture: Fixture) -> TaskResult:
    """pass = exit 0, a pushed branch, no budget stop, and the hidden tests pass on that branch."""
    passed, reason = False, None
    if outcome.error:
        reason = _clean(outcome.error)
    elif outcome.exit_code is None:
        reason = "no exit code"
    elif outcome.reason == "budget-exceeded":
        reason = "budget-exceeded"
    elif outcome.exit_code != 0:
        reason = _clean(f"exit {outcome.exit_code}" + (f" ({outcome.reason})" if outcome.reason else ""))
    elif not outcome.branch:
        reason = "no branch pushed"
    else:
        passed, reason = backend.grade(task, outcome.branch)
    return TaskResult(task.id, job_id, passed, reason, outcome.exit_code, outcome.cost_usd, outcome.cost_source,
                      outcome.turns, outcome.duration_s, outcome.branch, fixture.branch, fixture.commit)


def run_eval(tasks: Sequence[Task], fixtures: Mapping[str, Fixture], backend: Backend, parallel: int = DEFAULT_PARALLEL,
             sleep: Callable[[float], None] = time.sleep, monotonic: Callable[[], float] = time.monotonic,
             poll: float = POLL_SECONDS, on_event: Callable[[str], None] = say) -> list[TaskResult]:
    """Start up to `parallel` jobs at once, poll them, score each as it ends, cancel and score `timeout` past
    the task's timeout_min. On Ctrl+C or any error the jobs still running are cancelled before it re-raises."""
    pending = list(tasks)
    active: dict[str, tuple[Task, float]] = {}   # job id -> (task, deadline)
    results: dict[str, TaskResult] = {}
    try:
        while pending or active:
            while pending and len(active) < parallel:
                task = pending.pop(0)
                fixture = fixtures[task.id]
                job_id, error = backend.start(task, fixture.branch)
                if job_id is None:
                    on_event(f"{task.short}: not started ({_clean(error or 'unknown error')})")
                    results[task.id] = score(task, None, Outcome(error=f"not started: {error or 'unknown'}"),
                                             backend, fixture)
                    continue
                on_event(f"{task.short}: started job {job_id[-4:]}")
                active[job_id] = (task, monotonic() + task.timeout_min * 60)
            for job_id, (task, deadline) in list(active.items()):
                outcome = backend.read(job_id)
                if outcome is None and monotonic() >= deadline:
                    backend.cancel(job_id)
                    outcome = Outcome(error=f"timeout after {task.timeout_min:g} min")
                if outcome is not None:
                    del active[job_id]
                    results[task.id] = score(task, job_id, outcome, backend, fixtures[task.id])
                    done = results[task.id]
                    on_event(f"{task.short}: {'pass' if done.passed else 'fail'}" + (f" ({done.reason})" if done.reason else ""))
            if pending or active:
                sleep(poll)
    except BaseException:
        for job_id in active:
            with contextlib.suppress(Exception):
                backend.cancel(job_id)
        raise
    return [results[t.id] for t in tasks]


# ------------------------------------------------------------------ report


def summarize(results: Sequence[TaskResult]) -> dict:
    passed = sum(1 for r in results if r.passed)
    priced = [r.cost_usd for r in results if r.cost_source == "reported" and r.cost_usd is not None]
    durations = [r.duration_s for r in results if r.duration_s is not None]
    turns = [r.turns for r in results if r.turns is not None]
    return {"passed": passed, "total": len(results),
            "pass_rate": round(passed / len(results), 4) if results else None,
            "cost_usd": round(sum(priced), 4) if priced else None, "unpriced": len(results) - len(priced),
            "median_duration_s": round(statistics.median(durations), 1) if durations else None,
            "median_turns": statistics.median(turns) if turns else None}


def build_results(results: Sequence[TaskResult], *, run_id: str, engine: str, model: str | None, repo: str,
                  started_at: str) -> dict:
    """The results JSON, schema_version 1. Keys are listed in docs/evals.md."""
    return {"schema_version": SCHEMA_VERSION, "run_id": run_id, "started_at": started_at, "engine": engine,
            "model": model, "nightshift_version": __version__, "fixtures_repo": repo, "runs_per_task": 1,
            "tasks": [dataclasses.asdict(r) for r in results], "summary": summarize(results)}


_TASK_FIELDS = {f.name for f in dataclasses.fields(TaskResult)}


def validate_results(data) -> list[str]:
    """Problems found in a results JSON (empty list when it is a valid schema_version 1 file)."""
    if not isinstance(data, dict):
        return ["not an object"]
    problems = [f"missing key {k!r}" for k in ("schema_version", "run_id", "engine", "tasks", "summary") if k not in data]
    if data.get("schema_version") != SCHEMA_VERSION:
        problems.append(f"schema_version must be {SCHEMA_VERSION}")
    tasks = data.get("tasks")
    if not isinstance(tasks, list):
        return problems + ["tasks must be a list"]
    for item in tasks:
        if not isinstance(item, dict) or set(item) != _TASK_FIELDS:
            problems.append(f"task entry has wrong keys: {item!r}"[:120])
    if not problems and isinstance(data["summary"], dict):
        expected = summarize([TaskResult(**item) for item in tasks])
        if data["summary"] != expected:
            problems.append("summary does not match the tasks")
    return problems


def _cost_cell(r: TaskResult) -> str:
    return f"~${r.cost_usd:.2f}" if r.cost_source == "reported" and r.cost_usd is not None else "-"


def _time_cell(seconds: float | None) -> str:
    if seconds is None or seconds < 0:
        return "-"
    seconds = int(seconds)
    return f"{seconds}s" if seconds < 60 else f"{seconds // 60}m{seconds % 60:02d}s"


def format_table(data: Mapping) -> str:
    """TASK RESULT COST TIME TURNS WHY, then totals and the plain caveats. `-` is unknown, never zero."""
    rows = [("TASK", "RESULT", "COST", "TIME", "TURNS", "WHY")]
    for item in data["tasks"]:
        r = TaskResult(**item)
        rows.append((r.id, "pass" if r.passed else "fail", _cost_cell(r), _time_cell(r.duration_s),
                     "-" if r.turns is None else str(r.turns), r.reason or ""))
    widths = [max(len(row[i]) for row in rows) for i in range(5)]
    lines = ["  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row[:5])) + "  " + row[5] for row in rows]
    s = data["summary"]
    total = f"~${s['cost_usd']:.2f}" if s["cost_usd"] is not None else "-"
    if s["cost_usd"] is not None and s["unpriced"]:
        total += f" ({s['unpriced']} task(s) unpriced)"
    elif s["cost_usd"] is None and s["total"]:
        total += " (cost not measurable for this engine)"
    lines += ["", (f"passed {s['passed']}/{s['total']}   cost {total}   engine {data['engine']}"
              f"   model {data.get('model') or 'default'}   run {data['run_id']}"),
              "A few tasks and one run each is a smoke test, not a benchmark. Cost is estimated from tokens."]
    return "\n".join(line.rstrip() for line in lines)


def write_results(data: dict, out: str | None, eval_dir: Path) -> Path:
    """Write the JSON (and, beside it, the table as .txt). Default: evals/results/<run-id>.json."""
    path = Path(out) if out else eval_dir / "results" / f"{data['run_id']}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    path.with_suffix(".txt").write_text(format_table(data) + "\n", encoding="utf-8")
    return path


def format_list(tasks: Sequence[Task]) -> str:
    rows = [("TASK", "MAX USD", "TIMEOUT", "TAGS")]
    rows += [(t.id, f"{t.max_usd:.2f}", f"{t.timeout_min:g} min", ",".join(t.tags)) for t in tasks]
    widths = [max(len(row[i]) for row in rows) for i in range(3)]
    lines = ["  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row[:3])) + "  " + row[3] for row in rows]
    lines.append(f"\n{len(tasks)} task(s); worst case if every task reaches its cap: ${worst_case_usd(tasks):.2f}")
    return "\n".join(line.rstrip() for line in lines)


# ------------------------------------------------------------------ the real backend (AWS) and the commands


class AgentCoreBackend:
    """Starts jobs with the same helper as `ns run --bg`, reads them from S3 (no session needed), cancels with
    `ns cancel` and grades on this machine."""

    def __init__(self, ctx, repo_arg: str, clone_url: str, engine: str, model: str | None, new_session: bool):
        from .flow import S3Reader

        self.ctx, self.repo_arg, self.clone_url = ctx, repo_arg, clone_url
        self.engine, self.model, self.new_session = engine, model, new_session
        self.reader = S3Reader(ctx.s3(), ctx.cfg.bucket, ctx.cfg.developer, log_waits=0)  # the log is not needed

    def start(self, task: Task, fixture_branch: str) -> tuple[str | None, str | None]:
        from . import commands as c

        try:
            _, job_id = c._run_job(self.ctx, task.prompt, self.repo_arg, fixture_branch, self.model, True,
                                   self.new_session, False, "qa", engine=self.engine,
                                   max_usd=task.max_usd if self.engine == "claude" else None)
        except KrError as error:
            return None, str(error).splitlines()[0]
        return job_id, None

    def read(self, job_id: str) -> Outcome | None:
        from . import commands as c
        from .aws import job_prefix

        done = self.reader.read(job_id)
        if done is None:
            return None
        if done.exit_code is None:
            return Outcome(error=done.error or "no exit code")
        prefix = job_prefix(self.ctx.cfg.developer, job_id)
        try:
            data = json.loads(c._s3_first(self.ctx.s3(), self.ctx.cfg.bucket, prefix, ("result-live", "result.json")) or "")
        except ValueError:
            data = None
        return parse_result(data, done.exit_code)

    def cancel(self, job_id: str) -> None:
        from .extras import cmd_cancel

        with contextlib.suppress(KrError):
            cmd_cancel(self.ctx, job_id)

    def grade(self, task: Task, branch: str) -> tuple[bool, str | None]:
        return grade_branch(task, self.clone_url, branch)


def _run_id(now: float | None = None) -> str:
    return time.strftime("%Y%m%d-%H%M%S", time.gmtime(now))


def cmd_eval(args) -> int:
    """Dispatch for `ns eval list|setup|run` (args from cli.py)."""
    eval_dir = find_eval_dir(args.dir)
    tasks = select_tasks(load_tasks(eval_dir), args.tasks)
    if args.action == "list":
        print(format_list(tasks))
        return 0
    remote = fixtures_remote(args.repo)
    if args.action == "setup":
        for task, fixture, status in publish_fixtures(tasks, remote):
            say(f"{task.id}: {status} ({fixture.branch}, {fixture.commit[:10]})")
        say("Fixtures are ready. Next: ns eval run --repo " + (args.repo or "OWNER/NAME") + " --dry-run")
        return 0
    return _cmd_run(args, tasks, eval_dir, remote)


def _cmd_run(args, tasks: list[Task], eval_dir: Path, remote: str) -> int:
    from . import commands as c
    from .config import resolve_engine

    engine = resolve_engine(args.engine)
    plan = check_budget(tasks, engine, args.max_usd_total, args.yes or args.dry_run)
    fixtures = resolve_fixtures(tasks, remote)
    say(plan)
    if args.dry_run:
        say("Dry run: nothing was started.")
        return 0
    ctx = c.Context(args.profile, args.region)
    engine, model = c.engine_and_model(engine, args.model, ctx.cfg)
    repo_arg = args.repo or os.environ.get("NS_EVAL_REPO") or ""
    spec = c.resolve_repo(ctx, repo_arg)  # the agent pushes to your fork when the fixtures repository is not yours
    backend = AgentCoreBackend(ctx, repo_arg, spec.fork or spec.upstream, engine, model, args.new_session)
    started_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    results = run_eval(tasks, fixtures, backend, args.parallel)
    data = build_results(results, run_id=_run_id(), engine=engine, model=model, repo=spec.slug, started_at=started_at)
    path = write_results(data, args.out, eval_dir)
    print(format_table(data))
    say(f"\nResults: {path}")
    say("Sessions and agent branches are left as they are. Stop sessions with: ns stop --all")
    return 0
