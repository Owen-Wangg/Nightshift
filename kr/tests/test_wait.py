"""kr wait."""

from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest
from botocore.exceptions import EndpointConnectionError

from kiro_remote import cli, wait
from kiro_remote.config import KrError

J1, J2 = "20260101T000000Z-aaaa11", "20260101T000001Z-bbbb22"


class FakeS3:
    def __init__(self, objects):
        self.objects = objects  # key -> text
        self.fail = False

    def get_object(self, Bucket, Key):
        if self.fail:
            raise EndpointConnectionError(endpoint_url="x")
        if Key not in self.objects:
            from botocore.exceptions import ClientError
            raise ClientError({"Error": {"Code": "NoSuchKey"}}, "GetObject")
        import datetime
        import io
        return {"Body": io.BytesIO(self.objects[Key].encode()), "LastModified": datetime.datetime.now(datetime.timezone.utc)}


def ctx_for(s3, ids=(J1, J2)):
    jobs = [SimpleNamespace(id=i) for i in ids]

    def find(ref):
        hits = [j for j in jobs if j.id.endswith(ref)]
        if not hits:
            raise KrError("No job")
        return hits[0]

    return SimpleNamespace(cfg=SimpleNamespace(developer="ann", bucket="b"), state=SimpleNamespace(find_job=find),
                           s3=lambda: s3)


def key(job, name):
    return f"agents/users/ann/jobs/{job}/{name}"


class Clock:
    def __init__(self):
        self.t = 2_000_000_000.0

    def __call__(self):
        return self.t

    def sleep(self, seconds):
        self.t += seconds


def run(ctx, refs, clock=None, **kw):
    clock = clock or Clock()
    return wait.cmd_wait(ctx, refs, sleep=clock.sleep, clock=clock, **kw)


def test_all_succeed_exit_0(capsys):
    s3 = FakeS3({key(J1, "exit_code-live"): "0\n", key(J2, "exit_code"): "0"})
    assert run(ctx_for(s3), ["aa11", "bb22"]) == 0
    out = capsys.readouterr().out
    assert "aa11" in out and "finished:0" in out


def test_failure_exit_1(capsys):
    s3 = FakeS3({key(J1, "exit_code-live"): "0", key(J2, "exit_code-live"): "3"})
    assert run(ctx_for(s3), ["aa11", "bb22"]) == 1
    assert "finished:3" in capsys.readouterr().out


def test_waits_until_job_ends():
    clock = Clock()
    s3 = FakeS3({key(J1, "heartbeat-live"): str(int(clock.t))})
    calls = []

    def sleep(seconds):
        calls.append(seconds)
        clock.sleep(seconds)
        s3.objects[key(J1, "exit_code-live")] = "0"

    assert wait.cmd_wait(ctx_for(s3), ["aa11"], sleep=sleep, clock=clock) == 0
    assert calls == [0.25] and wait.POLL_SECONDS == 1


def test_any_returns_on_first_end(capsys):
    clock = Clock()
    s3 = FakeS3({key(J1, "exit_code-live"): "0", key(J2, "heartbeat-live"): str(int(clock.t))})
    assert run(ctx_for(s3), ["aa11", "bb22"], clock, any_job=True) == 0
    assert "running" in capsys.readouterr().out


def test_timeout_exit_124(capsys):
    clock = Clock()
    s3 = FakeS3({key(J1, "heartbeat-live"): str(int(clock.t))})
    s3.objects[key(J1, "heartbeat-live")] = "9999999999"
    assert run(ctx_for(s3), ["aa11"], clock, timeout_min=1) == 124
    assert "Timed out" in capsys.readouterr().err


def test_stale_job_is_stale_and_dead_one_is_stopped():
    clock = Clock()
    s3 = FakeS3({key(J1, "heartbeat-live"): str(int(clock.t) - 100)})
    assert wait.job_state(s3, "b", f"agents/users/ann/jobs/{J1}/", clock.t) == "stale"
    s3.objects[key(J1, "heartbeat-live")] = str(int(clock.t) - 10**6)
    assert wait.job_state(s3, "b", f"agents/users/ann/jobs/{J1}/", clock.t) == "stopped"
    assert run(ctx_for(s3), ["aa11"], clock) == 125  # stopped, not failed


