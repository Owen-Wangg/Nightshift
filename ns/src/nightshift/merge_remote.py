"""The deterministic merge that `ns merge` and `ns flow` run on the VM (no LLM).

This file is self-contained on purpose: ns sends its source to the VM inside a `ns exec` job, where it
runs with the system python3 (3.9) and git. Keep it standard library only and 3.9 compatible. The same
module is imported by ns's tests and by merge.py (glob matching, ordering and the policy live here once).

What it does, in order: fetch the fork, precheck every pair of branches with `git merge-tree
--write-tree` (trial merges in a throwaway worktree on git older than 2.38), order the branches so the
conflict-free ones merge first, merge them with `--no-ff` in a throwaway worktree, resolve what the
built-in policy allows, run the test command and push only the integration branch.

Exit codes: 0 done, 2 could not run, 7 branches left in conflict, 8 refused because of conflict markers,
9 the tests failed. The last line of output is `NS_MERGE_RESULT {json}`.
"""

from __future__ import annotations

import argparse
import fnmatch
import glob
import hashlib
import itertools
import json
import os
import re
import shutil
import subprocess
import sys
import sysconfig
import tempfile
import time
import urllib.parse

EXIT_OK = 0
EXIT_ERROR = 2
EXIT_CONFLICTS = 7
EXIT_REFUSED = 8
EXIT_TESTS = 9

