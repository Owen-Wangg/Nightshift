"""The local git repository: which GitHub repo it is, and packaging local changes for kr exec."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path

from .config import KrError

_GITHUB_URL = re.compile(
    r"^(?:https?://(?:[^@/]+@)?github\.com/|git@github\.com:|ssh://git@github\.com/)"
    r"(?P<owner>[A-Za-z0-9_.-]+)/(?P<name>[A-Za-z0-9_.-]+?)(?:\.git)?/?$"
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
    if not name or set(name) == {"."} or set(owner) == {"."}:
        return None
    return owner, name


def https_url(owner: str, name: str) -> str:
    return f"https://github.com/{owner}/{name}.git"


def repo_spec(owner: str, name: str, github_user: str) -> RepoSpec:
    fork = None if owner.lower() == github_user.lower() else https_url(github_user, name)
    return RepoSpec(slug=f"{owner}/{name}", upstream=https_url(owner, name), fork=fork)


def _git(*args: str, cwd: Path | str | None = None, env: dict | None = None, check: bool = True) -> str:
    if shutil.which("git") is None:
        raise KrError("git isn't installed or isn't on PATH.")
    result = subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, text=True,
                            encoding="utf-8", errors="replace", check=False)
    if check and result.returncode != 0:
        raise KrError(f"git {' '.join(args[:2])} failed: {result.stderr.strip() or result.stdout.strip()}")
    return result.stdout.strip()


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
    out = _git("remote", "-v", cwd=root, check=False)
    found: dict[str, str] = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0] not in found:
            found[parts[0]] = parts[1]
    return found


def detect_repo(github_user: str, cwd: Path | str | None = None) -> RepoSpec:
    """The GitHub repository the current directory belongs to.

    Uses the `upstream` remote if there is one (the original repo of a fork checkout),
    otherwise `origin`.
    """
    root = repo_root(cwd, hint=" For `kr run` you can also pass --repo owner/name.")
    found = remotes(root)
    for name in ("upstream", "origin"):
        if name in found and (parsed := parse_github(found[name])):
            return repo_spec(*parsed, github_user)
    raise KrError("Couldn't find a GitHub remote (origin or upstream) in this repository. "
                  "Pass --repo owner/name.")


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

    @property
    def self_contained(self) -> bool:
        return self.kind != "changes"


def is_shallow(root: Path) -> bool:
    return _git("rev-parse", "--is-shallow-repository", cwd=root, check=False) == "true"


def snapshot_bundle(root: Path, kind: str = "changes") -> Snapshot:
    """Bundle the working tree as it is now: committed work, uncommitted changes and
    untracked files that aren't git-ignored. Your branch, index and files are untouched.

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
        env["GIT_INDEX_FILE"] = str(tmp_index)
        _git("add", "--all", cwd=root, env=env)
        tree = _git("write-tree", cwd=root, env=env)
        head = _git("rev-parse", "--verify", "--quiet", "HEAD", cwd=root, check=False)
        parents = ["-p", head] if head and kind != "files" else []
        commit = _git("commit-tree", tree, *parents, "-m", "kr exec snapshot", cwd=root, env=env)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)

    unique = uuid.uuid4().hex[:12]
    ref = f"{SNAPSHOT_REF}-{unique}"
    bundle = Path(tempfile.gettempdir()) / f"kr-{unique}.bundle"
    _git("update-ref", "--no-deref", ref, commit, cwd=root)
    try:
        args = ["bundle", "create", "--quiet", str(bundle), ref]
        if kind == "changes":
            args += ["--not", "--remotes"]
        _git(*args, cwd=root)
    except BaseException:
        bundle.unlink(missing_ok=True)  # don't leave a partial bundle in the temp folder
        raise
    finally:
        _git("update-ref", "-d", ref, cwd=root, check=False)
    return Snapshot(path=bundle, ref=ref, commit=commit, kind=kind, size=bundle.stat().st_size)
