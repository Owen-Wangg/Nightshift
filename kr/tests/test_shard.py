"""kr shard: the split, the command rewrite, result parsing, and the command with mocked job starts."""

from __future__ import annotations

import json
import threading

import pytest

from kiro_remote import cli, shard
from kiro_remote import commands as c
from kiro_remote.config import KrError
from kiro_remote.shard import ShardResult


def make_tests(base, names):
    for name in names:
        path = base / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("def test_x():\n    pass\n" * (1 + len(name)), encoding="utf-8")


# ------------------------------------------------------------------ split


def test_split_is_balanced_and_deterministic():
    weights = {"a.py": 10, "b.py": 9, "c.py": 3, "d.py": 2, "e.py": 2, "f.py": 1}
    first = shard.split_files(list(weights), weights, 2)
    again = shard.split_files(list(reversed(list(weights))), weights, 2)
    assert first == again
    assert sorted(f for group in first for f in group) == sorted(weights)
    loads = [sum(weights[f] for f in group) for group in first]
    assert max(loads) - min(loads) <= 1


def test_split_never_makes_empty_shards():
    assert shard.split_files(["a.py", "b.py"], {}, 5) == [["a.py"], ["b.py"]]
    assert shard.split_files(["a.py"], {}, 1) == [["a.py"]]
    with pytest.raises(ValueError):
        shard.split_files(["a.py"], {}, 0)


def test_unknown_files_use_size_scaled_by_known_files():
    weights = shard.estimate_weights(["a.py", "b.py", "c.py"], {"a.py": 10.0}, {"a.py": 100, "b.py": 50, "c.py": 200})
    assert weights == {"a.py": 10.0, "b.py": 5.0, "c.py": 20.0}


def test_without_any_known_time_size_is_the_weight():
    weights = shard.estimate_weights(["a.py", "b.py"], {}, {"a.py": 7, "b.py": 0})
    assert weights == {"a.py": 7, "b.py": 1}


def test_load_weights_sums_test_ids_per_file(tmp_path):
    path = tmp_path / ".test_durations"
    path.write_text(json.dumps({"tests/a.py::t1": 1.5, "tests/a.py::t2": 0.5, "./b.py": 2, "bad.py": "x", "neg.py": -1}))
    assert shard.load_weights([tmp_path / "missing.json", path]) == {"tests/a.py": 2.0, "b.py": 2.0}


def test_load_weights_explicit_file_must_be_valid(tmp_path):
    (tmp_path / "w.json").write_text("[1]")
    with pytest.raises(KrError, match="weights file"):
        shard.load_weights([tmp_path / "w.json"], explicit=True)
    assert shard.load_weights([tmp_path / "w.json"]) == {}


def test_merge_weights_keeps_unmeasured_files():
    assert shard.merge_weights({"a.py": 1, "b.py": 2}, {"b.py": 3.14159, "c.py": 1}) == {"a.py": 1, "b.py": 3.14, "c.py": 1}


# ------------------------------------------------------------------ command


def test_locate_pytest_plain_and_module_and_chain():
    plain = shard.locate_pytest("pytest -q tests")
    assert (plain.before, plain.args, plain.after, plain.workdir) == (["pytest"], ["-q", "tests"], [], ".")
    module = shard.locate_pytest("uv run python -m pytest -x tests/a.py")
    assert module.before[-2:] == ["-m", "pytest"] and module.args == ["-x", "tests/a.py"]
    chain = shard.locate_pytest("cd kr && uv run pytest -q && echo done")
    assert chain.workdir == "kr" and chain.args == ["-q"] and chain.after == ["&&", "echo", "done"]


def test_locate_pytest_refuses_other_commands():
    with pytest.raises(KrError, match="pytest command"):
        shard.locate_pytest("npm test")
    with pytest.raises(KrError, match="read the command"):
        shard.locate_pytest("pytest 'unclosed")


def test_split_paths_skips_option_values_and_refuses_test_ids(tmp_path):
    make_tests(tmp_path, ["tests/test_a.py"])
    (tmp_path / "auto").mkdir()
    rest, paths = shard.split_paths(["-n", "auto", "-k", "tests", "tests", "--maxfail=2"], tmp_path)
    assert paths == ["tests"] and rest == ["-n", "auto", "-k", "tests", "--maxfail=2"]
    with pytest.raises(KrError, match="test id"):
        shard.split_paths(["tests/test_a.py::test_x"], tmp_path)


