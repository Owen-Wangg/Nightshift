"""ns merge: merge many agent/* branches into one integration branch with a deterministic script.

One `ns exec` style job runs merge_remote.py on the VM (no LLM): precheck, order, merge, test, push.
This module builds that job, follows it, reads KR_MERGE_RESULT from its log and prints the report.
With --resolve and conflicts left, it starts one `ns run` agent on the integration branch.
"""

from __future__ import annotations

import base64
import contextlib
import json
import shlex
import sys
import time
import zlib
from pathlib import Path

from . import merge_remote as mr
from .config import KrError
from .merge_remote import match_branches, order_branches, parse_result, union_ok  # noqa: F401 - the tested API
from .output import say

DEFAULT_BASE = "main"

# What `ns merge` exits with. 0 and 1 are kr's usual ones (1 also when the merge could not run: existing --into, no match, rejected push); 7, 8 and 9 come from the merge script.
EXIT_CONFLICTS = mr.EXIT_CONFLICTS  # 7: branches were left in conflict
EXIT_REFUSED = mr.EXIT_REFUSED      # 8: a merge would have committed conflict markers
EXIT_TESTS = mr.EXIT_TESTS          # 9: the tests failed on the integration branch, nothing was pushed


def check_into(into: str) -> str:
    if not mr.INTO_PATTERN.match(into) or into in mr.PROTECTED:
        raise KrError(f"--into must be agent/integration-NAME or integration/NAME, not {into!r}.")
    return into


def default_into() -> str:
    return "agent/integration-merge-" + time.strftime("%Y%m%d-%H%M%S", time.gmtime())


def check_patterns(patterns: list[str]) -> list[str]:
    if not patterns:
        raise KrError("Name at least one branch or glob, for example: ns merge 'agent/office-*'.")
    for pattern in patterns:
        if not mr.BRANCH_PATTERN.match(pattern) or ".." in pattern:
            raise KrError(f"{pattern!r} is not a usable branch name or glob.")
    return patterns


def build_command(remote: str, base: str, into: str, patterns: list[str], test: str | None = None,
                  push_partial: bool = False, flow_nonce: str | None = None) -> str:
    """The shell command of the exec job: the merge script (compressed) run by the VM's python3."""
    source = zlib.compress(Path(mr.__file__).read_bytes().replace(b"\r\n", b"\n"), 9)
    payload = base64.b64encode(source).decode("ascii")
    args = ["--remote", remote, "--into", into]
    if base:
        args += ["--base", base]
    if test:
        args += ["--test", test]
    if push_partial:
        args.append("--push-partial")
    if flow_nonce is not None:
        args += ["--flow", "--nonce", flow_nonce]
    args += ["--", *patterns]
    first = "# ns merge " + into + ": " + " ".join(patterns)
    loader = ("import base64,sys,zlib;sys.argv[0]='kr-merge';"
              "exec(compile(zlib.decompress(base64.b64decode(sys.argv.pop(1))),'kr-merge','exec'))")
    return f"{first[:100]}\npython3 -c {shlex.quote(loader)} {payload} {' '.join(shlex.quote(a) for a in args)}\n"


def integrate_command(branches: list[str], base: str | None, into: str, fetch_from: str, nonce: str = "") -> str:
    """The `ns flow` integrate step: the same merge with no test (the final-test job runs it)."""
    return build_command(fetch_from, base or "", into, branches, flow_nonce=nonce)


# ------------------------------------------------------------------ report


def format_report(result: dict) -> str:
    rows = [("BRANCH", "RESULT", "DETAIL")]
    conflicted = {c["branch"]: c for c in result.get("conflicted", [])}
    refused = {r["branch"]: r for r in result.get("refused", [])}
    skipped = {s["branch"]: s for s in result.get("skipped", [])}
    merged = result.get("merged", [])
    for name in [*merged, *conflicted, *refused, *skipped]:
        if name in merged:
            rows.append((name, "merged", ""))
        elif name in conflicted:
            c = conflicted[name]
            detail = ", ".join(c["files"]) + (f" (with {', '.join(c['with'])})" if c.get("with") else "")
            rows.append((name, "conflict", detail))
        elif name in refused:
            rows.append((name, "refused", "conflict markers in " + ", ".join(refused[name]["files"])))
        else:
            rows.append((name, "skipped", skipped[name]["reason"]))
    width = [max(len(r[i]) for r in rows) for i in range(2)]
    lines = [f"{r[0]:<{width[0]}}  {r[1]:<{width[1]}}  {r[2]}".rstrip() for r in rows]
    if result.get("conflict_pairs"):
        lines += ["", "Conflicting pairs:"]
        for pair in result["conflict_pairs"]:
            auto = pair.get("auto") or []
            note = f" (union-merged: {', '.join(auto)})" if auto else ""
            lines.append(f"  {pair['a']} <-> {pair['b']}: {', '.join(pair['files'])}{note}")
    tests = result.get("test_exit")
    lines += ["", f"Integration branch: {result.get('into')}"
              + (f" at {str(result['head'])[:10]}" if result.get("head") else "")
              + (" (pushed)" if result.get("pushed") else " (not pushed)"),
              "Tests: " + ("not run" if tests is None else "passed" if tests == 0 else f"failed, exit {tests}")]
    seconds = result.get("seconds") or {}
    if seconds:
        lines.append("Seconds: " + ", ".join(f"{k} {v}" for k, v in seconds.items()))
    if result.get("error"):
        lines.append("Error: " + str(result["error"]))
    return "\n".join(lines)


