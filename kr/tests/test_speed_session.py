"""Speed fixes for sessions: warm replacement, parallel busy checks, held claims, background wake, one S3 client."""

from __future__ import annotations

import threading
import time
import types
from pathlib import Path

import pytest
from botocore.exceptions import ClientError

from kiro_remote import commands as c
from kiro_remote import pool
from kiro_remote.config import JobRecord, KrError, State

SID = "kr-dev-" + "a" * 32
SID2 = "kr-dev-" + "b" * 32
SID3 = "kr-dev-" + "c" * 32
BASE = "agents/users/dev/jobs/"


@pytest.fixture(autouse=True)
def config_home(tmp_path, monkeypatch):
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path))
    yield
    pool.release_hold()


class CountingS3:
    """Fake S3 that counts every request by operation."""

    def __init__(self, objects=None):
        self.objects = objects or {}
        self.calls: list[tuple[str, str]] = []
        self.lock = threading.Lock()

    def _note(self, op, key):
        with self.lock:
            self.calls.append((op, key))

    def count(self, op=None):
        return sum(1 for o, _ in self.calls if op in (None, o))

    def get_object(self, Bucket, Key, **_):
        self._note("get", Key)
        if Key not in self.objects:
            raise ClientError({"Error": {"Code": "NoSuchKey", "Message": "x"}}, "GetObject")
        import io
        return {"Body": io.BytesIO(self.objects[Key].encode())}

    def head_object(self, Bucket, Key):
        self._note("head", Key)
        if Key not in self.objects:
            raise ClientError({"Error": {"Code": "404", "Message": "x"}}, "HeadObject")
        return {"ContentLength": 1}


class Ctx:
    def __init__(self, s3=None, idle_timeout=3600):
        self.cfg = types.SimpleNamespace(idle_timeout=idle_timeout, developer="dev", bucket="b")
        self.state = State.load()
        self._s3 = s3 or CountingS3()

    def s3(self):
        return self._s3

    def remote(self, session_id):
        return types.SimpleNamespace(session_id=session_id, run_json=lambda _cmd: [])


def pooled(ctx, *ids):
    for session_id in ids:
        ctx.state.track_session(session_id, "exec")
        pool.add(session_id)
    ctx.state.save()


def job(ctx, job_id, session):
    ctx.state.add_job(JobRecord(id=job_id, session=session, mode="exec", repo=None, summary="x", started=time.time()))
    ctx.state.save()


# ---- (1) work_session replaces a stale current session with a warm one


class WS(c.Context):
    def __init__(self, idle_timeout=3600):
        self.cfg = types.SimpleNamespace(idle_timeout=idle_timeout, developer="dev", bucket="b", runtime_arn="arn")
        self.state = State.load()
        self.boto = types.SimpleNamespace()
        self._s3 = None

    def remote(self, session_id):
        return types.SimpleNamespace(session_id=session_id)


def stale_current(ws, session=SID3):
    ws.state.touch_session(session, "run")
    ws.state.session_used = time.time() - 10_000
    ws.state.save()


def test_work_session_takes_a_warm_session_when_the_current_one_is_not_fresh(monkeypatch, capsys):
    ws = WS()
    stale_current(ws)
    pooled(ws, SID)
    seen = {}
    monkeypatch.setattr(pool, "is_busy", lambda *_a, **_k: False)
    real = pool.claim

    def spy(ctx, mode="exec", repo=None, keep=False):
        seen["repo"] = repo
        return real(ctx, mode, repo, keep)

    monkeypatch.setattr(pool, "claim", spy)
    assert ws.work_session(False, "run", "o/r").session_id == SID
    assert seen["repo"] == "o/r"
    err = capsys.readouterr().err
    assert err.count("replaced it") == 1 and err.strip().count("\n") == 0


def test_work_session_keeps_a_stale_session_that_runs_a_job_of_yours(monkeypatch):
    ws = WS()
    stale_current(ws)
    pooled(ws, SID)
    monkeypatch.setattr(pool, "is_busy", lambda _c, sid, jobs=None: sid == SID3)
    assert ws.work_session(False, "run", "o/r").session_id == SID3