def test_find_test_files_skips_hidden_and_vendor_dirs(tmp_path):
    make_tests(tmp_path, ["tests/test_a.py", "tests/b_test.py", "tests/helper.py", ".venv/test_z.py",
                          "tests/node_modules/test_y.py", "tests/sub/test_c.py"])
    assert shard.find_test_files(tmp_path, ["tests"]) == ["tests/b_test.py", "tests/sub/test_c.py", "tests/test_a.py"]
    assert shard.find_test_files(tmp_path, ["./tests/helper.py"]) == ["tests/helper.py"]


def test_default_paths_reads_testpaths(tmp_path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "pyproject.toml").write_text('[tool.pytest.ini_options]\ntestpaths = ["tests", "gone"]\n')
    assert shard.default_paths(tmp_path) == ["tests"]
    assert shard.default_paths(tmp_path / "nowhere") == ["."]


def test_shard_command_replaces_paths_and_quotes():
    located = shard.locate_pytest("cd kr && uv run pytest -n auto -k 'a or b' tests && echo ok")
    command = shard.shard_command(located, ["-n", "auto", "-k", "a or b"], ["tests/test_a.py", "t x/test_b.py"], True)
    assert command == ("cd kr && uv run pytest -n auto -k 'a or b' -rfE --durations=0 --durations-min=0 "
                       "tests/test_a.py 't x/test_b.py' && echo ok")


# ------------------------------------------------------------------ results


LOG = """\
....F
=========================== short test summary info ============================
FAILED tests/test_a.py::test_one - assert 1 == 2
FAILED tests/test_a.py::test_one - assert 1 == 2
ERROR tests/test_b.py::test_two
ERROR tests/test_c.py
====== 1 failed, 4 passed, 1 warning in 12.50s ======
"""


def test_parse_summary_and_failed_ids():
    assert shard.parse_summary(LOG) == "1 failed, 4 passed, 1 warning in 12.50s"
    assert shard.parse_summary("12 passed in 0.5s (0:00:00)\n") == "12 passed in 0.5s"
    assert shard.parse_summary("nothing here") == ""
    assert shard.parse_failed_ids(LOG) == ["tests/test_a.py::test_one", "tests/test_b.py::test_two", "tests/test_c.py"]


def test_parse_durations_adds_phases_per_file():
    log = "1.50s call     tests/a.py::t1\n0.25s setup    tests/a.py::t1\n2.00s call     tests/b.py::t\nnoise\n"
    assert shard.parse_durations(log) == {"tests/a.py": 1.75, "tests/b.py": 2.0}


def test_combine_exit_is_zero_only_when_every_shard_passed():
    ok = ShardResult(0, ["a.py"], "passed", 0)
    assert shard.combine_exit([ok, ShardResult(1, ["b.py"], "passed", 0)]) == 0
    assert shard.combine_exit([ok, ShardResult(1, ["b.py"], "failed", 1)]) == 1
    assert shard.combine_exit([ok, ShardResult(1, ["b.py"], "not started")]) == 1
    assert shard.combine_exit([ok, ShardResult(1, ["b.py"], "timeout")]) == 1
    assert shard.combine_exit([]) == 1
    assert shard.combine_exit([ok], interrupted=True) == 130


def test_a_shard_with_no_tests_fails_only_when_no_shard_ran_tests():
    empty = ShardResult(1, ["tests/test_fixtures_only.py"], "no tests", shard.NO_TESTS)
    assert shard.combine_exit([ShardResult(0, ["a.py"], "passed", 0), empty]) == 0
    assert shard.combine_exit([empty]) == 1
    assert shard.combine_exit([ShardResult(0, ["a.py"], "failed", shard.NO_TESTS)]) == 1


def test_report_has_table_failed_ids_and_unfinished_shards():
    results = [ShardResult(0, ["a.py"], "failed", 1, seconds=12.4, summary="1 failed in 1s", failed_ids=["a.py::t"]),
               ShardResult(1, ["b.py", "c.py"], "not started", error="boom")]
    text = shard.format_report(results)
    assert "SHARD" in text and "failed (exit 1)" in text and "  a.py::t" in text
    assert "shard 2: not started: boom" in text and text.endswith("FAILED (exit 1)")


# ------------------------------------------------------------------ cmd_shard with mocked starts


