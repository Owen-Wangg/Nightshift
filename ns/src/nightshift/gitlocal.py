"""The local git repository: which GitHub repo it is, and packaging local changes for ns exec."""

from __future__ import annotations

import atexit
import contextlib
import contextvars
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from .config import NsError
from .output import say

_GITHUB_URL = re.compile(
    r"^(?:https?://(?:[^@/\s]+@)?(?:www\.)?github\.com(?::\d+)?/|git@github\.com:"
    r"|ssh://git@github\.com(?::\d+)?/)"
    r"(?P<owner>[A-Za-z0-9_.-]+)/(?P<name>[A-Za-z0-9_.-]+?)(?:\.git)?/*$", re.IGNORECASE
)
_SLUG = re.compile(r"^(?P<owner>[A-Za-z0-9_.-]+)/(?P<name>[A-Za-z0-9_.-]+)$")
# Each snapshot gets its own ref and bundle name, so parallel ns runs in one repo don't collide.
SNAPSHOT_REF = "refs/ns/exec"


@dataclass
class RepoSpec:
    slug: str            # owner/name of the upstream repository
    upstream: str        # https clone URL of the upstream
    fork: str | None     # https URL of the developer's fork, or None if they own the repo

    def to_json(self) -> dict:
        return {"slug": self.slug, "upstream": self.upstream, "fork": self.fork}


def parse_github(url_or_slug: str) -> tuple[str, str] | None:
    """(owner, name) for a GitHub URL or owner/name, else None."""
    match = _GITHUB_URL.match(url_or_slug.strip()) or _SLUG.match(url_or_slug.strip())
    if not match:
        return None
    owner, name = match.group("owner"), match.group("name")
    if name.lower().endswith(".git"):
        name = name[:-4]
    if not name or set(name) == {"."} or set(owner) == {"."} or owner.startswith("-"):
        return None
    return owner, name


def https_url(owner: str, name: str) -> str:
    return f"https://github.com/{owner}/{name}.git"


def repo_spec(owner: str, name: str, github_user: str, fork_name: str | None = None) -> RepoSpec:
    """fork_name is the repository name of the developer's fork when it differs from the upstream's."""
    fork = None if owner.lower() == github_user.lower() else https_url(github_user, fork_name or name)
    return RepoSpec(slug=f"{owner}/{name}", upstream=https_url(owner, name), fork=fork)


def _printable(text: str) -> str:
    """File names that are not valid UTF-8 come back as lone surrogates; make them safe to print."""
    return text.encode("utf-8", "replace").decode("utf-8")


def _git(*args: str, cwd: Path | str | None = None, env: dict | None = None, check: bool = True,
         strip: bool = True, stdin: str | None = None) -> str:
    if shutil.which("git") is None:
        raise NsError("git isn't installed or isn't on PATH.")
    # stdin goes as bytes: text mode on Windows turns "\n" into "\r\n", which git reads as part of the line.
    data = None if stdin is None else stdin.encode("utf-8", "surrogateescape")
    raw = subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, check=False, input=data)
    result = subprocess.CompletedProcess(raw.args, raw.returncode, raw.stdout.decode("utf-8", "surrogateescape"),
                                         raw.stderr.decode("utf-8", "surrogateescape"))
    if check and result.returncode != 0:
        message = result.stderr.strip() or result.stdout.strip()
        raise NsError(f"git {' '.join(args[:2])} failed: {_printable(message)}")
    return result.stdout.strip() if strip else result.stdout


def repo_root(cwd: Path | str | None = None, hint: str = "") -> Path:
    if shutil.which("git") is None:
        raise NsError("git isn't installed or isn't on PATH.")
    if cwd is not None and not Path(cwd).is_dir():
        raise NsError(f"{cwd} isn't a directory.")
    found = _find_toplevel(Path(cwd) if cwd is not None else Path.cwd())
    if found is not None:  # the same answer as `git rev-parse --show-toplevel`, without a process
        return found
    try:
        return Path(_git("rev-parse", "--show-toplevel", cwd=cwd))
    except NsError:
        raise NsError("This isn't a git repository. `cd` into a repo or `git clone` one first." + hint) from None


_GIT_ENV_OVERRIDES = ("GIT_DIR", "GIT_WORK_TREE", "GIT_CEILING_DIRECTORIES", "GIT_DISCOVERY_ACROSS_FILESYSTEM",
                      "GIT_COMMON_DIR", "GIT_INDEX_FILE")


def _gitdir_of(root: Path) -> Path | None:
    """The git directory of a work tree whose top is root, read from the files (no git process), or None."""
    dot = root / ".git"
    try:
        if dot.is_dir():
            return dot if (dot / "HEAD").is_file() else None
        if dot.is_file():
            text = dot.read_text(encoding="utf-8", errors="replace").strip()
            if text.startswith("gitdir:"):
                target = Path(text[len("gitdir:"):].strip())
                target = target if target.is_absolute() else root / target
                return target if (target / "HEAD").is_file() else None
    except OSError:
        pass
    return None


def _common_dir(gitdir: Path) -> Path:
    """The shared git directory (refs, config); the same as gitdir except in a linked worktree."""
    try:
        text = (gitdir / "commondir").read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return gitdir
    common = Path(text)
    return (common if common.is_absolute() else gitdir / common).resolve()


