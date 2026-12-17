"""kr ship: kr merge, then PR, squash-merge, fast-forward main, push main and clean up branches.

The merge itself is `merge.cmd_merge`. Only when it exits 0 does this module run gh and git on the local clone.
Nothing is forced: main moves by fast-forward only, and a branch is deleted on the fork only after
`git merge-base --is-ancestor` says it is in the tested head that was squash-merged. Only branches kr merge reported as merged, and the
integration branch, are candidates.
"""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import merge as mg
from . import merge_remote as mr
from .aws import start_daemon, wait_polling
from .config import KrError
from .gitlocal import parse_github, remotes, repo_root
from .output import say

MAIN = "main"
NETWORK_TIMEOUTS = {"ls-remote": 60, "fetch": 60, "push": 120}  # seconds, for git commands that use the network


def run(args: list[str], cwd: Path | str | None = None, check: bool = True) -> subprocess.CompletedProcess:
    """One external command (git or gh). The single place the module starts processes."""
    env, timeout = None, None
    if args[0] == "git":
        env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}  # a missing credential fails instead of prompting
        if args[:2] == ["git", "push"]:
            # A push is read for English text (`_already_gone`); git translates it per locale otherwise.
            env.update({"LC_ALL": "C", "LANGUAGE": "C"})
        timeout = NETWORK_TIMEOUTS.get(args[1]) if len(args) > 1 else None
    try:
        result = subprocess.run(args, cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                                errors="replace", check=False, env=env, stdin=subprocess.DEVNULL, timeout=timeout)
    except FileNotFoundError:
        raise KrError(f"{args[0]} isn't installed or isn't on PATH.") from None
    except subprocess.TimeoutExpired:
        raise KrError(f"{' '.join(args[:3])} timed out after {timeout} s: git could not reach GitHub. "
                      "Run `gh auth login` and check your network.") from None
    if check and result.returncode != 0:
        raise KrError(f"{' '.join(args[:3])} failed: {(result.stderr or result.stdout).strip()}")
    return result


def git(root: Path | str, *args: str, check: bool = True) -> str:
    return run(["git", *args], cwd=root, check=check).stdout.strip()


def check_slug(slug: str) -> str:
    if parse_github(slug) is None or slug.count("/") != 1:
        raise KrError(f"--upstream must be OWNER/NAME, not {slug!r}.")
    return slug


def remote_for(found: dict[str, str], slug: str) -> str | None:
    for name, url in found.items():
        parsed = parse_github(url)
        if parsed and f"{parsed[0]}/{parsed[1]}".lower() == slug.lower():
            return name
    return None


def detect(root: Path, upstream_arg: str | None) -> dict:
    """Fork and upstream slugs and remote names, from `gh repo view` and the clone's git remotes."""
    found = remotes(root)
    parsed = parse_github(found["origin"]) if "origin" in found else None
    if not parsed:
        raise KrError("The git remote origin is missing or not a GitHub URL, so the fork cannot be named.")
    origin_slug = f"{parsed[0]}/{parsed[1]}"
    views: dict[str, tuple[str, str]] = {}
    defaults: dict[str, str] = {}

    def view(slug: str) -> tuple[str, str]:
        # One call also names the default branch, so check_base needs no second `gh repo view` of the same repo.
        if slug.lower() not in views:
            info = json.loads(run(["gh", "repo", "view", slug, "--json", "nameWithOwner,parent,defaultBranchRef"],
                                  cwd=root).stdout or "{}")
            parent = info.get("parent") or {}
            views[slug.lower()] = (info.get("nameWithOwner") or "", (f"{parent['owner']['login']}/{parent['name']}"
                                                                    if parent.get("name") else ""))
            defaults[(info.get("nameWithOwner") or slug).lower()] = (info.get("defaultBranchRef") or {}).get("name") or ""
        return views[slug.lower()]

    fork, parent_slug = view(origin_slug)
    upstream = upstream_arg or parent_slug
    if fork and (not upstream or upstream.lower() == fork.lower()):
        # origin is the upstream itself (a clone of the upstream with the fork as another remote): the fork is
        # the remote whose GitHub parent is origin.
        for name, url in sorted(found.items()):
            other = parse_github(url) if name != "origin" else None
            if other:
                slug, its_parent = view(f"{other[0]}/{other[1]}")
                if slug and its_parent.lower() == fork.lower():
                    fork, upstream = slug, its_parent
                    break
    if not fork or not upstream:
        raise KrError("Cannot tell the upstream repository. Pass --upstream OWNER/NAME.")
    if fork.lower() == upstream.lower():
        raise KrError(f"{fork} is the upstream itself; kr ship needs a fork to ship from.")
    fork_remote, up_remote = remote_for(found, fork), remote_for(found, upstream)
    if not fork_remote:
        raise KrError(f"No git remote points at the fork {fork}.")
    if not up_remote:
        raise KrError(f"No git remote points at the upstream {upstream}. Add one: git remote add upstream <url>")
    det = {"fork": fork, "upstream": upstream, "fork_remote": fork_remote, "upstream_remote": up_remote,
           "fork_url": found[fork_remote]}
    if upstream.lower() in defaults:
        det["upstream_default"] = defaults[upstream.lower()]
    return det