def test_stale_beyond_270_s_keeps_waiting_until_fan_dead_limit():
    from kiro_remote.commands import FAN_DEAD_SECONDS

    clock = Clock()
    prefix = f"agents/users/ann/jobs/{J1}/"
    s3 = FakeS3({key(J1, "heartbeat-live"): str(int(clock.t) - 300)})
    assert wait.job_state(s3, "b", prefix, clock.t) == "stale"
    assert run(ctx_for(s3), ["aa11"], clock, timeout_min=1) == 124
    s3.objects[key(J1, "heartbeat-live")] = str(int(clock.t) - FAN_DEAD_SECONDS + 5)
    assert wait.job_state(s3, "b", prefix, clock.t) == "stale"
    s3.objects[key(J1, "heartbeat-live")] = str(int(clock.t) - FAN_DEAD_SECONDS - 5)
    assert wait.job_state(s3, "b", prefix, clock.t) == "stopped"
    assert run(ctx_for(s3), ["aa11"], clock) == 125


def _ctx_with_session(s3, clock, *, stopped=False, last_used=None):
    ctx = ctx_for(s3, ids=(J1,))
    ctx.cfg.idle_timeout = 900
    ctx.state.jobs = [SimpleNamespace(id=J1, session="s1", started=clock.t - 100)]
    ctx.state.stopped = ["s1"] if stopped else []
    ctx.state.sessions = [SimpleNamespace(id="s1", started=clock.t - 100,
                                          last_used=clock.t - 100 if last_used is None else last_used)]
    return ctx


def test_stale_job_in_stopped_session_is_ended(capsys):
    clock = Clock()
    s3 = FakeS3({key(J1, "heartbeat-live"): str(int(clock.t) - 100)})
    assert run(_ctx_with_session(s3, clock, stopped=True), ["aa11"], clock) == 125
    assert "stopped" in capsys.readouterr().out


def _live(ctx, answer):
    ctx.remote = lambda session: SimpleNamespace(run_json=lambda cmd: answer)


def test_stale_job_the_live_session_reports_stopped_is_ended(capsys):
    clock = Clock()
    s3 = FakeS3({key(J1, "heartbeat-live"): str(int(clock.t) - 100)})
    ctx = _ctx_with_session(s3, clock)
    _live(ctx, [{"id": J1, "state": "stopped"}])
    assert run(ctx, ["aa11"], clock) == 125
    assert "stopped" in capsys.readouterr().out


def test_stale_job_the_live_session_runs_keeps_waiting():
    clock = Clock()
    s3 = FakeS3({key(J1, "heartbeat-live"): str(int(clock.t) - 600)})
    ctx = _ctx_with_session(s3, clock, last_used=clock.t - 5000)
    _live(ctx, [{"id": J1, "state": "running"}])
    assert run(ctx, ["aa11"], clock, timeout_min=1) == 124


def test_stale_job_in_live_session_keeps_waiting():
    clock = Clock()
    s3 = FakeS3({key(J1, "heartbeat-live"): str(int(clock.t) - 100)})
    ctx = _ctx_with_session(s3, clock)

    def sleep(seconds):
        clock.sleep(seconds)
        s3.objects[key(J1, "exit_code-live")] = "0"

    assert wait.cmd_wait(ctx, ["aa11"], sleep=sleep, clock=clock) == 0


def test_running_job_in_idle_session_is_not_ended():
    clock = Clock()
    s3 = FakeS3({key(J1, "heartbeat-live"): str(int(clock.t))})
    ctx = _ctx_with_session(s3, clock, last_used=clock.t - 5000)
    assert run(ctx, ["aa11"], clock, timeout_min=1) == 124


def test_ctrl_c_exits_130(capsys):
    s3 = FakeS3({key(J1, "heartbeat-live"): "9999999999"})

    def sleep(_):
        raise KeyboardInterrupt

    assert wait.cmd_wait(ctx_for(s3), ["aa11"], sleep=sleep, clock=Clock()) == 130


def test_repeated_s3_errors_raise():
    s3 = FakeS3({})
    s3.fail = True
    with pytest.raises(KrError, match="in a row"):
        run(ctx_for(s3), ["aa11"])


def test_needs_a_job_or_all_running():
    with pytest.raises(KrError):
        run(ctx_for(FakeS3({})), [])
    with pytest.raises(KrError):
        run(ctx_for(FakeS3({})), ["aa11"], timeout_min=0)


def test_all_running_with_none_running(monkeypatch, capsys):
    from kiro_remote import commands
    monkeypatch.setattr(commands, "_jobs_from_s3", lambda ctx, limit=20: [{"id": J1, "state": "finished:0"}])
    assert run(ctx_for(FakeS3({})), [], all_running=True) == 0


def test_all_running_waits_for_running(monkeypatch):
    from kiro_remote import commands
    monkeypatch.setattr(commands, "_jobs_from_s3", lambda ctx, limit=20: [{"id": J1, "state": "running"}])
    s3 = FakeS3({key(J1, "exit_code-live"): "0"})
    assert run(ctx_for(s3), [], all_running=True) == 0