def _find_toplevel(start: Path) -> Path | None:
    """The top of the work tree containing start, found by walking up to a .git entry. None when that is not
    clear-cut (git environment overrides, inside a .git folder, no repository found): ask git then."""
    if any(os.environ.get(name) for name in _GIT_ENV_OVERRIDES):
        return None
    try:
        # win32: no resolve(); it turns subst drives, junctions and mapped drives into a spelling git does not use
        here = Path(os.path.abspath(start)) if sys.platform == "win32" else start.resolve()
    except OSError:
        return None
    if ".git" in here.parts:
        return None
    for folder in (here, *here.parents):
        if (folder / ".git").exists():
            return folder if _gitdir_of(folder) is not None else None
    return None


_REMOTES_CACHE: dict[tuple, dict[str, str]] = {}
_REMOTES_LOCK = threading.Lock()


def _stat_sig(path: Path) -> tuple[int, int] | None:
    try:
        st = path.stat()
    except OSError:
        return None
    return st.st_mtime_ns, st.st_size


def _config_signature(root: Path) -> tuple:
    """Changes when a git config file (or a GIT_CONFIG_* variable) changes, so a cached remote list is not stale."""
    gitdir = _gitdir_of(root)
    files = [Path.home() / ".gitconfig", Path.home() / ".config" / "git" / "config"]
    if gitdir is not None:
        files.insert(0, _common_dir(gitdir) / "config")
    env = tuple(sorted((k, v) for k, v in os.environ.items()
                       if k.startswith("GIT_CONFIG") or k in ("HOME", "XDG_CONFIG_HOME")))
    return tuple(_stat_sig(f) for f in files), env


def clear_caches() -> None:
    """Forget the per-process remote lists and saved work tree state (for tests)."""
    with _REMOTES_LOCK:
        _REMOTES_CACHE.clear()
    _STATE.clear()
    _PROBE.clear()


def remotes(root: Path) -> dict[str, str]:
    """Every remote URL: one `git config --get-regexp` call per process, cached until a config file changes."""
    cache_key = (str(root), _config_signature(root))
    with _REMOTES_LOCK:
        cached = _REMOTES_CACHE.get(cache_key)
    if cached is not None:
        return dict(cached)
    # Not `git remote -v`: splitting it on whitespace breaks on URLs and names containing spaces.
    # -z separates entries with NUL and key from value with a newline, so a name with spaces survives.
    out = _git("config", "-z", "--get-regexp", r"^remote\..*\.url$", cwd=root, check=False, strip=False)
    found: dict[str, str] = {}
    for entry in out.split("\0"):
        key, _, url = entry.partition("\n")
        name = key[len("remote."):-len(".url")]
        if name and url.strip() and name not in found:
            found[name] = url.strip()
    result = dict(sorted(found.items()))  # the order `git remote -v` used
    with _REMOTES_LOCK:
        _REMOTES_CACHE[cache_key] = result
    return dict(result)


def detect_repo(github_user: str, cwd: Path | str | None = None) -> RepoSpec:
    """The GitHub repository the current directory belongs to.

    Uses the `upstream` remote if there is one (the original repo of a fork checkout),
    otherwise `origin`.
    """
    root = repo_root(cwd, hint=" For `ns run` you can also pass --repo owner/name.")
    found = remotes(root)
    for name in ("upstream", "origin"):
        if name in found and (parsed := parse_github(found[name])):
            owner, repo = parsed
            fork_name = None
            if owner.lower() != github_user.lower():
                fork_name = _fork_name(found, github_user)
                if fork_name is None:
                    say(f"ns: no 'fork' or 'origin' remote points to {github_user}; assuming your fork is "
                    f"{github_user}/{repo}.")
            return repo_spec(owner, repo, github_user, fork_name)
    raise NsError("Couldn't find a GitHub remote (origin or upstream) in this repository. "
                  "Pass --repo owner/name.")


def _fork_name(found: dict[str, str], github_user: str) -> str | None:
    """Repository name of the remote named fork, or origin, that points to github_user."""
    for remote in ("fork", "origin"):
        parsed = parse_github(found[remote]) if remote in found else None
        if parsed and parsed[0].lower() == github_user.lower():
            return parsed[1]
    return None


def github_remote_urls(root: Path) -> list[str]:
    """https URLs of every GitHub remote, so the runtime can fetch the commits a bundle builds on."""
    urls = []
    for url in remotes(root).values():
        parsed = parse_github(url)
        if parsed and (https := https_url(*parsed)) not in urls:
            urls.append(https)
    return urls


@dataclass
class Snapshot:
    path: Path      # the bundle file
    ref: str        # ref name the commit has inside the bundle
    commit: str     # snapshot commit (your working tree, including uncommitted changes)
    kind: str       # "changes" (needs your remote branches), "history" (self-contained) or "files" (no history)
    size: int
    skipped: list[str] = field(default_factory=list)  # untracked files left out (secrets, big files)
    notes: list[str] = field(default_factory=list)    # things a bundle cannot carry (submodule state)

    @property
    def self_contained(self) -> bool:
        return self.kind != "changes"