def compare_link(repo_url: str, into: str) -> str | None:
    from .gitlocal import parse_github

    parsed = parse_github(repo_url)
    return f"https://github.com/{parsed[0]}/{parsed[1]}/compare/{into}?expand=1" if parsed else None


def resolve_prompt(result: dict, test: str | None, intents: dict[str, str]) -> str:
    into = result["into"]
    todo = [c["branch"] for c in result.get("conflicted", [])] + [r["branch"] for r in result.get("refused", [])]
    merged = ", ".join(result.get("merged", [])) or "(none)"
    lines = [f"The branch {into} is on origin. ns merge put these branches into it already: {merged}.",
             "These branches could not be merged without a decision:", ""]
    conflicted = {c["branch"]: c for c in result.get("conflicted", [])}
    for name in todo:
        files = conflicted[name]["files"] if name in conflicted else ["conflict markers"]
        lines.append(f"- {name}: {', '.join(files)}")
        if intents.get(name):
            lines.append(f"  intent (summary of the job that wrote it): {intents[name]}")
    for pair in result.get("conflict_pairs", []):
        lines.append(f"Pair {pair['a']} <-> {pair['b']} conflicts in: {', '.join(pair['files'])}")
    how = ("`git fetch origin BRANCH` and `git merge --no-ff BRANCH`. Resolve every conflict so that both "
           "branches' intent survives. Do not leave conflict markers. Keep each file's line endings and write "
           "UTF-8 without a BOM.")
    lines += ["", f"Check out {into}, then for each branch above run {how}"]
    lines.append(f"Then run the tests: {test}" if test else "Then run the repository's own tests.")
    lines.append(f"When they pass, push the same branch with `git push origin {into}` (no force). "
                 "Never push to main, and never create a different integration branch.")
    return "\n".join(lines)


def branch_intents(ctx, slug: str, branches: list[str]) -> dict[str, str]:
    """Job summaries by branch, from the S3 copy of the job folders. Best effort: {} when anything fails."""
    from . import commands as c
    from .aws import job_prefix

    found: dict[str, str] = {}
    try:
        s3 = ctx.s3()
        for job in c._jobs_from_s3(ctx, 50) or []:
            if job.get("mode") != "run" or job.get("repo") != slug:
                continue
            text = c._s3_first(s3, ctx.cfg.bucket, job_prefix(ctx.cfg.developer, job["id"]), ("result-live", "result.json"))
            try:
                branch = json.loads(text or "").get("branch")
            except (ValueError, AttributeError):
                continue
            if branch in branches and branch not in found:
                found[branch] = job.get("summary", "")
    except Exception:  # noqa: BLE001 - the intents only improve the prompt
        return found
    return found


class _Tee:
    """Writes to stdout and keeps a copy, so the result line can be read after the job ends."""

    def __init__(self, stream):
        self.stream, self.text = stream, []

    def write(self, data: str) -> int:
        self.text.append(data)
        return self.stream.write(data)

    def flush(self) -> None:
        self.stream.flush()


def _with_urls(remotes: list[str], *urls: str | None) -> list[str]:
    """The runtime allow-list needs the repository the job pushes to, even when it is not a remote of this clone."""
    return list(remotes) + [u for u in urls if u and u not in remotes]


