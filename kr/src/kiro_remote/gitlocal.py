"""The local git repository: which GitHub repo it is, and packaging local changes for kr exec."""

from __future__ import annotations

import atexit
import os
import re
import shutil
import subprocess
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from .config import KrError
from .output import say

_GITHUB_URL = re.compile(
    r"^(?:https?://(?:[^@/\s]+@)?(?:www\.)?github\.com(?::\d+)?/|git@github\.com:"
    r"|ssh://git@github\.com(?::\d+)?/)"
    r"(?P<owner>[A-Za-z0-9_.-]+)/(?P<name>[A-Za-z0-9_.-]+?)(?:\.git)?/*$", re.IGNORECASE
)
_SLUG = re.compile(r"^(?P<owner>[A-Za-z0-9_.-]+)/(?P<name>[A-Za-z0-9_.-]+)$")
# Each snapshot gets its own ref and bundle name, so parallel kr runs in one repo don't collide.
SNAPSHOT_REF = "refs/kr/exec"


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
         strip: bool = True) -> str:
    if shutil.which("git") is None:
        raise KrError("git isn't installed or isn't on PATH.")
    result = subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, text=True,
                            encoding="utf-8", errors="surrogateescape", check=False)
    if check and result.returncode != 0:
        message = result.stderr.strip() or result.stdout.strip()
        raise KrError(f"git {' '.join(args[:2])} failed: {_printable(message)}")
    return result.stdout.strip() if strip else result.stdout


def repo_root(cwd: Path | str | None = None, hint: str = "") -> Path:
    if shutil.which("git") is None:
        raise KrError("git isn't installed or isn't on PATH.")
    if cwd is not None and not Path(cwd).is_dir():
        raise KrError(f"{cwd} isn't a directory.")
    try:
        return Path(_git("rev-parse", "--show-toplevel", cwd=cwd))
    except KrError:
        raise KrError("This isn't a git repository. Run kr from inside one." + hint) from None


def remotes(root: Path) -> dict[str, str]:
    # Not `git remote -v`: splitting it on whitespace breaks on URLs and names containing spaces.
    # -z separates entries with NUL and key from value with a newline, so a name with spaces survives.
    out = _git("config", "-z", "--get-regexp", r"^remote\..*\.url$", cwd=root, check=False, strip=False)
    found: dict[str, str] = {}
    for entry in out.split("\0"):
        key, _, url = entry.partition("\n")
        name = key[len("remote."):-len(".url")]
        if name and url.strip() and name not in found:
            found[name] = url.strip()
    return dict(sorted(found.items()))  # the order `git remote -v` used