# Untracked files like these are not bundled: they usually hold secrets. Matched on the file name,
# or on a directory in the path (.aws/, .ssh/, ...).
_SECRET_NAME = re.compile(
    r"^(\.env(\..*)?|.*\.env|\.envrc|\.(pgpass|boto|s3cfg)|.*\.(pem|key|p8|p12|pfx|jks|keystore|gpg|asc|tfvars|auto\.tfvars|tfvars\.json)"
    r"|id_(rsa|dsa|ecdsa|ed25519|xmss)(?!.*\.pub\Z).*"
    r"|credentials(\.(json|csv|ini|txt|yaml|yml))?|secrets?\.(json|ya?ml|toml|ini|txt|env)"
    r"|service[-_]account.*\.json|kubeconfig(\..*)?"
    r"|\.(npmrc|pypirc|netrc|git-credentials|htpasswd|dockercfg|my\.cnf|dev\.vars)|terraform\.tfstate.*"
    r"|.*\.(tfstate(\..*)?|kdbx)"
    r"|tokens?\.(txt|json|ya?ml)|.+-key\.json|firebase-adminsdk-.*\.json"
    r"|\.vault-token|application_default_credentials\.json|credentials\.tfrc\.json|.*\.ppk)\Z",
    re.IGNORECASE | re.DOTALL)  # DOTALL: a newline inside the name must not stop `.*` before `.pem`
_SECRET_OK = re.compile(r"^\.env\.(example|sample|template|dist)\Z", re.IGNORECASE)
_SECRET_DIRS = frozenset({".aws", ".ssh", ".gnupg", ".kube", ".azure"})
# Token patterns and their literals. kiro/ns-remote (safety branch filter) keeps the same tuples;
# ns/tests/test_secret_filter_drift.py fails when the two differ.
SECRET_TOKEN_PATTERNS = (
    # PEM and OpenSSH private keys, a PGP private key block
    rb"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----",
    # AWS access key ids
    rb"(?<![A-Za-z0-9])(?:AKIA|ASIA)[0-9A-Z]{16}(?![A-Za-z0-9])",
    # GitHub tokens
    rb"(?<![A-Za-z0-9_])(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{50,})(?![A-Za-z0-9_])",
    # Slack, Stripe live, Google API and GitLab personal access tokens
    rb"(?<![A-Za-z0-9])xox[abprs]-[0-9A-Za-z-]{10,}",
    rb"(?<![A-Za-z0-9])sk_live_[0-9A-Za-z]{16,}",
    rb"(?<![A-Za-z0-9_-])AIza[0-9A-Za-z_-]{35}(?![0-9A-Za-z_-])",
    rb"(?<![A-Za-z0-9_-])glpat-[0-9A-Za-z_-]{20,}",
)
_SECRET_CONTENT = re.compile(b"|".join(SECRET_TOKEN_PATTERNS))
MAX_UNTRACKED_BYTES = 10 * 1024 * 1024
# Every match of _SECRET_CONTENT contains one of these. bytearray.find is far faster than the regex, so the
# regex only runs on a chunk that holds a literal.
_SECRET_LITERALS = (b"-----BEGIN ", b"AKIA", b"ASIA", b"ghp_", b"gho_", b"ghu_", b"ghs_", b"ghr_", b"github_pat_",
                    b"xox", b"sk_live_", b"AIza", b"glpat-")
SCAN_CHUNK_BYTES = 1024 * 1024  # content scan reads this much at a time
SCAN_OVERLAP_BYTES = 512  # kept from the previous chunk; longer than any pattern (UTF-16 key header is 62)
MAX_UNTRACKED_TOTAL_BYTES = 100 * 1024 * 1024  # all new files together
STALE_REF_SECONDS = 24 * 3600


def _skip_untracked(root: Path, max_bytes: int, env: dict | None = None) -> list[str]:
    """Files new since HEAD (untracked, or staged with git add) that ns exec should not bundle.

    Run after `git add --all` on the temporary index, so a secret you staged is seen too.
    Files already in HEAD are not listed: they are sent as before.
    """
    out = _git("diff", "--cached", "--name-only", "--diff-filter=A", "--no-renames", "-z", cwd=root, env=env,
               check=False, strip=False)
    return [rel for rel in filter(None, out.split("\0")) if _should_skip(root, rel, max_bytes)]


def _should_skip(root: Path, rel: str, max_bytes: int) -> bool:
    parts = rel.split("/")
    name = parts[-1]
    if _SECRET_DIRS.intersection(p.lower() for p in parts[:-1]):
        return True
    if name.lower() == "config.json" and len(parts) > 1 and parts[-2].lower() == ".docker":
        return True  # registry credentials; the rest of .docker/ is ordinary
    try:
        too_big = (root / rel).lstat().st_size > max_bytes  # a symlink is stored as a link, not its target
    except OSError:
        too_big = False
    if too_big or (_SECRET_NAME.match(name) and not _SECRET_OK.match(name)):
        return True
    return _has_secret_content(root / rel)


def _looks_utf16(head: bytes) -> bool:
    """A byte order mark, or one byte of every pair being NUL (ASCII text in UTF-16)."""
    if head.startswith((b"\xff\xfe", b"\xfe\xff")):
        return True
    return any(len(half) >= 4 and half.count(0) * 10 >= len(half) * 9 for half in (head[0::2], head[1::2]))


def _has_secret_content(path: Path) -> bool:
    """True when the file holds a private-key header, an AWS access key id or a GitHub token.

    Reads the whole file, text or binary, in 1 MiB chunks that overlap by 512 bytes, so a match across a
    chunk boundary is found, and stops at the first match. Files above MAX_UNTRACKED_BYTES are not read
    (they are skipped by size). UTF-16 text (PowerShell redirection writes it) is also scanned with its
    NUL bytes removed.
    """
    search = _SECRET_CONTENT.search
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_UNTRACKED_BYTES:
            return False
        with path.open("rb") as handle:
            buf = bytearray(SCAN_OVERLAP_BYTES + SCAN_CHUNK_BYTES)
            view = memoryview(buf)
            keep = 0
            utf16 = None
            while True:
                got = handle.readinto(view[keep:])
                if not got:
                    return False
                end = keep + got
                if utf16 is None:
                    utf16 = _looks_utf16(bytes(view[:min(end, 8192)]))
                if any(buf.find(lit, 0, end) >= 0 for lit in _SECRET_LITERALS) and search(view[:end]):
                    return True
                if utf16 and search(bytes(view[:end]).replace(b"\0", b"")):
                    return True
                keep = min(SCAN_OVERLAP_BYTES, end)
                view[:keep] = bytes(view[end - keep:end])
    except OSError:
        return False