def test_work_session_keeps_a_fresh_session_without_asking_the_pool(monkeypatch):
    ws = WS()
    ws.state.touch_session(SID3, "run")
    pooled(ws, SID)
    monkeypatch.setattr(pool, "claim", lambda *a, **k: pytest.fail("claimed"))
    assert ws.work_session(False, "run").session_id == SID3


def test_work_session_passes_the_repository_to_a_new_session_claim(monkeypatch):
    ws = WS()
    seen = []
    monkeypatch.setattr(pool, "claim", lambda ctx, mode="exec", repo=None, keep=False: seen.append((repo, keep)))
    ws.work_session(True, "exec", "o/r", hold=True)
    assert seen == [("o/r", True)]


# ---- (2) busy checks: parallel, finished jobs skipped, S3 errors are busy


def test_is_busy_skips_jobs_already_known_finished():
    s3 = CountingS3({f"{BASE}j1/exit_code": "0"})
    ctx = Ctx(s3)
    job(ctx, "j1", SID)
    assert not pool.is_busy(ctx, SID)
    first = s3.count()
    assert first > 0
    assert not pool.is_busy(ctx, SID)
    assert s3.count() == first  # no request for a job seen finished


def test_is_busy_checks_the_jobs_of_a_session_in_parallel(monkeypatch):
    ctx = Ctx()
    for n in range(4):
        job(ctx, f"j{n}", SID)
    barrier = threading.Barrier(4, timeout=5)

    def exit_code(_ctx, _job_id):
        barrier.wait()  # only passes when all four run at once
        return "0"

    monkeypatch.setattr(c, "_exit_code", exit_code)
    assert not pool.is_busy(ctx, SID)


def test_is_busy_counts_an_s3_error_as_busy(monkeypatch):
    ctx = Ctx()
    job(ctx, "j1", SID)
    job(ctx, "j2", SID)

    def exit_code(_ctx, job_id):
        if job_id == "j2":
            raise ClientError({"Error": {"Code": "AccessDenied", "Message": "x"}}, "GetObject")
        return "0"

    monkeypatch.setattr(c, "_exit_code", exit_code)
    assert pool.is_busy(ctx, SID)


def test_claim_checks_all_candidates_together(monkeypatch):
    ctx = Ctx()
    pooled(ctx, SID, SID2)
    job(ctx, "j1", SID)
    job(ctx, "j2", SID2)
    barrier = threading.Barrier(2, timeout=5)

    def is_busy(_ctx, sid, jobs=None):
        barrier.wait()  # both candidates are asked at once
        return sid == SID

    monkeypatch.setattr(pool, "is_busy", is_busy)
    assert pool.claim(ctx) == SID2


def test_claim_treats_a_failed_busy_check_as_busy(monkeypatch):
    ctx = Ctx()
    pooled(ctx, SID)

    def boom(*_a, **_k):
        raise RuntimeError("s3 down")

    monkeypatch.setattr(pool, "is_busy", boom)
    assert pool.claim(ctx) is None


# ---- (3) the claim stays held until the job is recorded


def test_a_kept_claim_is_renewed_until_the_hold_is_released(monkeypatch):
    ctx = Ctx()
    pooled(ctx, SID)
    monkeypatch.setattr(pool, "is_busy", lambda *_a, **_k: False)
    renewed = threading.Event()
    monkeypatch.setattr(pool, "refresh", lambda sid: renewed.set())
    monkeypatch.setattr(pool, "CLAIM_SECONDS", 0.03)  # beat every 0.01 s; the lease is over at once
    real_keep = pool.keep_claimed
    monkeypatch.setattr(pool, "keep_claimed", lambda sid: real_keep(sid, every=0.01))
    assert pool.claim(ctx, keep=True) == SID
    assert renewed.wait(2)
    assert SID in pool._HELD
    pool.release_hold(SID)
    assert SID not in pool._HELD


def test_claim_without_keep_holds_nothing(monkeypatch):
    ctx = Ctx()
    pooled(ctx, SID)
    monkeypatch.setattr(pool, "is_busy", lambda *_a, **_k: False)
    assert pool.claim(ctx) == SID
    assert not pool._HELD