def check_clean(root: Path) -> None:
    if git(root, "status", "--porcelain"):
        raise KrError("The worktree is dirty. Commit or stash your changes before kr ship.")


def check_main(root: Path, det: dict) -> None:
    """Refuse unless local main is a plain ancestor of both mains, then make the fork's main equal the upstream's.

    A fork main that is behind the upstream's is fast-forwarded with a plain (non-force) push, so the tested
    tree is the one that lands upstream.
    """
    fr, ur = det["fork_remote"], det["upstream_remote"]
    with ThreadPoolExecutor(max_workers=2) as pool:  # the two fetches are independent; errors keep their order
        fetches = [pool.submit(git, root, "fetch", remote, MAIN) for remote in (fr, ur)]
        has_main = run(["git", "rev-parse", "--verify", "--quiet", f"refs/heads/{MAIN}"], cwd=root,
                       check=False).returncode == 0
        wait_polling(fetches)
        errors = [f.exception() for f in fetches]
    if not has_main:
        raise KrError(f"There is no local {MAIN} branch.")
    for err in errors:
        if err:
            raise err
    for remote in (fr, ur):
        ref = f"refs/remotes/{remote}/{MAIN}"
        if run(["git", "merge-base", "--is-ancestor", f"refs/heads/{MAIN}", ref], cwd=root, check=False).returncode != 0:
            ahead = git(root, "rev-list", "--count", f"{ref}..refs/heads/{MAIN}")
            raise KrError(f"Local {MAIN} has {ahead} commit(s) that {remote}/{MAIN} lacks (unpushed or diverged). "
                          "Sort that out first; kr ship never rewrites main.")
    fork_ref, up_ref = f"refs/remotes/{fr}/{MAIN}", f"refs/remotes/{ur}/{MAIN}"
    if git(root, "rev-parse", fork_ref) == git(root, "rev-parse", up_ref):
        return
    if run(["git", "merge-base", "--is-ancestor", fork_ref, up_ref], cwd=root, check=False).returncode != 0:
        raise KrError(f"{fr}/{MAIN} has commits that {ur}/{MAIN} lacks, so the fork's {MAIN} cannot be "
                      "fast-forwarded. Sort that out first; kr ship never rewrites main.")
    say(f"{fr}/{MAIN} is behind {ur}/{MAIN}; fast-forwarding it (no force).")
    git(root, "push", fr, f"{up_ref}:refs/heads/{MAIN}")
    # A push through a remote with a fetch refspec already moves refs/remotes/<fr>/main; refetch only if not.
    if run(["git", "rev-parse", "--verify", "--quiet", fork_ref], cwd=root, check=False).stdout.strip() != git(root, "rev-parse", up_ref):
        git(root, "fetch", fr, MAIN)


def fork_heads(root: Path, remote: str) -> list[str]:
    out = git(root, "ls-remote", "--heads", remote)
    return [line.split("refs/heads/", 1)[1] for line in out.splitlines() if "refs/heads/" in line]