def _warn_modified_secrets(root: Path, env: dict) -> None:
    """Modified tracked files with secret-looking names or contents are still sent; say so.

    Only a warning: dropping a tracked file from the snapshot would turn into a deletion on the runtime.
    """
    out = _git("diff", "--cached", "--name-only", "--diff-filter=M", "--no-renames", "-z", cwd=root, env=env,
               check=False, strip=False)
    _warn_secret_paths(root, list(filter(None, out.split("\0"))))


def _warn_secret_paths(root: Path, rels: list[str]) -> None:
    for rel in rels:
        parts = rel.split("/")
        name = parts[-1]
        named = _SECRET_NAME.match(name) and not _SECRET_OK.match(name)
        if named or _SECRET_DIRS.intersection(p.lower() for p in parts[:-1]):
            say(f"ns: warning: tracked file {rel} looks like a secret and its changes are being sent")
        elif _has_secret_content(root / rel):
            say(f"ns: warning: tracked file {rel} contains what looks like a key or token and its changes are being sent")


def _file_size(root: Path, rel: str) -> int:
    try:
        return (root / rel).lstat().st_size
    except OSError:
        return 0


def _gitlinks(root: Path) -> list[str]:
    """Paths of registered submodules (gitlinks in the index)."""
    out = _git("ls-files", "--stage", "-z", cwd=root, check=False, strip=False)
    return [entry.split("\t", 1)[1] for entry in out.split("\0") if entry.startswith("160000 ") and "\t" in entry]


def _submodule_notes(root: Path, paths: list[str] | None = None) -> list[str]:
    """Submodules whose local state a bundle cannot carry: only the commit they point to is recorded.

    paths: the submodules to look at (those `git status` reports as changed); None asks git for all of them.
    """
    notes = []
    for path in (_gitlinks(root) if paths is None else paths):
        sub = root / path
        if not (sub / ".git").exists():
            continue
        dirty = _git("status", "--porcelain", cwd=sub, check=False)
        if dirty:
            notes.append(f"submodule {path} has uncommitted changes that are not sent")
        elif _git("submodule", "status", "--", path, cwd=root, check=False).startswith("+"):
            notes.append(f"submodule {path} is at a commit that may not exist on GitHub")
    return notes


def sweep_stale_refs(root: Path, now: float | None = None) -> None:
    """Delete refs/ns/exec-* left by a killed run: they would keep a snapshot's objects alive."""
    out = _git("for-each-ref", "--format=%(refname) %(committerdate:unix)", f"{SNAPSHOT_REF}-*", cwd=root, check=False)
    cutoff = (time.time() if now is None else now) - STALE_REF_SECONDS
    for line in out.splitlines():
        ref, _, stamp = line.rpartition(" ")
        if ref and stamp.isdigit() and int(stamp) < cutoff:
            _git("update-ref", "-d", ref, cwd=root, check=False)


def is_shallow(root: Path) -> bool:
    return _git("rev-parse", "--is-shallow-repository", cwd=root, check=False) == "true"




# ------------------------------------------------------------------ work tree state (one `git status`)


@dataclass
class TreeState:
    """What one `git status --porcelain=v2 -z --branch --untracked-files=all` says about the work tree."""
    head: str | None                       # commit id of HEAD, None on a repository without commits
    changed: list[tuple[str, str, str]]    # tracked entries: (XY, submodule field, path)
    untracked: list[str]                   # untracked, not ignored (a nested repository ends in "/")

    @property
    def clean(self) -> bool:
        return not self.changed and not self.untracked


_STATE: dict[str, TreeState] = {}  # read at the start of ns exec, used by snapshot_bundle when the tree is dirty


def read_state(root: Path | str) -> TreeState:
    out = _git("status", "--porcelain=v2", "-z", "--branch", "--untracked-files=all", "--no-renames",
               cwd=root, strip=False)
    return _parse_state(out)


def _parse_state(out: str) -> TreeState:
    head: str | None = None
    changed: list[tuple[str, str, str]] = []
    untracked: list[str] = []
    for entry in filter(None, out.split("\0")):
        kind = entry[0]
        if entry.startswith("# branch.oid "):
            oid = entry[len("# branch.oid "):]
            head = None if oid == "(initial)" else oid
        elif kind == "1" and entry.count(" ") >= 8:
            fields = entry.split(" ", 8)
            changed.append((fields[1], fields[2], fields[8]))
        elif kind == "u" and entry.count(" ") >= 10:
            fields = entry.split(" ", 10)
            changed.append((fields[1], fields[2], fields[10]))
        elif kind == "?" and entry.startswith("? "):
            untracked.append(entry[2:])
    return TreeState(head, changed, untracked)


def prime_state(root: Path | str, state: TreeState) -> None:
    _STATE[str(root)] = state