class FakeRemote:
    def __init__(self, ctx, session):
        self.ctx, self.session = ctx, session

    def stop(self):
        self.ctx.stopped.append(self.session)
        return True

    def run(self, command, **kwargs):
        self.ctx.ran.append((self.session, command))
        if command.startswith("tail -c"):
            return 1, ""  # these tests read the log from S3 (the session copy is covered in test_r4_flow_shard.py)
        return 0, "KR_CANCELLED"


class FakeState:
    def __init__(self):
        self.tracked, self.forgotten = [], []

    def track_session(self, session, mode="run", now=None):
        self.tracked.append(session)

    def forget_session(self, session):
        self.forgotten.append(session)

    def save(self):
        pass


class FakeCtx:
    def __init__(self):
        self.cfg = type("Cfg", (), {"developer": "dev", "bucket": "b"})()
        self.state = FakeState()
        self.stopped, self.ran = [], []

    def remote(self, session):
        return FakeRemote(self, session)

    def s3(self):
        return object()


@pytest.fixture
def world(tmp_path, monkeypatch):
    make_tests(tmp_path, ["tests/test_a.py", "tests/test_b.py", "tests/test_c.py"])
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("kiro_remote.gitlocal.repo_root", lambda: tmp_path)
    monkeypatch.setattr(shard, "POLL_SECONDS", 0.0)
    w = type("World", (), {})()
    w.ctx, w.started, w.fail_starts, w.logs, w.codes = FakeCtx(), [], [], {}, {}
    w.fail_for = {}  # test file -> starts of its shard that still fail (independent of thread order)
    w.tmp = tmp_path
    lock = threading.Lock()

    def start(ctx, remote, job_id, mode, slug, summary, spec):
        with lock:
            w.started.append((remote.session, job_id, spec["command"]))
            if w.fail_starts and w.fail_starts.pop():
                raise KrError("start failed")
            failing = next((f for f, n in w.fail_for.items() if n and f in spec["command"]), None)
            if failing:
                w.fail_for[failing] -= 1
                raise KrError("start failed")

    monkeypatch.setattr(c, "_import_changes", lambda *a, **k: None)
    monkeypatch.setattr(c, "_start_recorded", start)
    monkeypatch.setattr(c, "_exec_repo", lambda ctx, root: {"slug": "local/x", "upstream": None, "remotes": []})
    monkeypatch.setattr(c, "_subdir", lambda root: None)
    monkeypatch.setattr(c, "looks_dead", lambda *a: False)

    def exit_code(ctx, job_id):
        command = next(cmd for _, jid, cmd in w.started if jid == job_id)
        return w.codes.get(next(f for f in ("test_a", "test_b", "test_c") if f in command), "0")

    monkeypatch.setattr(c, "_exit_code", exit_code)
    monkeypatch.setattr(c, "_s3_text", lambda s3, bucket, key: w.logs.get(key.split("/")[-2], "3 passed in 1.0s\n"))
    monkeypatch.setattr(c, "job_prefix", lambda dev, job_id: f"{dev}/{job_id}/")
    return w


def sessions_started(w):
    return {session for session, _, _ in w.started}


def test_all_shards_pass_and_every_session_is_stopped(world, capsys):
    code = shard.cmd_shard(world.ctx, 2, "pytest -q tests")
    out = capsys.readouterr().out
    assert code == 0 and "PASSED (exit 0)" in out
    assert len(world.started) == 2
    assert sorted(world.ctx.stopped) == sorted(sessions_started(world)) and len(world.ctx.stopped) == 2
    files = [f for _, _, cmd in world.started for f in cmd.split() if f.endswith(".py")]
    assert sorted(files) == ["tests/test_a.py", "tests/test_b.py", "tests/test_c.py"]
    assert all("-rfE" in cmd for _, _, cmd in world.started)
    # A shard is already the split the browser-file refusal asks for, so it must not be refused.
    assert all(cmd.startswith(shard.SHARD_ENV) for _, _, cmd in world.started)