RESULT_MARKER = "NS_MERGE_RESULT"
PROTECTED = ("main", "master", "develop")
MAX_BRANCHES = 30
INTO_PATTERN = re.compile(r"^(agent/integration-|integration/)[A-Za-z0-9][A-Za-z0-9._-]{0,59}\Z")
BRANCH_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/*?\[\]-]{0,199}\Z")
GLOB_CHARS = "*?["

GIT_CONFIG = ("core.autocrlf=false", "core.safecrlf=false", "core.quotepath=off", "core.fsmonitor=false",
              "merge.renormalize=false", "commit.gpgsign=false", "user.name=ns merge",
              "user.email=ns-merge@users.noreply.github.com")
_CHANGELOG = re.compile(r"^(changelog|changes|history|news|release[-_. ]?notes)(\.[A-Za-z0-9]+)?\Z", re.IGNORECASE)
_MARKER_LINE = re.compile(r"^\+(<{7}|>{7})( |\Z)")
_FIXTURE_DIRS = {"test", "tests", "__tests__", "spec", "specs", "fixtures", "fixture", "__fixtures__",
                 "testdata", "test-data", "testfixtures"}


# ------------------------------------------------------------------ pure helpers (unit tested)


def match_branches(patterns, heads, exclude=()):
    """(selected, unmatched). `selected` is every branch of `heads` that a pattern names, in the order of
    the patterns (a glob's matches sorted), without duplicates and without the excluded branches.
    A pattern without glob characters names one branch and is kept even when it is not in `heads`
    (the caller reports it as missing). `unmatched` lists the globs that matched nothing."""
    selected, unmatched, skip = [], [], set(exclude)
    for pattern in patterns:
        if not any(ch in pattern for ch in GLOB_CHARS):
            found = [pattern]
        else:
            found = sorted(name for name in heads if fnmatch.fnmatchcase(name, pattern))
            if not [name for name in found if name not in skip]:
                unmatched.append(pattern)
        for name in found:
            if name not in skip and name not in selected:
                selected.append(name)
    return selected, unmatched


def union_ok(path):
    """True for a file the policy may union-merge: Markdown under docs/ and CHANGELOG-like files."""
    path = path.replace("\\", "/")
    if path.startswith("docs/") and path.lower().endswith(".md"):
        return True
    return bool(_CHANGELOG.match(path.rsplit("/", 1)[-1]))


def is_fixture(path):
    """True for a test file or fixture, where conflict markers are legitimate text."""
    parts = path.replace("\\", "/").lower().split("/")
    name = parts[-1]
    return (any(part in _FIXTURE_DIRS for part in parts[:-1]) or name.startswith("test_")
            or any(tag in name for tag in (".test.", ".spec.", "_test.", "_spec.")))


def order_branches(branches, pairs):
    """Branches in merge order: conflict-free first, the branch with the most conflicts last.

    `pairs` is a list of {"a", "b", "files", "auto"}: `files` are the files that conflict between the two
    branches and `auto` the part of them the policy resolves. The key is (pairs in hard conflict, files in
    hard conflict, pairs in union-only conflict, name), so the order never depends on the input order."""
    hard_pairs = {b: 0 for b in branches}
    hard_files = dict(hard_pairs)
    soft_pairs = dict(hard_pairs)
    for pair in pairs:
        hard = [f for f in pair["files"] if f not in pair.get("auto", ())]
        for name in (pair["a"], pair["b"]):
            if name not in hard_pairs:
                continue
            if hard:
                hard_pairs[name] += 1
                hard_files[name] += len(hard)
            else:
                soft_pairs[name] += 1
    return sorted(branches, key=lambda b: (hard_pairs[b], hard_files[b], soft_pairs[b], b))


def parse_merge_tree(output):
    """The conflicted paths in `git merge-tree --write-tree --name-only -z --no-messages` output."""
    fields = output.split("\0")
    files = []
    for field in fields[1:]:
        if not field:
            break
        files.append(field)
    return sorted(set(files))


def added_markers(diff_text):
    """Files that gain a conflict-marker line in a unified diff, leaving out test files and fixtures."""
    found, path, in_hunk = [], None, False
    for line in diff_text.splitlines():
        if line.startswith("diff --git "):
            path, in_hunk = None, False
        elif line.startswith("@@"):
            in_hunk = True
        elif not in_hunk and line.startswith("+++ "):
            path = line[4:].rstrip("\t")
            path = path[2:] if path.startswith("b/") else None
        elif in_hunk and path and _MARKER_LINE.match(line) and path not in found and not is_fixture(path):
            found.append(path)
    return found


def parse_result(text):
    """The dict of the last `NS_MERGE_RESULT {json}` line of a job log, or None."""
    found = None
    for line in text.replace("\r", "").splitlines():
        line = line.strip()
        if line.startswith(RESULT_MARKER + " "):
            try:
                value = json.loads(line[len(RESULT_MARKER) + 1:])
            except ValueError:
                continue
            if isinstance(value, dict):
                found = value
    return found


def marker(name, nonce=""):
    return f"{name}_{nonce}" if nonce else name


# ------------------------------------------------------------------ git


class Failure(Exception):
    """Something that stops the merge before it can give a result (exit 2)."""


def say(text):
    print(text, flush=True)


class Git:
    def __init__(self, cwd):
        self.cwd = cwd
        self.env = dict(os.environ, GIT_TERMINAL_PROMPT="0", LC_ALL="C")
        self.prefix = ["git"] + list(itertools.chain.from_iterable(("-c", c) for c in GIT_CONFIG)) + [
            "-c", "core.hooksPath=" + os.devnull]

    def run(self, *args, cwd=None, check=True, data=None, text=True, timeout=None):
        try:
            done = subprocess.run(self.prefix + list(args), cwd=cwd or self.cwd, env=self.env, input=data,
                                  capture_output=True, timeout=timeout, check=False)
        except subprocess.TimeoutExpired:
            raise Failure("git {} timed out".format(" ".join(args[:2])))
        if check and done.returncode != 0:
            detail = done.stderr.decode("utf-8", "replace").strip()[-400:]
            raise Failure(f"git {' '.join(args[:3])} failed (exit {done.returncode}): {detail}")
        if text:
            done.stdout = done.stdout.decode("utf-8", "replace")
        return done

    def out(self, *args, **kw):
        return self.run(*args, **kw).stdout.strip()


def git_version(git):
    match = re.search(r"(\d+)\.(\d+)", git.out("--version", cwd=os.getcwd()))
    return (int(match.group(1)), int(match.group(2))) if match else (0, 0)


def venv_key(lock_bytes, python_tag, extra=""):
    """The cache key of a warm venv: the sha256 of the uv.lock plus the python it runs on. `extra` (uv version and
    platform tag) is hashed in, so a new uv or another platform never reuses an older venv."""
    digest = hashlib.sha256(lock_bytes + (b"\0" + extra.encode("utf-8") if extra else b""))
    return f"{digest.hexdigest()[:24]}-{python_tag}"


def _uv_version(uv, env):
    """`uv --version` text, or "" when it cannot be read (short timeout, never raises)."""
    try:
        done = subprocess.run([uv, "--version"], env=env, capture_output=True, text=True, timeout=10, check=False)
        return done.stdout.strip() if done.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError, ValueError):
        return ""


def warm_venv_path(wt, git, env, cache_root=None):
    """Where `uv run` in the test command should keep its venv so it survives between merges, or None.

    Only when the tree has exactly one tracked uv.lock (two projects would fight over one venv), uv is on the PATH
    and the caller did not choose UV_PROJECT_ENVIRONMENT. A different lock hash is a different directory, so a venv
    is never reused across lock files."""
    uv = None if env.get("UV_PROJECT_ENVIRONMENT") else shutil.which("uv", path=env.get("PATH"))
    if not uv:
        return None
    try:
        names = [n for n in git.out("ls-files", "-z", "--", "uv.lock", "*/uv.lock", cwd=wt).split("\0") if n]
        if len(names) != 1:
            return None
        with open(os.path.join(wt, names[0]), "rb") as handle:
            lock = handle.read()
    except (OSError, Failure):
        return None
    root = cache_root or env.get("NS_VENV_CACHE") or os.path.join(os.path.expanduser("~"), ".cache", "ns-venvs")
    extra = f"{_uv_version(uv, env)}|{sysconfig.get_platform()}"
    return os.path.join(root, venv_key(lock, f"py{sys.version_info[0]}.{sys.version_info[1]}", extra))