def clean_pushed_commit(root: Path | str, state: TreeState) -> str | None:
    """HEAD's commit id when nothing differs from it and a remote-tracking branch already holds it, else None.

    Then the runtime can fetch the commit from GitHub and no bundle is needed. One more git call."""
    if not state.clean or not state.head:
        return None
    found = _git("for-each-ref", "--contains", state.head, "--count=1", "--format=%(refname)", "refs/remotes",
                 cwd=root, check=False)
    return state.head if found else None


# ------------------------------------------------------------------ one round of git calls, and the patch snapshot


MAX_PATCH_BYTES = 32 * 1024 * 1024  # a bigger `git diff` is sent as a bundle (git packs and compresses it)
_DIFF_ARGS = ("diff", "--binary", "--full-index", "--no-renames", "--no-ext-diff", "--no-textconv", "--no-color",
              "--src-prefix=a/", "--dst-prefix=b/", "--ignore-submodules=none", "HEAD")


def _capped_git(root, args, limit: int, env) -> object:
    """`git args` with stdout read in chunks. Past `limit` bytes only this git child is killed; the result has
    returncode -1 and no stdout (the caller sends a bundle instead). An Exception is returned, not raised."""
    try:
        proc = subprocess.Popen(["git", *args], cwd=root, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
    except Exception as error:  # noqa: BLE001
        return error
    errors: list[bytes] = []
    reader = threading.Thread(target=lambda: errors.append(proc.stderr.read()), daemon=True)  # no pipe deadlock
    reader.start()
    chunks, size, over = [], 0, False
    try:
        while True:
            chunk = proc.stdout.read(1 << 20)
            if not chunk:
                break
            size += len(chunk)
            if size > limit:
                over = True
                proc.kill()
                break
            chunks.append(chunk)
    except Exception as error:  # noqa: BLE001
        proc.kill()
        proc.wait()
        proc.stdout.close()
        proc.stderr.close()
        return error
    code = proc.wait()
    _join(reader)
    proc.stdout.close()
    proc.stderr.close()
    return subprocess.CompletedProcess(proc.args, -1 if over else code, b"" if over else b"".join(chunks),
                                       b"".join(errors))


@dataclass
class Probe:
    """What the first round of git calls at the start of ns exec found."""
    state: TreeState
    pushed: bool            # a remote-tracking branch contains HEAD
    diff: bytes | None      # `git diff --binary HEAD`, kept only for a dirty tree on a pushed HEAD; else None
    autocrlf: str | None = None  # `git config --get core.autocrlf` (lower case, "" when unset); None: not read


_PROBE: dict[str, Probe] = {}


def probe(root: Path | str) -> Probe:
    """`git status`, `for-each-ref --contains HEAD`, `git diff --binary HEAD` and `config core.autocrlf` as one
    parallel round (each is a process that costs 0.3 to 0.5 s on Windows; run apart they add up). The diff is
    kept only for a dirty tree on a pushed HEAD. Raises like read_state when `git status` fails."""
    if shutil.which("git") is None:
        raise NsError("git isn't installed or isn't on PATH.")
    out: dict[str, object] = {}

    def run(name: str, args: tuple[str, ...]) -> None:
        # No opportunistic index refresh for the diff: the user's index is never written by ns.
        extra = {"env": dict(os.environ, GIT_OPTIONAL_LOCKS="0")} if name == "diff" else {}
        if name == "diff":
            out[name] = _capped_git(root, args, MAX_PATCH_BYTES, extra["env"])
            return
        try:
            out[name] = subprocess.run(["git", *args], cwd=root, capture_output=True, check=False, **extra)
        except Exception as error:  # noqa: BLE001 - reported for status, ignored for the rest
            out[name] = error

    calls = {
        "status": ("status", "--porcelain=v2", "-z", "--branch", "--untracked-files=all", "--no-renames"),
        "pushed": ("for-each-ref", "--contains", "HEAD", "--count=1", "--format=%(refname)", "refs/remotes"),
        "diff": _DIFF_ARGS,
        "autocrlf": ("config", "--get", "core.autocrlf"),
    }
    threads = [threading.Thread(target=run, args=(n, a)) for n, a in calls.items()]
    for thread in threads:
        thread.start()
    for thread in threads:
        _join(thread)
    status = out["status"]
    if isinstance(status, Exception):
        raise status
    if status.returncode != 0:  # the same error read_state would give
        message = status.stderr.decode("utf-8", "surrogateescape").strip()
        raise NsError(f"git status failed: {_printable(message)}")
    state = _parse_state(status.stdout.decode("utf-8", "surrogateescape"))
    found = out["pushed"]
    pushed = bool(state.head) and not isinstance(found, Exception) and found.returncode == 0 and bool(found.stdout.strip())
    diff = None
    if pushed and not state.clean and not any(sub.startswith("S") for _, sub, _ in state.changed):
        raw = out["diff"]
        if not isinstance(raw, Exception) and raw.returncode == 0 and len(raw.stdout) <= MAX_PATCH_BYTES:
            diff = raw.stdout
    crlf = out["autocrlf"]
    autocrlf = "" if isinstance(crlf, Exception) or crlf.returncode != 0 else \
        crlf.stdout.decode("utf-8", "surrogateescape").strip().lower()
    return Probe(state, pushed, diff, autocrlf)


def prime_probe(root: Path | str, found: Probe) -> None:
    _PROBE[str(root)] = found


def patch_base(root: Path | str) -> str | None:
    """HEAD's commit id when the primed probe says ns exec can send HEAD plus a patch: the tree is dirty,
    HEAD is on a remote-tracking branch, nothing needs the bundle path (submodule changes)."""
    found = _PROBE.get(str(root))
    if found is None or not found.pushed or found.diff is None or found.state.clean:
        return None
    if any(sub.startswith("S") for _, sub, _ in found.state.changed):
        return None
    return found.state.head


@dataclass
class PatchSnapshot:
    path: Path      # the tar file
    commit: str     # the pushed commit the patch applies to
    size: int
    skipped: list[str] = field(default_factory=list)


def _needs_git_add(root: Path, wanted: list[tuple[str, str, bytes]]) -> bool:
    """True when `git add` could change an untracked file's bytes, so only the bundle path ships what git would
    commit. Only a text file holding a carriage return can change (CRLF to LF on add; a file with a NUL byte is
    binary and left alone). core.autocrlf true or input is handled by the caller; otherwise .gitattributes decides,
    so ask `git check-attr` (one process, only when such a file exists)."""
    crlf_files = [rel for rel, mode, data in wanted if mode != "120000" and b"\r" in data and b"\0" not in data]
    if not crlf_files:
        return False
    out = _git("check-attr", "-z", "text", "eol", "--", *crlf_files, cwd=root, check=False, strip=False)
    fields = out.split("\0")
    values = [fields[i + 2] for i in range(0, len(fields) - 2, 3)]
    return len(values) < 2 * len(crlf_files) or any(value != "unspecified" for value in values)


def _join(thread: threading.Thread) -> None:
    """Join in short slices: an untimed join blocks Ctrl+C on Windows until the thread ends."""
    while thread.is_alive():
        thread.join(0.2)


def _link_target(full: Path) -> str | None:
    """A symlink's target as git stores it: Windows paths use `\\`, POSIX names may contain it.
    None on Windows for an absolute target (`\\?\\C:\\...`, a drive or a UNC path): it names a path on this
    machine only and would be a dangling link on the VM, so the caller skips the link."""
    target = os.readlink(full)
    if os.name != "nt":
        return target
    for prefix in ("\\\\?\\", "\\??\\", "//?/"):
        if target.startswith(prefix):
            target = target[len(prefix):]
            if target.upper().startswith("UNC\\"):
                return None
            break
    target = target.replace("\\", "/")
    if target.startswith("/") or re.match(r"[A-Za-z]:", target):
        return None
    return target


def snapshot_patch(root: Path, max_untracked_bytes: int = MAX_UNTRACKED_BYTES,
                   max_untracked_total: int = MAX_UNTRACKED_TOTAL_BYTES) -> PatchSnapshot | None:
    """The uncommitted changes as a tar: patch.diff (`git diff --binary HEAD`), manifest.json and files/<n> for
    the untracked files that pass the same filters as snapshot_bundle. No git process: the probe made the diff.

    None when the tree needs the bundle path: no primed probe, a staged secret (needs `git rm --cached` on a
    temporary index), or untracked files with core.autocrlf (git add would rewrite their line endings)."""
    base = patch_base(root)
    found = _PROBE.get(str(root))
    if base is None or found is None or found.diff is None:
        return None
    state = found.state
    _, added, modified, _ = _classify(state)
    if any(_should_skip(root, rel, max_untracked_bytes) for rel in added):
        return None
    skipped: list[str] = []
    wanted: list[tuple[str, str, bytes]] = []  # (path, mode, content)
    total = 0
    for rel in state.untracked:
        if rel.endswith("/"):  # a nested repository: git would record only a bare gitlink
            skipped.append(rel)
            continue
        size = _file_size(root, rel)
        if _should_skip(root, rel, max_untracked_bytes) or total + size > max_untracked_total:
            skipped.append(rel)
            continue
        full = root / rel
        try:
            rel.encode("utf-8")  # a name that is not UTF-8 cannot go through the JSON manifest
            info = full.lstat()
            if stat.S_ISLNK(info.st_mode):
                target = _link_target(full)
                if target is None:
                    skipped.append(rel)
                    continue
                mode, data = "120000", os.fsencode(target)
            elif stat.S_ISREG(info.st_mode):
                mode = "100755" if os.name != "nt" and info.st_mode & 0o111 else "100644"
                data = full.read_bytes()
            else:
                skipped.append(rel)
                continue
        except (OSError, UnicodeEncodeError):
            skipped.append(rel)
            continue
        wanted.append((rel, mode, data))
        total += size
    crlf = found.autocrlf if found.autocrlf is not None else _git("config", "--get", "core.autocrlf", cwd=root,
                                                                    check=False).lower()
    if wanted and crlf in ("true", "input"):
        return None  # git add would rewrite their line endings; the bundle path does that
    if _needs_git_add(root, wanted):
        return None
    _warn_secret_paths(root, modified)
    bundle_dir = Path(tempfile.mkdtemp(prefix="ns-bundle-"))  # private (0700), like the bundle's
    atexit.register(shutil.rmtree, bundle_dir, True)
    path = bundle_dir / f"ns-{uuid.uuid4().hex[:12]}.tar"

    def add(archive: tarfile.TarFile, name: str, data: bytes) -> None:
        member = tarfile.TarInfo(name)
        member.size = len(data)
        member.mode = 0o600
        archive.addfile(member, io.BytesIO(data))

    try:
        with tarfile.open(str(path), "w") as archive:
            add(archive, "patch.diff", found.diff)
            manifest = [{"path": rel, "mode": mode} for rel, mode, _ in wanted]
            add(archive, "manifest.json", json.dumps(manifest).encode("utf-8", "surrogateescape"))
            for i, (_, _, data) in enumerate(wanted):
                add(archive, f"files/{i}", data)
    except BaseException:
        shutil.rmtree(bundle_dir, ignore_errors=True)
        raise
    if skipped:
        shown = _printable(", ".join(skipped[:5])) + (f" and {len(skipped) - 5} more" if len(skipped) > 5 else "")
        say(f"ns: not sending {len(skipped)} untracked file(s) (secret names, nested repositories, files over "
            f"{max_untracked_bytes // 1024 // 1024} MB or over {max_untracked_total // 1024 // 1024} MB in total): {shown}")
    return PatchSnapshot(path=path, commit=base, size=path.stat().st_size, skipped=skipped)


# ------------------------------------------------------------------ snapshot cleanup


_DEFER_CLEANUP: contextvars.ContextVar[list | None] = contextvars.ContextVar("ns_defer_cleanup", default=None)


@contextlib.contextmanager
def deferred_cleanup():
    """Inside this block snapshot_bundle deletes its temporary ref (and stale ones) on a background thread,
    after the bundle exists, instead of before it returns. The thread is joined when the block ends."""
    threads: list[threading.Thread] = []
    token = _DEFER_CLEANUP.set(threads)
    try:
        yield
    finally:
        _DEFER_CLEANUP.reset(token)
        for thread in threads:
            _join(thread)


def _other_snapshot_refs(root: Path, own: str) -> bool | None:
    """True when refs/ns/exec-* refs besides `own` exist, read from the folder (no git process): another ns
    run is going, or a killed one left its ref. None when refs are not plain files (reftable)."""
    gitdir = _gitdir_of(root)
    if gitdir is None:
        return None
    common = _common_dir(gitdir)
    if (common / "reftable").exists():
        return None
    try:
        return any(entry.name.startswith("exec-") and f"refs/ns/{entry.name}" != own
                   for entry in (common / "refs" / "ns").iterdir())
    except OSError:
        return False


def _delete_refs(root: Path, ref: str) -> None:
    """Delete the snapshot ref (one `git update-ref --stdin`), and sweep stale ones of killed runs.

    The sweep needs the commit dates, so it asks git; it only runs when another refs/ns/exec-* ref exists."""
    if _other_snapshot_refs(root, ref) is not False:
        sweep_stale_refs(root)
    # Bytes, not text: on Windows text mode sends "\r\n", git reads the ref name with a "\r" and fails (one more git call).
    result = subprocess.run(["git", "update-ref", "--stdin"], cwd=root, input=f"delete {ref}\n".encode(), capture_output=True,
                            check=False)
    if result.returncode != 0:
        _git("update-ref", "-d", ref, cwd=root, check=False)


def _bundle_has_prerequisites(path: Path) -> bool:
    """True when the bundle builds on commits it does not contain (a line starting with "-" in its header)."""
    try:
        with path.open("rb") as handle:
            for line in handle:
                if line.strip() == b"":
                    return False
                if line.startswith(b"-"):
                    return True
    except OSError:
        pass
    return True


def _classify(state: TreeState) -> tuple[list[str], list[str], list[str], list[str]]:
    """(to_add, added, modified, submodules) from the tracked entries of `git status`."""
    to_add: list[str] = []
    added: list[str] = []      # new since HEAD and staged by you (a staged secret is seen too)
    modified: list[str] = []
    submodules: list[str] = []
    for xy, sub, path in state.changed:
        if xy[1] != ".":
            to_add.append(path)
        if sub.startswith("S"):
            submodules.append(path)
        if "D" in xy and "A" not in xy:
            continue
        if xy[0] == "A" and xy[1] != "D" or xy == ".A":
            added.append(path)
        elif any(c in xy for c in "MTU"):
            modified.append(path)
    return to_add, added, modified, submodules


def _add_paths(root: Path, env: dict, paths: list[str]) -> None:
    """git add the paths in as few commands as the command line allows (Windows: about 32,000 characters)."""
    batch: list[str] = []
    size = 0
    for rel in paths:
        if batch and size + len(rel) + 1 > 16000:
            _git("--literal-pathspecs", "add", "--", *batch, cwd=root, env=env)
            batch, size = [], 0
        batch.append(rel)
        size += len(rel) + 1
    if batch:
        _git("--literal-pathspecs", "add", "--", *batch, cwd=root, env=env)


def snapshot_bundle(root: Path, kind: str = "changes", max_untracked_bytes: int = MAX_UNTRACKED_BYTES,
                    max_untracked_total: int = MAX_UNTRACKED_TOTAL_BYTES) -> Snapshot:
    """Bundle the working tree as it is now: committed work, uncommitted changes and
    untracked files that aren't git-ignored, except likely secrets (.env*, *.pem, *.key, id_*, credentials*,
    .npmrc, .pypirc, .netrc, ...), also when staged, and untracked files over max_untracked_bytes. Your branch, index and files are untouched.

    The snapshot is a commit built with a temporary index. kind decides what else goes in:
      changes  on top of HEAD, leaving out everything reachable from your remote-tracking
               branches (the runtime fetches those from GitHub). Smallest.
      history  on top of HEAD with all of its history. Needs a non-shallow clone.
      files    a single commit with no parents: just the files. Always works.
    Repositories without remote-tracking branches get "history" (or "files" if shallow).

    Git calls: one `git status` (or the one ns exec already made) says what changed, then add, write-tree,
    commit-tree, update-ref and bundle create, and one update-ref --stdin to clean up.
    """
    if kind not in ("changes", "history", "files"):
        raise ValueError(kind)
    env = dict(os.environ, GIT_AUTHOR_NAME="ns", GIT_AUTHOR_EMAIL="ns@localhost",
               GIT_COMMITTER_NAME="ns", GIT_COMMITTER_EMAIL="ns@localhost")
    state = _STATE.pop(str(root), None) or read_state(root)
    gitdir = _gitdir_of(root)
    shallow = (_common_dir(gitdir) / "shallow").exists() if gitdir is not None else is_shallow(root)
    if shallow and kind != "files":  # rare: needs to know whether remote-tracking branches exist
        has_remote_refs = bool(_git("for-each-ref", "--count=1", "refs/remotes", cwd=root, check=False))
        if kind == "changes" and not has_remote_refs:
            kind = "history"
        if kind == "history":
            kind = "files"
    tmpdir = Path(tempfile.mkdtemp(prefix="ns-"))
    try:
        if os.environ.get("GIT_INDEX_FILE"):
            index = Path(os.environ["GIT_INDEX_FILE"])
        elif gitdir is not None:
            index = gitdir / "index"
        else:
            index = Path(_git("rev-parse", "--git-path", "index", cwd=root))
        index = index if index.is_absolute() else root / index
        tmp_index = tmpdir / "index"
        if index.exists():
            shutil.copyfile(index, tmp_index)
            # Keep the index mtime: git treats an entry whose file mtime is not older than the index
            # as racily clean and re-reads it. A fresh mtime on the copy would hide a same-size edit
            # made in the same second as the last index write, and that change would not be sent.
            st = index.stat()
            os.utime(tmp_index, ns=(st.st_atime_ns, st.st_mtime_ns))
        env["GIT_INDEX_FILE"] = str(tmp_index)
        # `git status` already listed what differs from HEAD. Stage the tracked changes, then only the
        # untracked files that pass the filter, so secrets and huge files are never written to the object store.
        to_add, added, modified, submodules = _classify(state)
        _warn_secret_paths(root, modified)
        skipped, wanted, total = [], [], 0
        for rel in state.untracked:
            if rel.endswith("/"):  # a nested repository: git would record only a bare gitlink
                skipped.append(rel)
                continue
            size = _file_size(root, rel)
            if _should_skip(root, rel, max_untracked_bytes) or total + size > max_untracked_total:
                skipped.append(rel)
            else:
                wanted.append(rel)
                total += size
        _add_paths(root, env, to_add + wanted)
        notes = _submodule_notes(root, submodules)
        staged_secrets = [rel for rel in added if _should_skip(root, rel, max_untracked_bytes)]
        skipped += staged_secrets
        for i in range(0, len(staged_secrets), 100):
            _git("--literal-pathspecs", "rm", "--cached", "-q", "--ignore-unmatch", "--", *staged_secrets[i:i + 100],
                 cwd=root, env=env)
        tree = _git("write-tree", cwd=root, env=env)
        parents = ["-p", state.head] if state.head and kind != "files" else []
        commit = _git("commit-tree", "--no-gpg-sign", tree, *parents, "-m", "ns exec snapshot", cwd=root, env=env)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)

    unique = uuid.uuid4().hex[:12]
    ref = f"{SNAPSHOT_REF}-{unique}"
    # A private directory (0700), so the bundle is unreadable by other users also where chmod does nothing
    # (Windows). Callers delete the file; the directory goes with it at exit.
    bundle_dir = Path(tempfile.mkdtemp(prefix="ns-bundle-"))
    atexit.register(shutil.rmtree, bundle_dir, True)
    bundle = bundle_dir / f"ns-{unique}.bundle"
    _git("update-ref", "--no-deref", ref, commit, cwd=root)
    deferred = _DEFER_CLEANUP.get()
    try:
        args = ["bundle", "create", "--quiet", str(bundle), ref]
        if kind == "changes":
            args += ["--not", "--remotes"]
        # It holds your uncommitted code: create it private, not chmod it afterwards (the file would be
        # readable by other users of a shared machine in between).
        old_umask = os.umask(0o077)
        try:
            _git(*args, cwd=root)
        finally:
            os.umask(old_umask)
        bundle.chmod(0o600)
        if kind == "changes" and not _bundle_has_prerequisites(bundle):
            kind = "history"  # no remote-tracking branch shares history with HEAD: it is the full history
    except BaseException:
        shutil.rmtree(bundle_dir, ignore_errors=True)  # don't leave a partial bundle in the temp folder
        deferred = None
        raise
    finally:
        if deferred is None:
            _delete_refs(root, ref)
        else:  # off the critical path: runs while the bundle uploads
            thread = threading.Thread(target=_delete_refs, args=(root, ref))
            thread.start()
            deferred.append(thread)
    for note in notes:
        say(f"ns: {note}")
    if skipped:
        shown = _printable(", ".join(skipped[:5])) + (f" and {len(skipped) - 5} more" if len(skipped) > 5 else "")
        say(f"ns: not sending {len(skipped)} untracked file(s) (secret names, nested repositories, files over "
            f"{max_untracked_bytes // 1024 // 1024} MB or over {max_untracked_total // 1024 // 1024} MB in total): {shown}")
    return Snapshot(path=bundle, ref=ref, commit=commit, kind=kind, size=bundle.stat().st_size, skipped=skipped, notes=notes)