def plan_steps(det: dict, patterns: list[str], into: str, test: str | None, title: str) -> list[str]:
    fr, ur = det["fork_remote"], det["upstream_remote"]
    return [
        (f"check: worktree clean; local {MAIN} not ahead of or diverged from {fr}/{MAIN} and {ur}/{MAIN}; "
         f"fast-forward {fr}/{MAIN} to {ur}/{MAIN} (no force) when it is behind"),
        f"kr merge {' '.join(patterns)} --into {into}" + (f" --test {test!r}" if test else "") + f" (fork {det['fork']})",
        f"only if the merge exited 0: gh pr create --repo {det['upstream']} --head {into} --base {MAIN} --title {title!r}",
        "refuse if the PR (new or reused) does not target main or its head is not the tested sha",
        ("gh pr merge <PR> --squash --match-head-commit <tested head sha> --subject <PR title> --body <summary> "
         "(an open PR for the same head is reused; main gets one commit, no merge commit)"),
        f"update local {MAIN} from {ur}/{MAIN} (fast-forward only)",
        f"git push {fr} {MAIN}:{MAIN} (no force)",
        (f"for each branch kr merge reported as merged and {into}: delete on {fr} only if git merge-base "
         f"--is-ancestor says it is in the tested head that was squash-merged"),
        "print a summary",
    ]


def tested_head(root: Path, det: dict, into: str, result: dict) -> str:
    """The commit kr merge tested: the merge result's head, else the fork's current tip of the branch."""
    head = str(result.get("head") or "")
    if not head:
        out = git(root, "ls-remote", det["fork_remote"], f"refs/heads/{into}")
        head = out.split()[0] if out else ""
    if not head:
        raise KrError(f"Cannot tell which commit of {into} was tested; not opening a PR.")
    return head


def open_prs(root: Path, det: dict, into: str) -> list[dict]:
    """Open PRs of the upstream whose head is the fork's integration branch."""
    owner = det["fork"].split("/")[0]
    out = run(["gh", "pr", "list", "--repo", det["upstream"], "--head", into, "--state", "open",
               "--json", "url,headRepositoryOwner,baseRefName,headRefOid"], cwd=root).stdout or "[]"
    return [pr for pr in json.loads(out) if pr.get("url")
            and ((pr.get("headRepositoryOwner") or {}).get("login") or "").lower() == owner.lower()]


def check_base(root: Path, det: dict) -> None:
    """Refuse unless the upstream's default branch is the base kr ship targets (MAIN)."""
    if "upstream_default" in det:  # detect already asked gh
        default = det["upstream_default"]
    else:
        out = run(["gh", "repo", "view", det["upstream"], "--json", "defaultBranchRef"], cwd=root).stdout or "{}"
        default = ((json.loads(out).get("defaultBranchRef") or {}).get("name") or "")
    if default != MAIN:
        raise KrError(f"The default branch of {det['upstream']} is {default or 'unknown'}, not {MAIN}. "
                      f"kr ship only targets {MAIN}; nothing was shipped.")


def check_pr(root: Path, det: dict, url: str) -> str:
    """The PR's head sha, after checking that it targets MAIN."""
    out = run(["gh", "pr", "view", url, "--repo", det["upstream"], "--json", "baseRefName,headRefOid"],
              cwd=root).stdout or "{}"
    info = json.loads(out)
    if info.get("baseRefName") != MAIN:
        raise KrError(f"The PR {url} targets {info.get('baseRefName') or 'an unknown base'}, not {MAIN}. "
                      "Not merging it.")
    return str(info.get("headRefOid") or "")


MAX_BULLETS = 25


def squash_body(root: Path, det: dict, into: str, head: str, url: str) -> str:
    """The squash commit body: the PR number, then one bullet per unique non-merge commit subject of the
    tested branch (at most MAX_BULLETS, then "and N more"). Only commit subjects; no trailers, no credits."""
    number = url.rstrip("/").rsplit("/", 1)[-1]
    lines = [f"PR #{number}" if number.isdigit() else f"PR {url}"]
    fr, ur = det["fork_remote"], det["upstream_remote"]
    if run(["git", "rev-parse", "--verify", "--quiet", f"{head}^{{commit}}"], cwd=root, check=False).returncode != 0:
        run(["git", "fetch", fr, into], cwd=root, check=False)
    res = run(["git", "log", "--no-merges", "--format=%s", head, "--not", f"refs/remotes/{ur}/{MAIN}"],
              cwd=root, check=False)
    subjects = []
    if res.returncode == 0:
        for subject in (res.stdout or "").splitlines():
            subject = subject.strip()
            if subject and not subject.lower().startswith("co-authored-by") and subject not in subjects:
                subjects.append(subject)
    if subjects:
        lines.append("")
        lines += [f"- {s}" for s in subjects[:MAX_BULLETS]]
        if len(subjects) > MAX_BULLETS:
            lines.append(f"- and {len(subjects) - MAX_BULLETS} more")
    return "\n".join(lines)