LOCK_WAIT_SECONDS = float(os.environ.get("NS_VENV_LOCK_WAIT", "120"))
LOCK_POLL_SECONDS = 0.5


def _editable_files(site, name):
    """The `.pth` and finder files of exactly this project: `__editable__.<name>-<version>.pth` and
    `__editable___<name>_<version>_finder.py`, never another project whose name merely contains it."""
    pattern = "[-_.]+".join(re.escape(part) for part in re.split(r"[-_.]+", name))
    wanted = re.compile(rf"__editable__\.{pattern}-.*|__editable___{pattern}_\d.*", re.IGNORECASE)
    try:
        return [os.path.join(site, f) for f in os.listdir(site) if wanted.fullmatch(f)]
    except OSError:
        return []


def drop_stale_editables(venv, exists=os.path.exists):
    """Remove the install records of editable projects whose source folder is gone (the worktree of an earlier
    merge). Without this the next `uv run` finds a dangling .pth and a dist-info that claims the project is
    installed. Returns the names removed; never raises."""
    removed = []
    try:
        dists = glob.glob(os.path.join(venv, "lib*", "python*", "site-packages", "*.dist-info"))
        dists += glob.glob(os.path.join(venv, "Lib", "site-packages", "*.dist-info"))
        for dist in dists:
            try:
                with open(os.path.join(dist, "direct_url.json"), encoding="utf-8") as handle:
                    info = json.load(handle)
            except (OSError, ValueError):
                continue
            url = info.get("url", "") if isinstance(info, dict) else ""
            dir_info = info.get("dir_info") if isinstance(info, dict) else None
            if not (isinstance(dir_info, dict) and dir_info.get("editable") and url.startswith("file://")):
                continue
            source = urllib.parse.unquote(urllib.parse.urlparse(url).path)
            if os.name == "nt" and re.match(r"^/[A-Za-z]:", source):
                source = source[1:]
            if exists(source):
                continue
            site = os.path.dirname(dist)
            name = os.path.basename(dist)[: -len(".dist-info")].rsplit("-", 1)[0].replace("-", "_").lower()
            shutil.rmtree(dist, ignore_errors=True)
            for leftover in _editable_files(site, name):
                try:
                    os.remove(leftover)
                except OSError:
                    pass
            removed.append(name)
    except OSError:
        pass
    return removed


_STARTUP_FILES = ("sitecustomize.py", "usercustomize.py")


def _site_dirs(venv):
    return glob.glob(os.path.join(glob.escape(venv), "lib*", "python*", "site-packages")) + glob.glob(
        os.path.join(glob.escape(venv), "Lib", "site-packages"))


def _recorded_files(site):
    """Every path named in a dist-info RECORD of `site` (a file a package install owns)."""
    owned = set()
    for dist in glob.glob(os.path.join(glob.escape(site), "*.dist-info")):
        try:
            with open(os.path.join(dist, "RECORD"), encoding="utf-8", errors="replace") as handle:
                owned.update(line.split(",", 1)[0].replace("\\", "/") for line in handle)
        except OSError:
            continue
    return owned