def test_parser_accepts_wait():
    args = cli._parser().parse_args(["wait", "aa11", "--any", "--timeout", "5"])
    assert args.jobs == ["aa11"] and args.any and args.timeout == 5


def test_poll_delay_starts_short_and_backs_off_to_the_cap():
    from kiro_remote.aws import poll_delay

    assert [poll_delay(n, 12) for n in range(6)] == [3.0, 3.0, 6.0, 12, 12, 12]
    assert poll_delay(0, 1) == 1


def test_parallel_map_keeps_order_and_returns_errors():
    from kiro_remote.aws import parallel_map

    def fn(x):
        if x == 2:
            raise ValueError("two")
        return x * 10

    out = parallel_map(fn, [1, 2, 3])
    assert out[0] == 10 and out[2] == 30 and isinstance(out[1], ValueError)
    assert parallel_map(fn, []) == []


@pytest.mark.skipif(sys.platform == "win32", reason="needs a real SIGINT")
def test_parallel_map_does_not_wait_for_running_reads_on_ctrl_c():
    import threading

    from kiro_remote.aws import parallel_map

    # No real signal and no wall clock (both flaky under a loaded test run): the first read raises
    # KeyboardInterrupt, the others block until `release`. The unfixed code (a `with` pool) waits in
    # __exit__ until the safety timer sets `release`; the fixed code raises while the reads still block.
    release = threading.Event()
    unblock = threading.Timer(10, release.set)  # a safety net so the unfixed code cannot hang the suite
    unblock.start()

    def read(item):
        if item == 1:
            raise KeyboardInterrupt
        release.wait()

    try:
        with pytest.raises(KeyboardInterrupt):
            parallel_map(read, [1, 2, 3])
        assert not release.is_set()  # Ctrl+C came back before the running reads ended
    finally:
        release.set()
        unblock.cancel()


def test_wait_reads_jobs_in_parallel():
    import threading

    clock = Clock()
    s3 = FakeS3({key(J1, "exit_code-live"): "0", key(J2, "exit_code-live"): "0"})
    seen = set()
    real = s3.get_object

    def get_object(**kw):
        seen.add(threading.current_thread().name)
        return real(**kw)

    s3.get_object = get_object
    assert wait.cmd_wait(ctx_for(s3), ["aa11", "bb22"], sleep=clock.sleep, clock=clock) == 0
    assert seen and "MainThread" not in seen  # the reads ran on the pool, not the caller


# ------------------------------------------------------------------ gen2: login errors and exit codes


def test_expired_login_stops_at_once_with_one_hint(capsys):
    from botocore.exceptions import SSOTokenLoadError

    class Expired(FakeS3):
        calls = 0

        def get_object(self, Bucket, Key):
            Expired.calls += 1
            raise SSOTokenLoadError(error_msg="Error loading SSO Token: expired")

    with pytest.raises(KrError, match="aws sso login") as raised:
        run(ctx_for(Expired({})), ["aa11"])
    assert Expired.calls <= 4  # one poll (a few reads), not five polls
    assert str(raised.value).count("aws sso login") == 1
    assert "running" not in capsys.readouterr().out  # no table of states that were never read


def test_offline_wait_keeps_trying_and_names_no_url():
    s3 = FakeS3({})
    s3.fail = True
    with pytest.raises(KrError, match="5 times") as raised:
        run(ctx_for(s3), ["aa11"])
    assert "http" not in str(raised.value)


def test_exit_codes_stopped_is_not_failed():
    clock = Clock()
    dead = {key(J1, "heartbeat-live"): str(int(clock.t) - 10**6)}
    assert run(ctx_for(FakeS3(dict(dead))), ["aa11"], clock) == wait.STOPPED_EXIT == 125
    failed = {**dead, key(J2, "exit_code-live"): "3"}
    assert run(ctx_for(FakeS3(failed)), ["aa11", "bb22"], clock) == 1  # a failure wins over a stop
    ok = {**dead, key(J2, "exit_code-live"): "0"}
    assert run(ctx_for(FakeS3(ok)), ["aa11", "bb22"], clock) == 125


def test_help_documents_the_exit_codes(capsys):
    for command, words in (("wait", ("125", "124", "130")), ("logs", ("125",))):
        with pytest.raises(SystemExit):
            cli.main([command, "--help"])
        text = " ".join(capsys.readouterr().out.split())
        assert all(word in text for word in words), command
        assert "stopped" in text