def landed_tree_matches(root: Path, det: dict, url: str, head: str) -> tuple[bool, str]:
    """(True when the tested head's tree equals the tree of the squash commit on main, that commit's sha).
    Call after the upstream's main was fetched. Anything unreadable counts as not equal."""
    try:
        out = run(["gh", "pr", "view", url, "--repo", det["upstream"], "--json", "mergeCommit"], cwd=root).stdout
        oid = str((json.loads(out or "{}").get("mergeCommit") or {}).get("oid") or "")
    except (KrError, ValueError):
        return False, ""
    if not oid:
        return False, ""
    trees = []
    for sha in (head, oid):
        res = run(["git", "rev-parse", f"{sha}^{{tree}}"], cwd=root, check=False)
        trees.append((res.stdout or "").strip() if res.returncode == 0 else "")
    return bool(trees[0]) and trees[0] == trees[1], oid


def open_and_merge_pr(root: Path, det: dict, into: str, title: str, head: str, test_exit: int | None = 0,
                      no_test: bool = False) -> str:
    owner = det["fork"].split("/")[0]
    if not no_test and test_exit != 0:
        raise KrError(f"The tests did not pass (exit {test_exit}); not opening or merging a PR.")
    body = (f"Integration branch {into} from {det['fork']}, merged by kr ship. WARNING: shipped with --no-test; "
            "the tests were NOT run." if no_test else
            f"Integration branch {into} from {det['fork']}, merged and tested by kr ship.")
    existing = open_prs(root, det, into)
    wrong = [pr for pr in existing if pr.get("baseRefName") != MAIN]
    if wrong:
        raise KrError(f"An open PR for {owner}:{into} already targets {wrong[0].get('baseRefName') or 'another base'}, "
                      f"not {MAIN}: {wrong[0]['url']}. Close it or change its base, then run ns ship again with a new --into.")
    url = existing[0]["url"] if existing else ""
    if url:
        say(f"Reusing the open PR {url}")
    else:
        out = run(["gh", "pr", "create", "--repo", det["upstream"], "--head", f"{owner}:{into}", "--base", MAIN,
                   "--title", title, "--body", body], cwd=root).stdout.strip()
        url = out.splitlines()[-1].strip() if out else ""
        if not url:
            raise KrError("gh pr create printed no PR URL.")
    if not existing:  # created above with --base main from the tested branch; `--match-head-commit` guards the merge
        pr_head = head
    elif existing[0].get("headRefOid"):  # the list already told base (checked above) and head
        pr_head = str(existing[0]["headRefOid"])
    else:
        pr_head = check_pr(root, det, url)
    if pr_head and pr_head != head:
        raise KrError(f"The PR {url} has head {pr_head}, but the tested head is {head}. Not merging it.")
    try:
        run(["gh", "pr", "merge", url, "--squash", "--match-head-commit", head, "--subject", title,
             "--body", squash_body(root, det, into, head, url)], cwd=root)
    except KrError:
        say(f"PR open: {url}. It was not merged. Merge it (the tested head is {head}), or close it.")
        say(f"{into} is already on your fork, so ns ship cannot reuse it: use a new --into next time, "
            f"and delete the old branch: git push {det['fork_remote']} --delete {into}")
        raise
    return url


def fast_forward_main(root: Path, det: dict, push: bool = True) -> None:
    """Move local main to the upstream's. `push=False` leaves the push of main to `delete_merged(push_main=True)`,
    so main and the branch deletes go in one `git push`."""
    ur, fr = det["upstream_remote"], det["fork_remote"]
    if git(root, "rev-parse", "--abbrev-ref", "HEAD") == MAIN:
        git(root, "fetch", ur, MAIN)
        git(root, "merge", "--ff-only", f"refs/remotes/{ur}/{MAIN}")
    else:
        git(root, "fetch", ur, f"{MAIN}:{MAIN}")  # git refuses this unless it is a fast-forward
    if push:
        git(root, "push", fr, f"{MAIN}:{MAIN}")