def cmd_merge(ctx, patterns: list[str], base: str, into: str | None, test: str | None, resolve: bool,
              repo_arg: str | None, new_session: bool = False, result_out: dict | None = None, remote=None) -> int:
    """Run the merge job and return the CLI exit code.

    When `result_out` is a dict it is filled with the parsed KR_MERGE_RESULT (left empty when the log had none).
    """
    from . import commands as c
    from .gitlocal import repo_root

    check_patterns(patterns)
    into = check_into(into or default_into())
    repo = c.resolve_repo(ctx, repo_arg)
    fork_url = repo.fork or repo.upstream
    root = repo_root()
    # A clean HEAD that is already pushed goes as a commit id, no bundle (the merge job only needs a git repo to
    # run in: it fetches the base and the branches from the fork itself). Otherwise the bundle, as before.
    commit, exec_repo = c._clean_commit(root, False, lambda: c._exec_repo(ctx, root))
    exec_repo["remotes"] = _with_urls(exec_repo["remotes"], repo.fork, repo.upstream)
    command = build_command(fork_url, base, into, patterns, test, push_partial=resolve)
    before = getattr(getattr(ctx, "state", None), "session", None)
    ours = remote is None
    remote = remote or ctx.work_session(new_session, "exec")  # ship passes the session it already woke
    job_id = c.new_job_id()
    summary = f"merge {' '.join(patterns)} into {into} (base {base}) on {repo.slug}"  # shown as `Job ID: ...`
    spec = {"mode": "exec", "command": command, "repo": exec_repo, "subdir": None}
    shell = c._OneShell(ctx, remote, job_id, "exec", exec_repo["slug"], summary, spec, False)
    awake = not ours
    # exec-run streams the job's output while the import call runs, so capture stdout from here on: the
    # KR_MERGE_RESULT line can arrive before follow() is called.
    tee = _Tee(sys.stdout)
    if ours:  # a session that is probably still up needs no wake: open the shell while the import is prepared
        with contextlib.suppress(Exception):
            awake = remote.session_id == before and ctx.state.session_is_fresh(ctx.cfg.idle_timeout)
    try:
        if awake and remote.session_id not in c._NO_EXEC_RUN:
            getattr(remote, "preopen", lambda: None)()
        var = c._ONESHELL.set(shell)
        try:
            with contextlib.redirect_stdout(tee):  # type: ignore[type-var]
                c._import_changes(ctx, remote, root, job_id, exec_repo, False, **({"commit": commit} if commit else {}))
        finally:
            c._ONESHELL.reset(var)
        if not shell.recorded:  # a runtime without exec-run: import-bundle ran, now start
            c._start_recorded(ctx, remote, job_id, "exec", exec_repo["slug"], summary, spec)
    finally:
        getattr(remote, "close_preopen", lambda: None)()
    if shell.interrupted and shell.reader.exit is None:  # Ctrl+C during the streamed import: stop, as `ns exec` does
        if shell.recorded:
            ctx.state.touch_session(remote.session_id)
            ctx.state.save()
        say(f"\nStopped watching. The merge is still running: ns logs {job_id[-4:]}")
        return 130
    if not shell.announced:
        say(f"Job {job_id}: {summary}")
    try:
        with contextlib.redirect_stdout(tee):  # type: ignore[type-var]
            state = c.follow(remote, job_id, reader=shell.reader) if shell.recorded else c.follow(remote, job_id)
    except KeyboardInterrupt:
        ctx.state.touch_session(remote.session_id)
        ctx.state.save()
        say(f"\nStopped watching. The merge is still running: ns logs {job_id[-4:]}")
        return 130
    ctx.state.touch_session(remote.session_id)
    ctx.state.save()
    code = c.exit_status(state)
    if code == mr.EXIT_ERROR:
        code = 1  # 2 is argparse's usage error; "the merge could not run" is a plain failure
    result = parse_result("".join(tee.text))
    if result is None:
        say(f"\nNo {mr.RESULT_MARKER} line in the log (exit {code}). Check it with: ns logs {job_id[-4:]}")
        return code or 1
    if result_out is not None:
        result_out.update(result)
    print("\n" + format_report(result), flush=True)
    if result.get("pushed"):
        link = compare_link(fork_url, into)
        say(f"\nPushed {into} to your fork." + (f" Compare: {link}" if link else ""))
    if result.get("status") not in ("conflicts", "refused"):
        if code == 0 and test is None:
            say("Note: no --test command was given, so the integration branch was pushed untested.")
        return code
    if not resolve:
        say(f"\nBranches are left in conflict. Run again with --resolve to hand them to one agent. "
            f"Exit code {code}.")
        return code
    left = [x["branch"] for x in (*result.get("conflicted", []), *result.get("refused", []))]
    prompt = resolve_prompt(result, test, branch_intents(ctx, repo.slug, left))
    say(f"\nStarting one agent on {into} to resolve: {', '.join(left)}")
    return c._run_job(ctx, prompt, repo_arg, into, None, False, False)[0]