def detect_repo(github_user: str, cwd: Path | str | None = None) -> RepoSpec:
    """The GitHub repository the current directory belongs to.

    Uses the `upstream` remote if there is one (the original repo of a fork checkout),
    otherwise `origin`.
    """
    root = repo_root(cwd, hint=" For `kr run` you can also pass --repo owner/name.")
    found = remotes(root)
    for name in ("upstream", "origin"):
        if name in found and (parsed := parse_github(found[name])):
            owner, repo = parsed
            fork_name = None
            if owner.lower() != github_user.lower():
                fork_name = _fork_name(found, github_user)
                if fork_name is None:
                    say(f"kr: no 'fork' or 'origin' remote points to {github_user}; assuming your fork is "
                    f"{github_user}/{repo}.")
            return repo_spec(owner, repo, github_user, fork_name)
    raise KrError("Couldn't find a GitHub remote (origin or upstream) in this repository. "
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
# Token patterns and their literals. kiro/kr-remote (safety branch filter) keeps the same tuples;
# kr/tests/test_secret_filter_drift.py fails when the two differ.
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
    """Files new since HEAD (untracked, or staged with git add) that kr exec should not bundle.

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
    for rel in filter(None, out.split("\0")):
        parts = rel.split("/")
        name = parts[-1]
        named = _SECRET_NAME.match(name) and not _SECRET_OK.match(name)
        if named or _SECRET_DIRS.intersection(p.lower() for p in parts[:-1]):
            say(f"kr: warning: tracked file {rel} looks like a secret and its changes are being sent")
        elif _has_secret_content(root / rel):
            say(f"kr: warning: tracked file {rel} contains what looks like a key or token and its changes are being sent")


def _file_size(root: Path, rel: str) -> int:
    try:
        return (root / rel).lstat().st_size
    except OSError:
        return 0


def _gitlinks(root: Path) -> list[str]:
    """Paths of registered submodules (gitlinks in the index)."""
    out = _git("ls-files", "--stage", "-z", cwd=root, check=False, strip=False)
    return [entry.split("\t", 1)[1] for entry in out.split("\0") if entry.startswith("160000 ") and "\t" in entry]


def _submodule_notes(root: Path) -> list[str]:
    """Submodules whose local state a bundle cannot carry: only the commit they point to is recorded."""
    notes = []
    for path in _gitlinks(root):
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
    """Delete refs/kr/exec-* left by a killed run: they would keep a snapshot's objects alive."""
    out = _git("for-each-ref", "--format=%(refname) %(committerdate:unix)", f"{SNAPSHOT_REF}-*", cwd=root, check=False)
    cutoff = (time.time() if now is None else now) - STALE_REF_SECONDS
    for line in out.splitlines():
        ref, _, stamp = line.rpartition(" ")
        if ref and stamp.isdigit() and int(stamp) < cutoff:
            _git("update-ref", "-d", ref, cwd=root, check=False)


def is_shallow(root: Path) -> bool:
    return _git("rev-parse", "--is-shallow-repository", cwd=root, check=False) == "true"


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
    """
    if kind not in ("changes", "history", "files"):
        raise ValueError(kind)
    env = dict(os.environ, GIT_AUTHOR_NAME="kr", GIT_AUTHOR_EMAIL="kr@localhost",
               GIT_COMMITTER_NAME="kr", GIT_COMMITTER_EMAIL="kr@localhost")
    sweep_stale_refs(root)
    has_remote_refs = bool(_git("for-each-ref", "--count=1", "refs/remotes", cwd=root, check=False))
    if kind == "changes" and not has_remote_refs:
        kind = "history"
    if kind == "history" and is_shallow(root):
        kind = "files"
    tmpdir = Path(tempfile.mkdtemp(prefix="kr-"))
    try:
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
        # Stage tracked changes, then only the untracked files that pass the filter, so secrets
        # and huge files are never written to the object store.
        _git("add", "--update", cwd=root, env=env)
        _warn_modified_secrets(root, env)
        untracked = _git("ls-files", "--others", "--exclude-standard", "-z", cwd=root, strip=False)
        skipped, wanted, total = [], [], 0
        for rel in filter(None, untracked.split("\0")):
            if rel.endswith("/"):  # a nested repository: git would record only a bare gitlink
                skipped.append(rel)
                continue
            size = _file_size(root, rel)
            if _should_skip(root, rel, max_untracked_bytes) or total + size > max_untracked_total:
                skipped.append(rel)
            else:
                wanted.append(rel)
                total += size
        for i in range(0, len(wanted), 100):
            _git("--literal-pathspecs", "add", "--", *wanted[i:i + 100], cwd=root, env=env)
        notes = _submodule_notes(root)
        skipped += _skip_untracked(root, max_untracked_bytes, env)  # staged secrets
        for i in range(0, len(skipped), 100):
            _git("--literal-pathspecs", "rm", "--cached", "-q", "--ignore-unmatch", "--", *skipped[i:i + 100], cwd=root, env=env)
        tree = _git("write-tree", cwd=root, env=env)
        head = _git("rev-parse", "--verify", "--quiet", "HEAD", cwd=root, check=False)
        parents = ["-p", head] if head and kind != "files" else []
        commit = _git("commit-tree", "--no-gpg-sign", tree, *parents, "-m", "kr exec snapshot", cwd=root, env=env)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)

    unique = uuid.uuid4().hex[:12]
    ref = f"{SNAPSHOT_REF}-{unique}"
    # A private directory (0700), so the bundle is unreadable by other users also where chmod does nothing
    # (Windows). Callers delete the file; the directory goes with it at exit.
    bundle_dir = Path(tempfile.mkdtemp(prefix="kr-bundle-"))
    atexit.register(shutil.rmtree, bundle_dir, True)
    bundle = bundle_dir / f"kr-{unique}.bundle"
    _git("update-ref", "--no-deref", ref, commit, cwd=root)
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
    except BaseException:
        shutil.rmtree(bundle_dir, ignore_errors=True)  # don't leave a partial bundle in the temp folder
        raise
    finally:
        _git("update-ref", "-d", ref, cwd=root, check=False)
    for note in notes:
        say(f"kr: {note}")
    if skipped:
        shown = _printable(", ".join(skipped[:5])) + (f" and {len(skipped) - 5} more" if len(skipped) > 5 else "")
        say(f"kr: not sending {len(skipped)} untracked file(s) (secret names, nested repositories, files over "
            f"{max_untracked_bytes // 1024 // 1024} MB or over {max_untracked_total // 1024 // 1024} MB in total): {shown}")
    return Snapshot(path=bundle, ref=ref, commit=commit, kind=kind, size=bundle.stat().st_size, skipped=skipped, notes=notes)