def test_failed_shard_gives_exit_1_and_lists_failed_ids(world, monkeypatch, capsys):
    world.codes["test_b"] = "1"
    jobs_with_b = lambda key: any("test_b" in cmd and jid in key for _, jid, cmd in world.started)
    monkeypatch.setattr(c, "_s3_text", lambda s3, bucket, key: (
        "FAILED tests/test_b.py::test_x - boom\n1 failed, 2 passed in 2.0s\n" if jobs_with_b(key)
        else "3 passed in 1.0s\n"))
    code = shard.cmd_shard(world.ctx, 3, "pytest tests")
    out = capsys.readouterr().out
    assert code == 1
    assert "tests/test_b.py::test_x" in out and "failed (exit 1)" in out


def test_start_failure_is_retried_once_in_a_new_session(world, capsys):
    world.fail_starts = [True]
    code = shard.cmd_shard(world.ctx, 1, "pytest tests")
    assert code == 0
    assert len(world.started) == 2 and len(sessions_started(world)) == 2
    assert len(world.ctx.stopped) == 2  # the failed session and the one that ran


def test_shard_that_fails_twice_is_reported_and_others_still_run(world, capsys):
    world.fail_for = {"test_b": 2}  # the same shard twice: its start and its retry
    world.codes = {}
    code = shard.cmd_shard(world.ctx, 3, "pytest tests")
    out = capsys.readouterr().out
    assert code == 1
    assert "not started" in out and "start failed" in out
    assert sorted(world.ctx.stopped) == sorted(sessions_started(world))


def test_ctrl_c_cancels_all_shards_and_stops_only_its_sessions(world, monkeypatch, capsys):
    world.ctx.state.tracked.append("someone-elses-session")
    real_wait = shard.concurrent.futures.wait
    calls = []

    def wait(pending, timeout=None):
        calls.append(1)
        if len(calls) == 1:
            import time

            time.sleep(0.2)  # let the workers start their jobs
            raise KeyboardInterrupt
        return real_wait(pending, timeout=timeout)

    monkeypatch.setattr(c, "_exit_code", lambda ctx, job_id: None)
    monkeypatch.setattr(shard.concurrent.futures, "wait", wait)
    code = shard.cmd_shard(world.ctx, 2, "pytest tests")
    assert code == 130
    assert "someone-elses-session" not in world.ctx.stopped
    assert sorted(world.ctx.stopped) == sorted(sessions_started(world))
    assert len([1 for _, cmd in world.ctx.ran if "kill -TERM" in cmd]) == 2


def test_keep_sessions_stops_nothing(world, capsys):
    assert shard.cmd_shard(world.ctx, 1, "pytest tests", keep_sessions=True) == 0
    assert world.ctx.stopped == []
    assert "kr stop --session" in capsys.readouterr().err


def test_timeout_cancels_the_job_and_fails(world, monkeypatch, capsys):
    monkeypatch.setattr(c, "_exit_code", lambda ctx, job_id: None)
    code = shard.cmd_shard(world.ctx, 1, "pytest tests", timeout_minutes=1e-9)
    assert code == 1 and "timeout" in capsys.readouterr().out
    assert any("kill -TERM" in cmd for _, cmd in world.ctx.ran)


def test_fewer_files_than_jobs_uses_fewer_shards(world, capsys):
    assert shard.cmd_shard(world.ctx, 8, "pytest tests") == 0
    assert len(world.started) == 3
    assert "using 3 shard(s) instead of 8" in capsys.readouterr().err


def test_write_weights_merges_measured_times(world, monkeypatch, capsys):
    out = world.tmp / "w.json"
    out.write_text(json.dumps({"tests/old.py": 5}))
    monkeypatch.setattr(c, "_s3_text", lambda *a: "1.25s call tests/test_a.py::t\n3 passed in 1s\n")
    assert shard.cmd_shard(world.ctx, 1, "pytest tests", write_weights=str(out)) == 0
    written = json.loads(out.read_text())
    assert written["tests/old.py"] == 5 and written["tests/test_a.py"] >= 1.25
    assert "--durations=0" in world.started[0][2]


def test_usage_errors(world):
    with pytest.raises(KrError, match="between 1 and"):
        shard.cmd_shard(world.ctx, 0, "pytest")
    with pytest.raises(KrError, match="empty"):
        shard.cmd_shard(world.ctx, 2, " ")
    with pytest.raises(KrError, match="timeout"):
        shard.cmd_shard(world.ctx, 2, "pytest", timeout_minutes=0)
    (world.tmp / "empty").mkdir()
    with pytest.raises(KrError, match="No test files"):
        shard.cmd_shard(world.ctx, 2, "pytest empty")
    assert world.started == []