def fork_default(root: Path, remote: str) -> str:
    """The fork's default branch (HEAD of the remote), or "" when it cannot be told."""
    out = run(["git", "ls-remote", "--symref", remote, "HEAD"], cwd=root, check=False).stdout or ""
    for line in out.splitlines():
        if line.startswith("ref: refs/heads/"):
            return line.split()[1][len("refs/heads/"):]
    return ""


def candidate_names(branches: list[str], into: str, default: str) -> list[str]:
    """The branches that may be deleted: agent/* or the integration branch, never protected or the fork's default."""
    return [n for n in dict.fromkeys(branches)
            if not (n in mr.PROTECTED or n == default or not (n.startswith("agent/") or n == into))]


def fetch_branches(root: Path, remote: str, names: list[str]) -> None:
    if names and run(["git", "fetch", remote, *names], cwd=root, check=False).returncode != 0:
        for name in names:  # one may be gone on the fork; fetch each so the others still count
            run(["git", "fetch", remote, name], cwd=root, check=False)


def prefetch_deletable(root: Path, remote: str, branches: list[str], into: str) -> tuple[str, list[str]]:
    """(default branch, candidate names), with the candidates fetched. Reads only, so it can run in a thread
    while the PR is merged."""
    default = fork_default(root, remote)
    names = candidate_names(branches, into, default)
    fetch_branches(root, remote, names)
    return default, names


def _push_once(root: Path, remote: str, names: list[str]) -> subprocess.CompletedProcess:
    # --atomic: when main is refused, no delete lands either. `:ref` deletes; --delete would hit main too.
    args = ["git", "push", "--atomic", "--porcelain", remote, f"{MAIN}:{MAIN}"] + [f":refs/heads/{n}" for n in names]
    return run(args, cwd=root, check=False)


def _live_on_fork(root: Path, remote: str, names: list[str]) -> set[str] | None:
    """The names the fork still has, or None when it cannot be read."""
    res = run(["git", "ls-remote", "--heads", remote, *[f"refs/heads/{n}" for n in names]], cwd=root, check=False)
    if res.returncode != 0:
        return None
    live = set()
    for line in (res.stdout or "").splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[1].startswith("refs/heads/"):
            live.add(parts[1].removeprefix("refs/heads/"))
    return live


def _push_main(root: Path, remote: str, gone: list[str]) -> set[str]:
    """One atomic `git push` that sends main and deletes `gone`. Returns the deleted names. A main that did not
    go raises the same error `git push remote main:main` did, and no delete lands with it. A branch the fork
    already deleted makes the delete fail ("does not exist"), which fails the atomic push: the push is then
    retried once without the names the fork no longer has, and those count as deleted."""
    res = _push_once(root, remote, gone)
    dropped: set[str] = set()
    if res.returncode != 0 and gone and _already_gone(res):
        live = _live_on_fork(root, remote, gone)
        if live is not None and len(live) < len(gone):
            dropped = set(gone) - live
            res = _push_once(root, remote, [n for n in gone if n in live])
    ok, main_ok = set(), res.returncode == 0
    for line in (res.stdout or "").splitlines():
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        if parts[0] == "-" and "[deleted]" in parts[2]:
            ok.add(parts[1].lstrip(":").removeprefix("refs/heads/"))
        elif parts[1].startswith(f"refs/heads/{MAIN}:"):
            main_ok = parts[0] in (" ", "*", "=", "+")
    if not main_ok:
        raise KrError(f"git push {remote} {MAIN}:{MAIN} failed: {(res.stderr or res.stdout).strip()}")
    if res.returncode == 0 and not ok:
        ok = set(gone) - dropped  # no porcelain lines to read; git reported success
    return ok | dropped


def _already_gone(res) -> bool:
    """True when a delete failed only because the fork no longer has the branch (auto-deleted on merge)."""
    text = f"{res.stderr or ''}\n{res.stdout or ''}".lower()
    return "does not exist" in text or "non-existent" in text or "unable to delete" in text and "not exist" in text