def test_fan_groups_hold_every_claimed_session_and_record_releases_one(monkeypatch):
    ctx = Ctx()
    pooled(ctx, SID, SID2)
    monkeypatch.setattr(pool, "is_busy", lambda *_a, **_k: False)
    groups = pool.fan_groups(ctx, 6)
    assert {s for s, _ in groups} == {SID, SID2} == set(pool._HELD)
    real = types.SimpleNamespace(state=State.load(), cfg=ctx.cfg)
    c.Context.record(real, "j1", SID, "run", "o/r", "x")
    assert set(pool._HELD) == {SID2}


def test_run_releases_the_hold_when_the_start_fails(monkeypatch):
    ctx = Ctx()
    pooled(ctx, SID)
    monkeypatch.setattr(pool, "is_busy", lambda *_a, **_k: False)
    pool.claim(ctx, keep=True)
    monkeypatch.setattr(c, "require_prompt", lambda p: None)
    monkeypatch.setattr(c, "engine_and_model", lambda e, m, cfg: ("kiro", m))
    monkeypatch.setattr(c, "resolve_repo", lambda ctx_, arg: types.SimpleNamespace(
        slug="o/r", to_json=dict))
    ctx.work_session = lambda new, mode, repo, hold=False: types.SimpleNamespace(session_id=SID)

    def boom(*_a, **_k):
        raise KrError("start failed")

    monkeypatch.setattr(c, "_start_recorded", boom)
    with pytest.raises(KrError, match="start failed"):
        c._run_job(ctx, "do it", None, None, None, True, False)
    assert not pool._HELD


# ---- (4) kr exec wakes a not-fresh session while the snapshot is built


class WakeRemote:
    def __init__(self, error=None):
        self.session_id = SID
        self.events: list[str] = []
        self.error = error
        self._woken = False
        self.stopped = 0
        self.stdin = []

    def wake(self, deadline=None):
        self.events.append("wake-start")
        time.sleep(0.05)
        if self.error:
            raise self.error
        self._woken = True
        self.events.append("wake-done")

    def stop(self):
        self.stopped += 1
        return True

    def run_json(self, command, stdin=None):
        self.stdin.append(stdin)
        return {"ok": True}


@pytest.fixture
def exec_env(monkeypatch):
    ctx = Ctx()
    ctx.work_session = lambda new, mode, repo, hold=False: remote
    ctx.record = lambda *a, **k: None
    monkeypatch.setattr(c, "repo_root", lambda: Path("."))
    monkeypatch.setattr(c, "_exec_repo", lambda ctx_, root: {"slug": "o/r"})
    monkeypatch.setattr(c, "_subdir", lambda root: None)
    monkeypatch.setattr(c, "follow", lambda r, j: "0")
    remote = WakeRemote()
    return ctx, remote


def fake_import(remote, order):
    def _import(ctx, rem, root, job_id, repo, history, shared=None, ready=None):
        order.append("snapshot")
        time.sleep(0.01)
        if ready:
            ready()
        order.append("first-run")
    return _import


def test_exec_wakes_a_not_fresh_session_during_the_snapshot_and_joins_before_run(exec_env, monkeypatch):
    ctx, remote = exec_env
    order: list[str] = []

    def work_session(new, mode, repo, hold=False):
        order.append(f"chosen:{repo}")
        return remote

    ctx.work_session = work_session
    real_import = fake_import(remote, order)

    def _import(*a, **k):
        real_import(*a, **k)
        assert remote.events == ["wake-start", "wake-done"]  # joined before the first run
    monkeypatch.setattr(c, "_import_changes", _import)
    assert c.cmd_exec(ctx, "make", True, False, [], False) == 0
    assert order == ["chosen:o/r", "snapshot", "first-run"]
    assert remote.stopped == 0


def test_exec_does_not_wake_in_the_background_when_the_session_is_fresh(exec_env, monkeypatch):
    ctx, remote = exec_env
    ctx.state.touch_session(SID, "exec")
    monkeypatch.setattr(c, "_import_changes", lambda *a: None)
    assert c.cmd_exec(ctx, "make", True, False, [], False) == 0
    assert remote.events == []


