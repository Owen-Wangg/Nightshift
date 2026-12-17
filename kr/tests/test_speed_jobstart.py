"""kr-remote job start: fetch retries, one fetch for the fork check, import-bundle fetches only when needed."""

from __future__ import annotations

import io
import json
import subprocess
import sys

import pytest
import test_runtime

kr_remote = test_runtime.kr_remote  # the fixture that loads the script
pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="kr-remote runs only on the Linux microVM (fcntl)")


def _cp(args, code=0, out="", err=""):
    return subprocess.CompletedProcess(args, code, out, err)


@pytest.fixture
def fetcher(kr_remote, tmp_path, monkeypatch):
    """kr_remote.fetch with a fake git that answers each fetch with the next stderr in `errors` (then success)."""
    sleeps, calls, errors = [], [], []
    monkeypatch.setattr(kr_remote.time, "sleep", sleeps.append)

    def git(*args, **kwargs):
        calls.append(args)
        err = errors.pop(0) if errors else ""
        return _cp(args, 128 if err else 0, "", err)

    monkeypatch.setattr(kr_remote, "git", git)
    return kr_remote, calls, errors, sleeps


def test_a_403_write_access_not_granted_fetch_is_not_retried(fetcher, tmp_path):
    rem, calls, errors, sleeps = fetcher
    errors.extend(["remote: Write access to repository not granted.\nfatal: ... returned error: 403"] * 4)
    with pytest.raises(rem.JobError, match="could not fetch") as raised:
        rem.fetch(tmp_path, "origin", lambda m: None)
    assert raised.value.reason == "fetch-failed"
    assert len(calls) == 1 and sleeps == []


@pytest.mark.parametrize("err", ["fatal: repository not found", "fatal: Authentication failed for x",
                                 "The requested URL returned error: 404", "The requested URL returned error: 401"])
def test_other_permanent_failures_are_not_retried(fetcher, tmp_path, err):
    rem, calls, errors, _ = fetcher
    errors.extend([err] * 4)
    with pytest.raises(rem.JobError):
        rem.fetch(tmp_path, "origin", lambda m: None)
    assert len(calls) == 1


def test_a_network_error_is_retried_three_times(fetcher, tmp_path):
    rem, calls, errors, sleeps = fetcher
    errors.extend(["fatal: unable to access: Connection timed out"] * 4)
    with pytest.raises(rem.JobError):
        rem.fetch(tmp_path, "origin", lambda m: None)
    assert len(calls) == 4 and sleeps == [1, 3, 9]


def test_a_rate_limit_403_is_retried(fetcher, tmp_path):
    rem, calls, errors, sleeps = fetcher
    errors.extend(["remote: API rate limit exceeded. returned error: 403"])
    assert rem.fetch(tmp_path, "origin", lambda m: None) is True
    assert len(calls) == 2 and sleeps == [1]


def test_a_403_on_the_upstream_hints_at_the_fork(fetcher, tmp_path):
    rem, _, errors, _ = fetcher
    errors.append("fatal: The requested URL returned error: 404")
    with pytest.raises(rem.JobError, match=r"ns run --repo OWNER/NAME"):
        rem.fetch(tmp_path, "upstream", lambda m: None, fork="me/repo")


def test_a_warm_run_prepare_uses_fewer_network_commands(kr_remote, tmp_path, monkeypatch):
    calls = []

    def git(*args, **kwargs):
        calls.append(args)
        if args[:2] == ("symbolic-ref", "--quiet"):
            return _cp(args, 0, "refs/remotes/upstream/trunk\n")
        if args[0] == "rev-parse":
            return _cp(args, 0, "c" * 40 + "\n")
        return _cp(args)

    monkeypatch.setattr(kr_remote, "git", git)
    monkeypatch.setattr(kr_remote, "ensure_cache", lambda *a: tmp_path)
    monkeypatch.setattr(kr_remote, "drop_stale_branches", lambda *a: None)
    monkeypatch.setattr(kr_remote, "add_worktree", lambda *a: None)
    monkeypatch.setattr(kr_remote, "WORK_ROOT", tmp_path / "work")
    spec = {"mode": "run", "prompt": "p", "repo": {"slug": "a/b", "upstream": "https://github.com/a/b", "fork": "https://github.com/me/b"}}
    kr_remote.prepare("job-w", spec, lambda m: None)
    network = [c for c in calls if c[0] in ("fetch", "ls-remote")]
    assert [c[0] for c in network] == ["fetch", "fetch"]  # was fetch, ls-remote, fetch, ls-remote
    assert "upstream/trunk" in spec["_context"]