def unowned_startup_files(venv):
    """Startup hooks no installed package owns: a `.pth`, `sitecustomize.py` or `usercustomize.py` in site-packages
    that is in no dist-info RECORD. Python runs these on every start, so one planted by a branch's tests would run
    in every later merge with the same lock."""
    found = []
    for site in _site_dirs(venv):
        try:
            names = [n for n in os.listdir(site) if n.endswith(".pth") or n in _STARTUP_FILES]
        except OSError:
            continue
        if names:
            owned = _recorded_files(site)
            found += [os.path.join(site, n) for n in names if n not in owned]
    return found


def site_packages_hash(venv):
    """sha256 of the sorted top-level site-packages entry names (cheap: one listdir). `.pth` and sitecustomize
    files are entries, so a planted one changes it."""
    names = []
    for site in _site_dirs(venv):
        try:
            names += [os.path.relpath(os.path.join(site, n), venv) for n in os.listdir(site)]
        except OSError:
            continue
    return hashlib.sha256("\0".join(sorted(names)).encode("utf-8", "replace")).hexdigest()


def venv_is_trusted(venv):
    """False when the warm venv changed since the hash recorded beside it, or holds a startup hook no package
    owns. A venv with no recorded hash (a run that crashed) is not trusted; no venv at all is."""
    if not os.path.isdir(venv):
        return True
    try:
        with open(venv + ".files", encoding="utf-8") as handle:
            recorded = handle.read().strip()
    except OSError:
        return False
    return recorded == site_packages_hash(venv) and not unowned_startup_files(venv)


def discard_venv(venv):
    shutil.rmtree(venv, ignore_errors=True)
    try:
        os.remove(venv + ".files")
    except OSError:
        pass


def seal_venv(venv):
    """After a test run: record the file-list hash, or delete the venv when the run left an unowned startup hook
    (a poisoned venv is never hashed). Never raises."""
    try:
        if not os.path.isdir(venv):
            return
        if unowned_startup_files(venv):
            say("[merge] test run left an unknown startup hook in the warm venv: dropping the venv")
            discard_venv(venv)
            return
        with open(venv + ".files", "w", encoding="utf-8", newline="\n") as handle:
            handle.write(site_packages_hash(venv) + "\n")
    except OSError:
        discard_venv(venv)


def acquire_venv_lock(lock, wait=None, clock=time.monotonic, sleep=time.sleep, out=None):
    """Take the flock without blocking forever: poll LOCK_NB, say once that another test run holds it, and give up
    after `wait` seconds (False). `clock` and `sleep` are injectable."""
    import fcntl

    limit = LOCK_WAIT_SECONDS if wait is None else wait
    out = out or say
    started, told = clock(), False
    while True:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except (BlockingIOError, PermissionError):
            pass
        waited = clock() - started
        if waited >= limit:
            return False
        if not told:
            out("[merge] waiting for another test run (venv lock)")
            told = True
        sleep(min(LOCK_POLL_SECONDS, max(0.0, limit - waited)))


def run_test_command(command, wt, git, env=None, cache_root=None, lock_wait=None, clock=time.monotonic,
                     sleep=time.sleep):
    """Run the --test command in `wt` and return its exit code (pipefail: "pytest | tail" must fail when pytest
    fails). With a warm venv path the command sees UV_PROJECT_ENVIRONMENT, and a flock keeps two merges on the
    same VM from syncing one venv at the same time. The wait for the flock is capped (LOCK_WAIT_SECONDS); after
    that the command runs with a fresh private venv that is deleted afterwards. Editable installs that point at a
    deleted worktree are dropped before the run."""
    env = dict(os.environ if env is None else env)
    venv, lock, private = warm_venv_path(wt, git, env, cache_root), None, None
    if venv:
        try:
            os.makedirs(os.path.dirname(venv), exist_ok=True)
            lock = open(venv + ".lock", "a")  # noqa: SIM115 - held across the test run
            if acquire_venv_lock(lock, lock_wait, clock, sleep):
                if not venv_is_trusted(venv):
                    say("[merge] warm venv changed since its last run: rebuilding it")
                    discard_venv(venv)
                drop_stale_editables(venv)
                env["UV_PROJECT_ENVIRONMENT"] = venv
            else:
                lock.close()
                lock = None
                say("[merge] venv lock still busy: using a fresh venv for this run")
                private = tempfile.mkdtemp(prefix="ns-venv-")
                env["UV_PROJECT_ENVIRONMENT"] = os.path.join(private, "venv")
        except (OSError, ImportError):
            if lock:
                lock.close()
            lock = None
    try:
        return subprocess.call([shutil.which("bash") or "bash", "-o", "pipefail", "-c", command], cwd=wt, env=env)
    finally:
        if lock:
            seal_venv(venv)
            lock.close()  # closing releases the flock
        if private:
            shutil.rmtree(private, ignore_errors=True)