def test_exec_raises_the_wake_error_like_run_would(exec_env, monkeypatch):
    ctx, remote = exec_env
    remote.error = KrError("no capacity")
    monkeypatch.setattr(c, "_import_changes", fake_import(remote, []))
    with pytest.raises(KrError, match="no capacity"):
        c.cmd_exec(ctx, "make", True, False, [], False)


def test_exec_wraps_a_transient_wake_error_as_run_does(exec_env, monkeypatch):
    ctx, remote = exec_env
    remote.error = ConnectionResetError("reset")
    monkeypatch.setattr(c, "_import_changes", fake_import(remote, []))
    with pytest.raises(KrError, match="The connection to the runtime failed"):
        c.cmd_exec(ctx, "make", True, False, [], False)


def test_exec_stops_the_woken_session_when_the_snapshot_fails(exec_env, monkeypatch):
    ctx, remote = exec_env

    def failing(*a, **k):
        raise KrError("snapshot too big")

    monkeypatch.setattr(c, "_import_changes", failing)
    with pytest.raises(KrError, match="snapshot too big"):
        c.cmd_exec(ctx, "make", True, False, [], False)
    assert remote.stopped == 1


def test_exec_does_not_stop_a_woken_session_that_runs_another_job(exec_env, monkeypatch):
    ctx, remote = exec_env
    job(ctx, "j9", SID)
    monkeypatch.setattr(pool, "is_busy", lambda *a, **k: True)
    monkeypatch.setattr(c, "_import_changes", lambda *a, **k: (_ for _ in ()).throw(KrError("bad")))
    with pytest.raises(KrError, match="bad"):
        c.cmd_exec(ctx, "make", True, False, [], False)
    assert remote.stopped == 0


# ---- (5) one S3 client, head_object, parallel grace, started_at from the job id


def test_context_creates_the_s3_client_once():
    made = []
    ctx = WS()
    ctx.boto = types.SimpleNamespace(client=lambda name: made.append(name) or object())
    first = ctx.s3()
    assert [ctx.s3() for _ in range(5)] == [first] * 5
    assert made == ["s3"]