def test_default_branch_falls_back_to_ls_remote(kr_remote, tmp_path, monkeypatch):
    calls = []

    def git(*args, **kwargs):
        calls.append(args[0])
        if args[0] == "symbolic-ref":
            return _cp(args, 1)
        return _cp(args, 0, "ref: refs/heads/dev\tHEAD\nabc\tHEAD\n")

    monkeypatch.setattr(kr_remote, "git", git)
    assert kr_remote.default_branch(tmp_path, "upstream") == "dev"
    assert calls == ["symbolic-ref", "ls-remote"]


def test_stale_branch_cleanup_reads_job_results_only_when_needed(kr_remote, tmp_path, monkeypatch):
    reads = []
    monkeypatch.setattr(kr_remote, "_recent_job_results", lambda: reads.append(1) or "")

    def git(*args, **kwargs):
        if args[0] == "for-each-ref":
            return _cp(args, 0, "keep " + "a" * 40 + "\n")
        return _cp(args, 0, "")  # rev-parse succeeds: the branch is still on origin

    monkeypatch.setattr(kr_remote, "git", git)
    kr_remote._drop_stale_branches_locked(tmp_path, lambda m: None)
    assert reads == []


def _bundle_setup(kr_remote, tmp_path, monkeypatch, verify_results):
    monkeypatch.setattr(kr_remote, "ensure_cache", lambda *a, **k: tmp_path)
    monkeypatch.setattr(kr_remote, "exchange_prefix", lambda: "p/")
    monkeypatch.setattr(kr_remote, "allow_job_repos", lambda *a: True)
    monkeypatch.setenv("KR_BUCKET", "b")
    calls = []

    class S3:
        def download_file(self, bucket, key, dest):
            open(dest, "w").close()

    def git(*args, **kwargs):
        calls.append(args)
        if args[:2] == ("bundle", "verify"):
            return verify_results.pop(0)
        if args[0] == "rev-parse":
            return _cp(args, 0, "d" * 40 + "\n")
        return _cp(args)

    monkeypatch.setattr(kr_remote, "git", git)
    monkeypatch.setattr(kr_remote, "s3_client", lambda: S3())
    spec = {"bundle": {"key": "p/k", "ref": "refs/kr/exec"},
            "repo": {"slug": "a/b", "remotes": ["https://github.com/a/b"]}}
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(spec)))
    return calls


def test_import_bundle_with_prerequisites_present_runs_no_fetch_from_github(kr_remote, tmp_path, monkeypatch, capsys):
    calls = _bundle_setup(kr_remote, tmp_path, monkeypatch, [_cp(("v",))])
    kr_remote.cmd_import_bundle("j20260101-000000-abcdef")
    assert json.loads(capsys.readouterr().out)["ok"] is True
    fetches = [c for c in calls if c[0] == "fetch"]
    assert len(fetches) == 1 and "github.com" not in " ".join(fetches[0])  # only the import from the bundle file


def test_import_bundle_missing_prerequisites_fetches_once_then_succeeds(kr_remote, tmp_path, monkeypatch, capsys):
    calls = _bundle_setup(kr_remote, tmp_path, monkeypatch,
                          [_cp(("v",), 1, "", "error: Repository lacks these prerequisite commits"), _cp(("v",))])
    kr_remote.cmd_import_bundle("j20260101-000000-abcdef")
    assert json.loads(capsys.readouterr().out)["ok"] is True
    github = [c for c in calls if c[0] == "fetch" and "https://github.com/a/b" in c]
    assert len(github) == 1
    assert [c[:2] for c in calls].count(("bundle", "verify")) == 2