# ------------------------------------------------------------------ CLI


def run_cli(monkeypatch, argv):
    seen = {}

    def fake(ctx, *args):
        seen["args"] = args
        return 7

    monkeypatch.setattr(c, "Context", lambda profile, region: object())
    monkeypatch.setattr(shard, "cmd_shard", fake)
    return cli.main(argv), seen.get("args")


def test_cli_passes_words_after_double_dash(monkeypatch):
    code, args = run_cli(monkeypatch, ["shard", "--jobs", "4", "--", "pytest", "-q", "-k", "a or b", "tests"])
    assert code == 7
    assert args == (4, "pytest -q -k 'a or b' tests", False, None, None, 60.0, False)


def test_cli_accepts_one_quoted_string_and_flags(monkeypatch):
    code, args = run_cli(monkeypatch, ["shard", "--jobs", "2", "--full", "--weights", "w.json", "--write-weights",
                                       "--timeout", "5", "--keep-sessions", "--", "cd kr && pytest -q"])
    assert code == 7
    assert args == (2, "cd kr && pytest -q", True, "w.json", "", 5.0, True)


def test_cli_requires_jobs_and_a_command(monkeypatch, capsys):
    for argv in (["shard", "--", "pytest"], ["shard", "--jobs", "0", "--", "pytest"], ["shard", "--jobs", "2"]):
        with pytest.raises(SystemExit) as info:
            cli.main(argv)
        assert info.value.code == 2


def test_read_log_prefers_the_live_session_over_a_stale_s3_copy(monkeypatch):
    from kiro_remote import commands as c

    calls = []

    class Remote:
        def run(self, command):
            calls.append(command)
            return 0, "1.50s call tests/test_a.py::t\n3 passed in 2.0s\n"

    class Ctx:
        def remote(self, session):
            return Remote()

    class FakeRun:
        ctx, poll = Ctx(), 0

    monkeypatch.setattr(c, "_s3_text", lambda *a: pytest.fail("S3 read although the session had the log"))
    log = shard._read_log(FakeRun(), "j20261208-000000-abcdef", "sess-1")
    assert shard.parse_durations(log) == {"tests/test_a.py": 1.5}
    assert calls and "/j20261208-000000-abcdef/output.log" in calls[0]


def test_read_log_falls_back_to_s3_when_the_session_fails(monkeypatch):
    from kiro_remote import commands as c

    class Ctx:
        def remote(self, session):
            raise RuntimeError("session gone")

        def s3(self):
            return None

        class cfg:
            bucket, developer = "b", "dev"

    class FakeRun:
        ctx, poll = Ctx(), 0

    monkeypatch.setattr(c, "_s3_text", lambda *a: "3 passed in 1s\n")
    assert "3 passed" in shard._read_log(FakeRun(), "j20261208-000000-abcdef", "sess-1")

# ------------------------------------------------------------------ pooled sessions


POOLED = "kr-dev-" + "p" * 32


@pytest.fixture
def pooled_world(world, monkeypatch):
    world.released, world.forgotten, world.refreshed = [], [], []
    # Run's `poll=POLL_SECONDS` default was bound at import, so the world fixture's patch of shard.POLL_SECONDS
    # never reaches it. A dead job is only confirmed on the second look, one poll later: a real 5 s wait.
    real_run = shard.Run
    monkeypatch.setattr(shard, "Run", lambda *a, **k: real_run(*a, **{**k, "poll": 0.0}))
    registry_ids = iter([POOLED])
    monkeypatch.setattr(shard, "pool_ids", lambda: {POOLED})
    monkeypatch.setattr(shard, "claim", lambda ctx, mode="exec", repo=None: next(registry_ids, None))
    monkeypatch.setattr(shard.warm_pool, "release", world.released.append)
    monkeypatch.setattr(shard.warm_pool, "forget", lambda ids: world.forgotten.extend(ids))
    monkeypatch.setattr(shard.warm_pool, "refresh", world.refreshed.append)
    return world


def test_healthy_pooled_session_is_released_not_stopped(pooled_world, capsys):
    assert shard.cmd_shard(pooled_world.ctx, 1, "pytest tests") == 0
    assert pooled_world.released == [POOLED] and pooled_world.refreshed == [POOLED]
    assert POOLED not in pooled_world.ctx.stopped and pooled_world.forgotten == []
    assert not any("KR_CANCELLED" in cmd or "kill" in cmd for _, cmd in pooled_world.ctx.ran)  # no cancel