def ls_heads(git, remote):
    heads = {}
    for line in git.out("ls-remote", "--heads", remote).splitlines():
        sha, _, ref = line.partition("\t")
        if ref.startswith("refs/heads/"):
            heads[ref[len("refs/heads/"):]] = sha
    return heads


class Merger:
    def __init__(self, args):
        self.args = args
        self.git = Git(os.getcwd())
        self.seconds = {}
        self.tmp = tempfile.mkdtemp(prefix="ns-merge-")
        self.worktrees = []
        self.use_merge_tree = (git_version(self.git) >= (2, 38) and not os.environ.get("NS_MERGE_NO_MERGE_TREE"))

    # -- worktrees
    def worktree(self, name, sha):
        path = os.path.join(self.tmp, name)
        self.git.run("worktree", "add", "--quiet", "--detach", "--force", path, sha)
        self.worktrees.append(path)
        return path

    def cleanup(self):
        for path in self.worktrees:
            self.git.run("worktree", "remove", "--force", path, check=False)
        self.git.run("worktree", "prune", check=False)
        shutil.rmtree(self.tmp, ignore_errors=True)
        refs = self.git.run("for-each-ref", "--format=%(refname)", "refs/ns-merge/", check=False).stdout.split()
        for ref in refs:
            self.git.run("update-ref", "-d", ref, check=False)

    def timed(self, step, started):
        self.seconds[step] = round(time.time() - started, 2)

    # -- precheck
    def conflicts_between(self, a, b):
        """The files that conflict when merging b into a (both are shas)."""
        if self.use_merge_tree:
            done = self.git.run("merge-tree", "--write-tree", "--name-only", "-z", "--no-messages", a, b,
                                check=False)
            if done.returncode == 0:
                return []
            if done.returncode != 1:
                raise Failure("git merge-tree failed: " + done.stderr.decode("utf-8", "replace").strip()[-300:])
            return parse_merge_tree(done.stdout)
        return self.trial_merge(a, b)

    def trial_merge(self, a, b):
        wt = self.scratch
        self.git.run("checkout", "--quiet", "--force", "--detach", a, cwd=wt)
        done = self.git.run("merge", "--no-commit", "--no-ff", "--no-edit", b, cwd=wt, check=False)
        files = []
        if done.returncode != 0:
            files = sorted({f for f in self.git.run("diff", "--name-only", "--diff-filter=U", "-z", cwd=wt,
                                                       check=False).stdout.split("\0") if f})
        if self.git.run("merge", "--abort", cwd=wt, check=False).returncode != 0:
            self.git.run("checkout", "--quiet", "--force", "--detach", a, cwd=wt)
        return files

    def precheck(self, shas):
        names = sorted(shas)
        if not self.use_merge_tree:
            self.scratch = self.worktree("trial", shas[names[0]])
        pairs = []
        for a, b in itertools.combinations(names, 2):
            files = self.conflicts_between(shas[a], shas[b])
            if files:
                pairs.append({"a": a, "b": b, "files": files,
                              "auto": [f for f in files if union_ok(f)]})
        return pairs

    # -- merge
    def unmerged(self, wt):
        return sorted({f for f in self.git.run("diff", "--name-only", "--diff-filter=U", "-z", cwd=wt,
                                                  check=False).stdout.split("\0") if f})

    def union_resolve(self, wt, path):
        """Resolve one file with `git merge-file --union`. Returns False when the file is not eligible."""
        listing = self.git.run("ls-files", "-u", "-z", "--", path, cwd=wt).stdout.split("\0")
        stages = {}
        for entry in listing:
            meta, _, name = entry.partition("\t")
            if name == path and meta:
                mode, sha, stage = meta.split()
                stages[int(stage)] = (mode, sha)
        if 2 not in stages or 3 not in stages or stages[2][0] != "100644" or stages[3][0] != "100644":
            return False
        blobs = {}
        for stage in (1, 2, 3):
            if stage in stages:
                data = self.git.run("cat-file", "blob", stages[stage][1], cwd=wt, text=False).stdout
            else:
                data = b""  # add/add: no common ancestor
            try:
                data.decode("utf-8-sig")
            except UnicodeDecodeError:
                return False
            blobs[stage] = data[3:] if data.startswith(b"\xef\xbb\xbf") else data
        files = {}
        for stage, data in blobs.items():
            files[stage] = os.path.join(self.tmp, f"stage{stage}")
            with open(files[stage], "wb") as handle:
                handle.write(data)
        done = self.git.run("merge-file", "-p", "--union", files[2], files[1], files[3], cwd=wt, check=False,
                            text=False)
        if done.returncode < 0 or done.returncode > 127:
            return False
        with open(os.path.join(wt, path), "wb") as handle:
            handle.write(done.stdout)  # bytes: UTF-8 without a BOM, line endings as the branches wrote them
        self.git.run("add", "--", path, cwd=wt)
        return True

    def staged_markers(self, wt):
        diff = self.git.run("diff", "--cached", "-U0", "--no-color", "--no-ext-diff", "--no-renames", "HEAD",
                            cwd=wt).stdout
        return added_markers(diff)

    def merge_one(self, wt, name, sha, into):
        """Merge one branch. Returns ("merged"|"contained"|"conflict"|"refused", files, auto)."""
        message = f"Merge branch '{name}' into {into}"
        done = self.git.run("merge", "--no-ff", "--no-commit", "-m", message, sha, cwd=wt, check=False)
        pending = self.git.run("rev-parse", "-q", "--verify", "MERGE_HEAD", cwd=wt, check=False).returncode == 0
        if done.returncode == 0 and not pending:
            return "contained", [], []
        auto, hard = [], []
        if done.returncode != 0:
            for path in self.unmerged(wt):
                if union_ok(path) and self.union_resolve(wt, path):
                    auto.append(path)
                else:
                    hard.append(path)
            leftover = self.unmerged(wt)
            if leftover or hard or not pending:
                if pending:
                    self.git.run("merge", "--abort", cwd=wt, check=False)
                return "conflict", sorted(set(hard + leftover)) or ["(" + done.stderr.decode(
                    "utf-8", "replace").strip()[:120] + ")"], auto
        bad = self.staged_markers(wt)
        if bad:
            self.git.run("merge", "--abort", cwd=wt, check=False)
            return "refused", bad, auto
        self.git.run("commit", "--no-verify", "--no-edit", "--quiet", cwd=wt)
        return "merged", [], auto

    # -- the whole run
    def run(self):
        args = self.args
        result = {"version": 1, "status": "error", "base": args.base, "into": args.into, "merged": [],
                  "conflicted": [], "refused": [], "skipped": [], "conflict_pairs": [], "order": [],
                  "test_exit": None, "head": None, "pushed": False, "seconds": self.seconds}
        started_all = time.time()
        try:
            self.merge_all(result)
        except Failure as error:
            result["error"] = str(error)
            say("error: " + str(error))
            result["status"] = "error"
        finally:
            self.cleanup()
        self.seconds["total"] = round(time.time() - started_all, 2)
        return self.finish(result)

    def merge_all(self, result):
        args, git = self.args, self.git
        if not INTO_PATTERN.match(args.into) or args.into in PROTECTED or args.into == args.base:
            raise Failure(f"--into must be agent/integration-NAME or integration/NAME, not {args.into!r}")
        for pattern in args.branches:
            if not BRANCH_PATTERN.match(pattern) or ".." in pattern:
                raise Failure(f"not a usable branch name or glob: {pattern!r}")
        started = time.time()
        say("[merge] listing branches of the fork")
        heads = ls_heads(git, args.remote)
        if not args.base:
            head = git.out("ls-remote", "--symref", args.remote, "HEAD").splitlines()
            match = re.match(r"ref: refs/heads/(\S+)\s+HEAD", head[0]) if head else None
            if not match:
                raise Failure("could not tell the default branch of the fork; pass --base")
            args.base = result["base"] = match.group(1)
        if args.base not in heads:
            raise Failure(f"base branch {args.base} not found on the fork")
        if args.into in heads:
            raise Failure(f"{args.into} already exists on the fork; pick another --into (merge never rewrites a branch)")
        # A glob never sweeps in an integration branch (a stale one from an earlier merge); naming it still works.
        globbed = {n: s for n, s in heads.items() if not INTO_PATTERN.match(n)}
        wanted, unmatched = match_branches(args.branches, globbed, exclude=PROTECTED + (args.base, args.into))
        for pattern in args.branches:
            if any(ch in pattern for ch in GLOB_CHARS):
                for name in sorted(heads):
                    if (INTO_PATTERN.match(name) and fnmatch.fnmatchcase(name, pattern)
                            and name not in PROTECTED + (args.base, args.into)):
                        result["skipped"].append({"branch": name, "reason": "an integration branch; name it explicitly to merge it"})
        for pattern in args.branches:
            if pattern in PROTECTED + (args.base, args.into):
                result["skipped"].append({"branch": pattern, "reason": "the base, the integration branch or protected"})
        for pattern in unmatched:
            result["skipped"].append({"branch": pattern, "reason": "no branch matches this glob"})
        branches, shas, missing = [], {}, []
        for name in wanted:
            if name in heads:
                branches.append(name)
            else:
                result["skipped"].append({"branch": name, "reason": "not found on the fork"})
                missing.append(name)
        if missing:
            raise Failure("named branch(es) not found on the fork: " + ", ".join(missing))
        if not branches:
            raise Failure("no branch to merge")
        if len(branches) > MAX_BRANCHES:
            raise Failure(f"{len(branches)} branches is more than the limit of {MAX_BRANCHES}")
        say(f"[merge] fetching {args.base} and {len(branches)} branch(es)")
        fetch = ["fetch", "--quiet", "--no-tags"]
        if git.out("rev-parse", "--is-shallow-repository", check=False) == "true":
            fetch.append("--unshallow")
        git.run(*fetch, args.remote, *[f"+refs/heads/{n}:refs/ns-merge/{n}" for n in [args.base] + branches])
        base_sha = git.out("rev-parse", "refs/ns-merge/" + args.base)
        for name in list(branches):
            sha = git.out("rev-parse", "refs/ns-merge/" + name)
            if git.run("merge-base", "--is-ancestor", sha, base_sha, check=False).returncode == 0:
                branches.remove(name)
                result["skipped"].append({"branch": name, "reason": f"already in {args.base}"})
            else:
                shas[name] = sha
        self.timed("fetch", started)
        if not branches:
            raise Failure(f"every branch is already in {args.base}; nothing to merge")

        started = time.time()
        say("[merge] checking {} pair(s) for conflicts ({})".format(
            len(branches) * (len(branches) - 1) // 2, "git merge-tree" if self.use_merge_tree else "trial merges"))
        pairs = self.precheck(shas)
        order = order_branches(branches, pairs)
        result["conflict_pairs"], result["order"] = pairs, order
        for pair in pairs:
            say("[merge] conflict: {} <-> {}: {}{}".format(pair["a"], pair["b"], ", ".join(pair["files"]),
                                                        " (auto: {})".format(", ".join(pair["auto"])) if pair["auto"] else ""))
        self.timed("precheck", started)

        started = time.time()
        wt = self.worktree("integration", base_sha)
        for name in order:
            status, files, auto = self.merge_one(wt, name, shas[name], args.into)
            for path in auto:
                say(f"[merge] {name}: union-merged {path}")
            if status == "merged":
                result["merged"].append(name)
                say(f"[merge] merged {name}")
            elif status == "contained":
                result["skipped"].append({"branch": name, "reason": f"already contained in {args.into}"})
            elif status == "conflict":
                with_ = sorted({p["b"] if p["a"] == name else p["a"] for p in pairs if name in (p["a"], p["b"])
                                  and [f for f in p["files"] if f not in p["auto"]]})
                result["conflicted"].append({"branch": name, "files": files, "with": with_, "auto": auto})
                say("[merge] CONFLICT {}: {}".format(name, ", ".join(files)))
            else:
                result["refused"].append({"branch": name, "files": files})
                say("[merge] REFUSED {}: conflict markers in {}".format(name, ", ".join(files)))
        result["head"] = git.out("rev-parse", "HEAD", cwd=wt)
        self.timed("merge", started)

        left = result["conflicted"] or result["refused"]
        # Belt and braces: the tree about to be pushed must not carry markers its branches did not bring in.
        final = added_markers(git.run("diff", "-U0", "--no-color", "--no-ext-diff", "--no-renames", base_sha,
                                      "HEAD", cwd=wt).stdout)
        if final:
            result["refused"].append({"branch": args.into, "files": final})
            say("[merge] REFUSED: conflict markers in " + ", ".join(final))
            left = True
        if left:
            result["status"] = "conflicts" if result["conflicted"] else "refused"
        elif args.test:
            started = time.time()
            say("[merge] running tests: " + args.test)
            sys.stdout.flush()
            # pipefail: "pytest | tail" must fail when pytest fails
            code = run_test_command(args.test, wt, git)
            result["test_exit"] = code
            self.timed("test", started)
            moved = git.run("rev-parse", "HEAD", cwd=wt, check=False).stdout.strip()
            if moved != result["head"]:
                result["test_head"] = moved
                raise Failure("the --test command moved HEAD from {} to {}; nothing was pushed".format(
                    result["head"], moved or "an unknown commit"))
            result["status"] = "ok" if code == 0 else "tests-failed"
            if code != 0:
                say(f"[merge] tests exited {code}; nothing was pushed")
        else:
            result["status"] = "ok"
            say("[merge] no test command given; the tests were not run")
        publish = result["status"] == "ok" or (args.push_partial and not final and result["status"] in
                                               ("conflicts", "refused"))
        if publish:
            started = time.time()
            say(f"[merge] pushing {args.into}")
            done = git.run("push", "--porcelain", args.remote, result["head"] + ":refs/heads/" + args.into,
                           cwd=wt, timeout=600)
            ref = "refs/heads/" + args.into
            rejected, accepted = [], False
            for line in done.stdout.splitlines():  # porcelain: <flag> TAB <from>:<to> TAB <summary>
                parts = line.split("\t")
                if len(parts) >= 2 and parts[1].split(":")[-1] == ref:
                    if parts[0].strip() == "!":
                        rejected.append(line.strip())
                    else:
                        accepted = True
            result["pushed"] = accepted and not rejected
            if not result["pushed"]:
                raise Failure(f"the push of {args.into} was rejected or could not be confirmed"
                              + (": " + "; ".join(rejected) if rejected else ""))
            self.timed("push", started)

    def finish(self, result):
        args = self.args
        status = result["status"]
        code = {"ok": EXIT_OK, "tests-failed": EXIT_TESTS, "conflicts": EXIT_CONFLICTS,
                "refused": EXIT_REFUSED}.get(status, EXIT_ERROR)
        if args.flow:
            if status == "ok" and result["pushed"]:
                say(marker("NS_INTEGRATE_DONE", args.nonce))
            elif status in ("conflicts", "refused"):
                names = [c["branch"] for c in result["conflicted"]] + [r["branch"] for r in result["refused"]]
                say("{} {}".format(marker("NS_INTEGRATE_CONFLICT", args.nonce), " ".join(names)))
                code = code or EXIT_CONFLICTS
        say("{} {}".format(RESULT_MARKER, json.dumps(result, sort_keys=True, separators=(",", ":"))))
        return code


def parse_args(argv):
    parser = argparse.ArgumentParser(prog="ns-merge", description=__doc__.split("\n\n")[0])
    parser.add_argument("--remote", required=True, help="git remote name or URL of the fork")
    parser.add_argument("--base", default="", help="default: the fork's default branch")
    parser.add_argument("--into", required=True)
    parser.add_argument("--test", default="", help="command that must pass before the push")
    parser.add_argument("--push-partial", action="store_true",
                        help="push the integration branch even when branches are left in conflict")
    parser.add_argument("--flow", action="store_true", help="also print the NS_INTEGRATE_* lines of ns flow")
    parser.add_argument("--nonce", default="")
    parser.add_argument("branches", nargs="+")
    return parser.parse_args(argv)


def main(argv=None):
    return Merger(parse_args(sys.argv[1:] if argv is None else argv)).run()


if __name__ == "__main__":
    sys.exit(main())