def delete_merged(root: Path, remote: str, branches: list[str], into: str = "",
                  prefetched: tuple[str, list[str]] | None = None,
                  push_main: bool = False, head: str = "") -> tuple[list[str], list[str]]:
    """(deleted, kept). A branch goes only when it is an agent/* branch or the integration branch, is not the
    fork's default branch, and the fork's copy is an ancestor of `head` (the tested integration head that was
    squash-merged; a squash leaves it out of main's history) or, as well, of local main.

    `prefetched` is the result of prefetch_deletable. With `push_main`, main is pushed in the same `git push`
    as the deletes (one push, one connection); it is pushed even when nothing is deleted."""
    if prefetched is None:
        prefetched = prefetch_deletable(root, remote, branches, into)
    _default, names = prefetched
    deleted, kept, gone = [], [], []
    for name in names:
        ref = f"refs/remotes/{remote}/{name}"
        if run(["git", "rev-parse", "--verify", "--quiet", ref], cwd=root, check=False).returncode != 0:
            continue  # already gone on the fork
        if any(run(["git", "merge-base", "--is-ancestor", ref, target], cwd=root, check=False).returncode == 0
               for target in ([head] if head else []) + [f"refs/heads/{MAIN}"]):
            gone.append(name)
        else:
            kept.append(name)
    if push_main:
        ok = _push_main(root, remote, gone)
    elif gone:
        res = run(["git", "push", "--porcelain", remote, "--delete", *gone], cwd=root, check=False)
        ok = set()
        for line in (res.stdout or "").splitlines():
            parts = line.split("\t")
            if len(parts) >= 3 and parts[0] == "-" and "[deleted]" in parts[2]:
                ok.add(parts[1].lstrip(":").removeprefix("refs/heads/"))
        if res.returncode == 0 and not ok:
            ok = set(gone)
    else:
        ok = set()
    for name in gone:
        if name in ok:
            deleted.append(name)
        else:
            one = run(["git", "push", remote, "--delete", name], cwd=root, check=False)  # one push per branch
            if one.returncode != 0 and not _already_gone(one):
                raise KrError(f"git push failed: {(one.stderr or one.stdout).strip()}")
            deleted.append(name)
    return deleted, kept


def preflight(root: Path, upstream: str | None, wake=None, stop=None) -> dict:
    """detect, check_clean, check_main and check_base, run concurrently where they do not depend on each other.

    detect and check_clean run together, then check_main and check_base. Errors surface in the sequential order
    (detect, clean, main, base), so the first KrError is the one the sequential flow raised. `wake` (optional) runs
    alongside; its own failure is ignored (the merge job wakes the session again). When a check fails, `stop`
    (optional) is called after wake finished, so a session woken only for this ship does not idle.
    """
    pool = ThreadPoolExecutor(max_workers=3)
    wake_f = start_daemon(wake) if wake else None  # a daemon thread: Ctrl+C never waits for a 150 s wake
    try:
        det_f, clean_f = pool.submit(detect, root, upstream), pool.submit(check_clean, root)
        wait_polling([det_f, clean_f])
        clean_err = clean_f.exception()
        det = det_f.result()
        if clean_err:
            raise clean_err
        main_f, base_f = pool.submit(check_main, root, det), pool.submit(check_base, root, det)
        wait_polling([main_f, base_f])
        main_err, base_err = main_f.exception(), base_f.exception()
        if main_err or base_err:
            raise main_err or base_err
        if wake_f is not None:
            wait_polling([wake_f])
        return det
    except BaseException as error:
        pool.shutdown(wait=False, cancel_futures=True)
        if wake_f is not None and isinstance(error, Exception):
            wait_polling([wake_f])  # a failed check: let the wake end first; Ctrl+C here is not blocked
        if stop:
            stop()
        raise
    finally:
        pool.shutdown(wait=False)