def test_failed_shard_still_releases_pooled_session(pooled_world, capsys):
    pooled_world.codes["test_a"] = "1"
    assert shard.cmd_shard(pooled_world.ctx, 1, "pytest tests/test_a.py") == 1
    assert pooled_world.released == [POOLED] and POOLED not in pooled_world.ctx.stopped


def test_dead_job_on_pooled_session_is_cancelled_then_forgotten_and_stopped(pooled_world, monkeypatch, capsys):
    monkeypatch.setattr(c, "_exit_code", lambda ctx, job_id: None)
    monkeypatch.setattr(c, "looks_dead", lambda *a: True)
    assert shard.cmd_shard(pooled_world.ctx, 1, "pytest tests/test_a.py") == 1
    assert [s for s, _ in pooled_world.ctx.ran] == [POOLED]  # the cancel script ran on the pooled session
    assert pooled_world.ctx.stopped == [POOLED]
    assert pooled_world.forgotten == [POOLED] and pooled_world.released == []
    assert pooled_world.ctx.state.forgotten == [POOLED]


def test_start_failure_on_pooled_session_cancels_and_stops_it(pooled_world, capsys):
    pooled_world.fail_starts = [True]
    assert shard.cmd_shard(pooled_world.ctx, 1, "pytest tests/test_a.py") == 0
    assert POOLED in pooled_world.ctx.stopped and pooled_world.forgotten == [POOLED]
    assert any(s == POOLED for s, _ in pooled_world.ctx.ran)
    assert pooled_world.released == []


def test_failed_stop_of_unhealthy_pooled_session_says_the_kr_stop_command(pooled_world, monkeypatch, capsys):
    monkeypatch.setattr(c, "_exit_code", lambda ctx, job_id: None)
    monkeypatch.setattr(c, "looks_dead", lambda *a: True)

    def boom(self):
        raise RuntimeError("net down")
    monkeypatch.setattr(FakeRemote, "stop", boom)
    shard.cmd_shard(pooled_world.ctx, 1, "pytest tests/test_a.py")
    assert f"kr stop --session {POOLED}" in capsys.readouterr().err
    assert pooled_world.ctx.state.forgotten == []  # the record stays


def test_registry_passes_the_repo_slug_to_claim(world, monkeypatch):
    seen = []
    monkeypatch.setattr(shard, "pool_ids", lambda: {POOLED})
    monkeypatch.setattr(shard, "claim", lambda ctx, mode="exec", repo=None: seen.append(repo))
    shard.cmd_shard(world.ctx, 1, "pytest tests/test_a.py")
    assert seen == ["local/x"]


def test_handoff_hints_only_for_failed_jobs_whose_engine_stopped_them(monkeypatch, capsys):
    from kiro_remote import commands as c

    record = {"reason": "bedrock-throttle", "engine": "claude", "message": "Bedrock is throttling requests"}
    monkeypatch.setattr(c, "engine_unavailable", lambda ctx, job_id: record if job_id.endswith("aaaa") else None)
    results = [shard.ShardResult(0, [], state="failed", code=1, job_id="j20261210-000000-aaaa"),
               shard.ShardResult(1, [], state="failed", code=1, job_id="j20261210-000000-bbbb"),
               shard.ShardResult(2, [], state="passed", code=0, job_id="j20261210-000000-cccc")]
    shard._print_handoff_hints(None, results)
    err = capsys.readouterr().err
    assert err.count("kr resume") == 1 and "kr resume aaaa --engine kiro" in err


def test_locate_pytest_only_in_command_position():
    cmd = shard.locate_pytest("pip install pytest && pytest -q tests")
    assert cmd.before == ["&&"] or cmd.before[-1] == "pytest"
    assert cmd.before[:3] == ["pip", "install", "pytest"] and cmd.args == ["-q", "tests"]
    assert shard.locate_pytest("FOO=1 uv run --with x pytest -q a").args == ["-q", "a"]
    assert shard.locate_pytest("env A=b python3 -m pytest t").args == ["t"]
    assert shard.locate_pytest("uvx pytest t").args == ["t"]
    for bad in ("pip install pytest", "echo pytest", "python -m pip install pytest", "uv add pytest"):
        with pytest.raises(KrError):
            shard.locate_pytest(bad)