def test_context_s3_is_created_once_across_threads():
    made = []
    ctx = WS()
    ctx.boto = types.SimpleNamespace(client=lambda name: (time.sleep(0.01), made.append(name), object())[2])
    threads = [threading.Thread(target=ctx.s3) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert made == ["s3"]


def test_grace_uses_head_requests_for_a_final_log_and_never_reads_its_body():
    s3 = CountingS3({f"{BASE}j1/output-final.log": "x" * 1000, f"{BASE}j2/output-final.log": "y"})
    ctx = Ctx(s3)
    assert c._grace_seconds(ctx, ["j1", "j2"]) == 0.0
    assert s3.count("get") == 0 and s3.count("head") == 2


def test_grace_reads_the_exit_code_only_for_jobs_without_a_final_log(monkeypatch):
    s3 = CountingS3({f"{BASE}j1/output-final.log": "x", f"{BASE}j2/exit_code": "0"})
    ctx = Ctx(s3)
    assert c._grace_seconds(ctx, ["j1", "j2"]) == c.FAN_GRACE_SECONDS  # j2 has no timestamp from this fake
    assert not any(op == "get" and "j1" in key for op, key in s3.calls)


def test_grace_checks_the_jobs_in_parallel():
    barrier = threading.Barrier(3, timeout=5)

    class S3(CountingS3):
        def head_object(self, Bucket, Key):
            barrier.wait()  # passes only when all three jobs are checked at once
            return super().head_object(Bucket, Key)

    s3 = S3({f"{BASE}j{n}/output-final.log": "x" for n in range(3)})
    assert c._grace_seconds(Ctx(s3), ["j0", "j1", "j2"]) == 0.0


def test_grace_treats_an_s3_error_as_a_full_wait():
    class Denied(CountingS3):
        def head_object(self, Bucket, Key):
            raise ClientError({"Error": {"Code": "AccessDenied", "Message": "x"}}, "HeadObject")

    assert c._grace_seconds(Ctx(Denied()), ["j1"]) == c.FAN_GRACE_SECONDS


def test_status_takes_started_at_from_the_job_id_without_reading_the_object():
    s3 = CountingS3({f"{BASE}j20260102-030405-abc123/spec.json": '{"mode": "run", "prompt": "p"}',
                     f"{BASE}j20260102-030405-abc123/exit_code": "0"})
    row = c._job_from_s3(s3, "b", f"{BASE}j20260102-030405-abc123/", time.time())
    assert row["started_at"] == "2026-01-02T03:04:05Z"
    assert not any(key.endswith("started_at") for _, key in s3.calls)


def test_status_falls_back_to_the_object_when_the_id_does_not_parse():
    s3 = CountingS3({f"{BASE}oddname/spec.json": '{"mode": "run", "prompt": "p"}',
                     f"{BASE}oddname/exit_code": "0",
                     f"{BASE}oddname/started_at": "2025-05-06T07:08:09Z\n"})
    row = c._job_from_s3(s3, "b", f"{BASE}oddname/", time.time())
    assert row["started_at"] == "2025-05-06T07:08:09Z"
    bad = c._job_from_s3(CountingS3({f"{BASE}j20269999-999999-abc123/spec.json": '{"mode": "run"}',
                                     f"{BASE}j20269999-999999-abc123/exit_code": "0",
                                     f"{BASE}j20269999-999999-abc123/started_at": "2025-01-01T00:00:00Z"}),
                         "b", f"{BASE}j20269999-999999-abc123/", time.time())
    assert bad["started_at"] == "2025-01-01T00:00:00Z"


# ---- (6) kr fan --new-session with too few idle sessions says how jobs share a microVM


def fan_env(monkeypatch, tmp_path, groups, lines):
    ctx = Ctx()
    ctx.work_session = lambda *a, **k: (_ for _ in ()).throw(KrError("stop here"))
    ctx.remote = lambda sid: (_ for _ in ()).throw(KrError("stop here"))
    monkeypatch.setattr(c, "resolve_repo", lambda ctx_, arg: types.SimpleNamespace(slug="o/r", to_json=dict))
    monkeypatch.setattr(c, "engine_and_model", lambda e, m, cfg: ("kiro", m))
    monkeypatch.setattr(c, "fan_groups", lambda ctx_, n, repo=None: groups)
    path = tmp_path / "p.txt"
    path.write_text("\n".join(lines) + "\n")
    return ctx, str(path)


def test_fan_new_session_with_no_idle_pool_session_starts_new_microvms_for_the_missing_groups(monkeypatch, tmp_path, capsys):
    ctx, path = fan_env(monkeypatch, tmp_path, [], [f"task {n}" for n in range(7)])
    with pytest.raises(KrError):
        c.cmd_fan(ctx, path, None, None, None, True)
    err = capsys.readouterr().err
    # Behaviour change (kr fan new microVMs): the jobs no longer share one microVM; each group gets its own.
    assert "share one microVM" not in err
    assert "3 of 3 microVMs start cold" in err and "kr pool start 3" in err


def test_fan_says_nothing_when_enough_pool_sessions_are_idle(monkeypatch, tmp_path, capsys):
    ctx, path = fan_env(monkeypatch, tmp_path, [(SID, [0, 1, 2]), (SID2, [3, 4])], [f"t{n}" for n in range(5)])
    monkeypatch.setattr(c, "_fan_spread", lambda *a, **k: 0)
    assert c.cmd_fan(ctx, path, None, None, None, True) == 0
    assert "share one microVM" not in capsys.readouterr().err


def test_fan_says_nothing_without_new_session(monkeypatch, tmp_path, capsys):
    ctx, path = fan_env(monkeypatch, tmp_path, [], [f"t{n}" for n in range(7)])
    with pytest.raises(KrError):
        c.cmd_fan(ctx, path, None, None, None, False)
    assert "share one microVM" not in capsys.readouterr().err