def cmd_ship(ctx, patterns: list[str], into: str, test: str | None, title: str | None, upstream: str | None,
             dry_run: bool = False, new_session: bool = False, no_test: bool = False) -> int:
    mg.check_patterns(patterns)
    into = mg.check_into(into)
    if bool(test) == bool(no_test):
        raise KrError("kr ship needs --test CMD, or --no-test to ship without running tests (not both).")
    if no_test:
        say("WARNING: --no-test: nothing is tested before this ships; the PR body will say so.")
    if upstream:
        check_slug(upstream)
    root = repo_root()
    title = title or f"Merge {into}"
    if dry_run:
        det = detect(root, upstream)
        say(f"kr ship (dry run): {det['fork']} ({det['fork_remote']}) -> {det['upstream']} ({det['upstream_remote']})")
        for number, step in enumerate(plan_steps(det, patterns, into, test, title), 1):
            say(f"{number}. {step}")
        return 0
    remote, stop, wake, created = None, None, None, False
    if ctx is not None and hasattr(ctx, "work_session"):
        before = getattr(getattr(ctx, "state", None), "session", None)
        remote = ctx.work_session(new_session, "exec")  # the session the merge job will use; wake it meanwhile
        created = new_session or before != remote.session_id

        def stop() -> None:
            if created:  # never stop a session other jobs may be using
                with contextlib.suppress(Exception):  # best effort; the original error matters
                    remote.stop()

        def wake() -> None:
            with contextlib.suppress(Exception):  # the merge job wakes the session again and reports it
                remote.wake()
    det = preflight(root, upstream, wake, stop)
    code = 1
    try:
        code = _ship(ctx, root, det, patterns, into, test, title, new_session, no_test, remote)
        return code
    finally:
        if remote is not None and created:
            if code == 0:  # the work is done: do not leave a billing microVM idle
                stop()
            else:  # the job may still run or its log may be wanted
                say(f"ns ship started session {remote.session_id}. Stop it when you are done: "
                    f"ns stop --session {remote.session_id}")


def _ship(ctx, root: Path, det: dict, patterns: list[str], into: str, test: str | None, title: str,
          new_session: bool, no_test: bool, remote) -> int:
    result: dict = {}
    extra = {"remote": remote} if remote is not None else {}
    code = mg.cmd_merge(ctx, patterns, MAIN, into, test, False, det["fork"], new_session, result, **extra)
    if code != 0:
        say(f"kr merge exited {code}; nothing was shipped.")
        return code
    head = tested_head(root, det, into, result)
    fr, ur = det["fork_remote"], det["upstream_remote"]
    # Reads the clean-up needs (the fork's default branch, the branches to delete) run while the PR is merged.
    pool = ThreadPoolExecutor(max_workers=1)
    early = pool.submit(prefetch_deletable, root, fr, [*result.get("merged", []), into], into)
    try:
        url = open_and_merge_pr(root, det, into, title, head, result.get("test_exit"), no_test)
    except BaseException as error:
        if isinstance(error, Exception):
            wait_polling([early])  # never leave the fetch running into the next git call
        else:
            pool.shutdown(wait=False, cancel_futures=True)
        raise
    finally:
        pool.shutdown(wait=False)
    wait_polling([early])
    tested_sha = str(result.get("head") or "")
    passed = bool(test) and result.get("test_exit") == 0 and tested_sha == head
    say(f"Merged {url}")
    try:
        fast_forward_main(root, det, push=False)
        # Tests count as passed only if they ran, exited 0 and the tested tree is the tree that landed on main.
        same_tree, squash_sha = landed_tree_matches(root, det, url, head)
        passed = passed and same_tree
        deleted, kept = delete_merged(root, fr, [*result.get("merged", []), into], into,
                                      prefetched=early.result(), push_main=True, head=head)
    except KrError as err:
        say(f"The PR {url} is already merged; only the local clean-up failed: {err}")
        say("Recover with:")
        say(f"  git fetch {ur} {MAIN} && git checkout {MAIN} && git merge --ff-only {ur}/{MAIN}")
        say(f"  git push {fr} {MAIN}:{MAIN}")
        say(f"  git push {fr} --delete {into}   (and each merged source branch)")
        raise
    say("\nkr ship summary")
    say(f"  PR: {url}")
    say("  Tests: " + ("passed" if passed else "not run" if not test else "not verified on the merged sha"))
    say(f"  tested sha: {tested_sha if passed else '(none)'}; squash sha: {squash_sha or '(unknown)'}")
    say(f"  {MAIN}: fast-forwarded from {det['upstream_remote']} and pushed to {det['fork_remote']}")
    say(f"  deleted on {det['fork_remote']}: {', '.join(deleted) or '(none)'}")
    if kept:
        say(f"  kept (not in the squash-merged head): {', '.join(kept)}")
    return 0
