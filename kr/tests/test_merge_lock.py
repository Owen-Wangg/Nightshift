"""merge_remote: the warm venv lock has a capped wait, and editable installs of deleted worktrees are dropped."""

import json
import os

import pytest

from kiro_remote import merge_remote as mr

posix_only = pytest.mark.skipif(os.name == "nt", reason="the merge job runs on the Linux VM")


class _Git:
    def out(self, *args, **kw):
        return "uv.lock\0"


def _setup(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "uv").write_text("", encoding="utf-8")
    (bin_dir / "uv").chmod(0o755)
    (tmp_path / "uv.lock").write_bytes(b"lock")
    env = {"PATH": str(bin_dir), "KR_TEST_OUT": str(tmp_path / "out.txt")}
    return env, str(tmp_path / "cache")


class _Clock:
    def __init__(self):
        self.now, self.sleeps = 0.0, []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


@posix_only
def test_busy_lock_prints_the_waiting_line_then_falls_back_to_a_fresh_venv(tmp_path, capsys):
    import fcntl

    env, cache = _setup(tmp_path)
    venv = mr.warm_venv_path(str(tmp_path), _Git(), env, cache)
    os.makedirs(cache)
    holder = open(venv + ".lock", "a")  # noqa: SIM115 - held until the end of the test
    fcntl.flock(holder, fcntl.LOCK_EX)
    clock = _Clock()
    try:
        code = mr.run_test_command('printf %s "$UV_PROJECT_ENVIRONMENT" > "$KR_TEST_OUT"; exit 4', str(tmp_path),
                                   _Git(), env, cache, lock_wait=5, clock=clock, sleep=clock.sleep)
    finally:
        holder.close()
    out = capsys.readouterr().out
    assert code == 4
    assert out.count("waiting for another test run (venv lock)") == 1
    assert clock.now == pytest.approx(5)  # capped, no real sleeping
    used = (tmp_path / "out.txt").read_text(encoding="utf-8")
    assert used and used != venv
    assert not os.path.exists(os.path.dirname(used))  # the private venv folder is removed


@posix_only
def test_free_lock_does_not_wait(tmp_path, capsys):
    env, cache = _setup(tmp_path)
    clock = _Clock()
    code = mr.run_test_command('printf %s "$UV_PROJECT_ENVIRONMENT" > "$KR_TEST_OUT"', str(tmp_path), _Git(), env,
                               cache, clock=clock, sleep=clock.sleep)
    assert code == 0
    assert clock.sleeps == [] and "waiting" not in capsys.readouterr().out
    assert (tmp_path / "out.txt").read_text(encoding="utf-8") == mr.warm_venv_path(str(tmp_path), _Git(), env, cache)


def _editable(venv, name, source):
    site = venv / "lib" / "python3.12" / "site-packages"
    dist = site / f"{name}-0.1.dist-info"
    dist.mkdir(parents=True)
    url = source.resolve().as_uri() if source.exists() else "file://" + source.as_posix().replace(" ", "%20")
    (dist / "direct_url.json").write_text(
        json.dumps({"url": url, "dir_info": {"editable": True}}), encoding="utf-8")
    pth = site / f"__editable__.{name}-0.1.pth"
    pth.write_text(str(source), encoding="utf-8")
    return dist, pth


def test_stale_editable_install_is_dropped_but_a_live_one_stays(tmp_path):
    venv = tmp_path / "venv"
    live = tmp_path / "live src"
    live.mkdir()
    gone_dist, gone_pth = _editable(venv, "gone_pkg", tmp_path / "deleted worktree" / "kr")
    live_dist, live_pth = _editable(venv, "live_pkg", live)
    assert mr.drop_stale_editables(str(venv)) == ["gone_pkg"]
    assert not gone_dist.exists() and not gone_pth.exists()
    assert live_dist.exists() and live_pth.exists()


def test_drop_stale_editables_ignores_a_missing_venv(tmp_path):
    assert mr.drop_stale_editables(str(tmp_path / "nothing")) == []
