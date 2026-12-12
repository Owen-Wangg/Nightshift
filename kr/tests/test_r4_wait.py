"""kr wait (r4): report at once without a final log, capped means > 8 MiB, stopped tail, summary line, poll pace,
heartbeat in the exit-code round, session answers kept across polls, logs read in parallel."""

from __future__ import annotations

import datetime
import io
import threading
from types import SimpleNamespace

import pytest
from botocore.exceptions import ClientError
from test_wait import J1, J2, Clock, ctx_for, key

from kiro_remote import wait


class CountingS3:
    """Fake S3 with metadata, per-key LastModified age and a GET log."""

    def __init__(self, clock, objects=None, meta=None, age=1.0):
        self.clock, self.objects, self.meta, self.age = clock, dict(objects or {}), meta or {}, age
        self.gets: list[str] = []
        self.lock = threading.Lock()

    def get_object(self, Bucket, Key):
        with self.lock:
            self.gets.append(Key)
        if Key not in self.objects:
            raise ClientError({"Error": {"Code": "NoSuchKey"}}, "GetObject")
        modified = datetime.datetime.fromtimestamp(self.clock.t - self.age, datetime.timezone.utc)
        return {"Body": io.BytesIO(self.objects[Key].encode()), "LastModified": modified,
                "Metadata": self.meta.get(Key, {})}


def report(s3, ids, states, clock, reported=None, tail=5):
    reported = set() if reported is None else reported
    wait._report_new(ctx_for(s3, ids), s3, "b", list(ids), states, reported, tail, clock=clock, first_seen={})
    return reported


def test_missing_final_log_without_new_runtime_is_reported_on_the_first_call(capsys):
    clock = Clock()
    s3 = CountingS3(clock, {key(J1, "exit_code-live"): "1"}, age=1.0)
    assert report(s3, [J1], {J1: "finished:1"}, clock) == {J1}
    assert "exit 1" in capsys.readouterr().out


def test_missing_final_log_on_new_runtime_settles_at_most_10_seconds(capsys):
    clock = Clock()
    s3 = CountingS3(clock, {key(J1, "exit_code-live"): "0", key(J1, "result-live"): "{}"}, age=1.0)
    ctx, states, reported, seen = ctx_for(s3, [J1]), {J1: "finished:0"}, set(), {}
    wait._report_new(ctx, s3, "b", [J1], states, reported, 5, clock=clock, first_seen=seen)
    assert reported == set()  # the log may still be syncing
    for _ in range(12):
        clock.sleep(1)
        wait._report_new(ctx, s3, "b", [J1], states, reported, 5, clock=clock, first_seen=seen)
        if reported:
            break
    assert reported == {J1} and clock.t - min(seen.values()) <= wait.SETTLE_CAP_SECONDS + 1


def test_scrubbed_log_is_whole_not_capped(capsys):
    # log-size says 81 bytes but the scrubbed body is 51: a log put in one piece is final, never held back
    clock = Clock()
    body = "Summary\nAll done here\n"
    s3 = CountingS3(clock, {key(J1, "exit_code-live"): "0", key(J1, "output-final.log"): body},
                    meta={key(J1, "output-final.log"): {"log-size": "81"}})
    assert report(s3, [J1], {J1: "finished:0"}, clock) == {J1}
    assert "summary: All done here" in capsys.readouterr().out


def test_log_cut_at_the_cap_is_final_and_reported_at_once(capsys):
    clock = Clock()
    s3 = CountingS3(clock, {key(J1, "exit_code-live"): "0", key(J1, "output-final.log"): "tail line\n",
                            key(J1, "result-live"): "{}"},
                    meta={key(J1, "output-final.log"): {"log-size": str(wait.OUTPUT_FINAL_MAX_BYTES + 5)}})
    assert report(s3, [J1], {J1: "finished:0"}, clock) == {J1}
    assert "| tail line" in capsys.readouterr().out


def test_stopped_job_without_final_log_prints_the_output_log_tail(capsys):
    clock = Clock()
    s3 = CountingS3(clock, {key(J1, "output.log"): "one\ntwo\nthree\n"})
    assert report(s3, [J1], {J1: "stopped"}, clock, tail=2) == {J1}
    out = capsys.readouterr().out
    assert "exit stopped" in out and "   | two" in out and "   | three" in out and "not found" not in out


def test_stopped_job_with_no_logs_at_all_says_so(capsys):
    clock = Clock()
    report(CountingS3(clock), [J1], {J1: "stopped"}, clock)
    assert "(output-final.log not found)" in capsys.readouterr().out


def test_summary_is_never_a_kr_or_tool_line():
    assert wait.log_summary(["[kr] fetching upstream", "[tool] Bash: ls", "Fixed the parser", "more"]) == "Fixed the parser"
    lines = ["[kr] fetching upstream", "[tool] Read x", "I fixed it", "[claude] result: success (3 turns)"]
    assert wait.log_summary(lines) == "I fixed it"
    assert wait.log_summary(["[kr] a", "[tool] b"]) == "-"
    assert wait.log_summary(["[kr] a", "Summary", "[tool] x", "Real line"]) == "Real line"


def test_poll_pace_is_quarter_second_for_10_s_then_one_second():
    clock = Clock()
    s3 = CountingS3(clock, {key(J1, "heartbeat-live"): str(int(clock.t))})
    delays = []

    def sleep(seconds):
        delays.append(seconds)
        clock.sleep(seconds)
        if len(delays) == 60:
            s3.objects[key(J1, "exit_code-live")] = "0"

    assert wait.cmd_wait(ctx_for(s3, [J1]), ["aa11"], sleep=sleep, clock=clock) == 0
    assert delays[:40] == [0.25] * 40 and set(delays[40:]) == {1}


def test_running_job_costs_three_gets_in_one_round():
    clock = Clock()
    s3 = CountingS3(clock, {key(J1, "heartbeat-live"): str(int(clock.t))})
    assert wait.job_state(s3, "b", f"agents/users/ann/jobs/{J1}/", clock.t) == "running"
    assert sorted(g.rsplit("/", 1)[1] for g in s3.gets) == ["exit_code", "exit_code-live", "heartbeat-live"]


def test_finished_job_ignores_a_failing_heartbeat_read():
    class Boom(CountingS3):
        def get_object(self, Bucket, Key):
            if Key.endswith("heartbeat-live"):
                raise ClientError({"Error": {"Code": "AccessDenied"}}, "GetObject")
            return super().get_object(Bucket, Key)

    clock = Clock()
    s3 = Boom(clock, {key(J1, "exit_code-live"): "3"})
    assert wait.job_state(s3, "b", f"agents/users/ann/jobs/{J1}/", clock.t) == "finished:3"


def _stale_ctx(s3, clock, started_ago=100):
    ctx = ctx_for(s3, ids=(J1,))
    ctx.state.jobs = [SimpleNamespace(id=J1, session="s1", started=clock.t - started_ago)]
    ctx.state.stopped = []
    ctx.state.sessions = [SimpleNamespace(id="s1", started=clock.t - started_ago, last_used=clock.t)]
    return ctx


def test_session_is_asked_once_per_20_s_not_once_per_poll():
    clock = Clock()
    s3 = CountingS3(clock, {key(J1, "heartbeat-live"): str(int(clock.t) - 100)})  # stale: not dead
    ctx = _stale_ctx(s3, clock)
    asked = []
    ctx.remote = lambda session: asked.append(clock.t) or SimpleNamespace(run_json=lambda cmd: [{"id": J1, "state": "running"}])
    assert wait.cmd_wait(ctx, ["aa11"], timeout_min=0.5, sleep=clock.sleep, clock=clock) == wait.TIMEOUT_EXIT
    assert 1 <= len(asked) <= 3  # 30 s of waiting, 20 s expiry (was one call per poll: about 30)


def test_session_past_its_lifetime_is_not_asked_at_all():
    clock = Clock()
    s3 = CountingS3(clock, {key(J1, "heartbeat-live"): str(int(clock.t) - 100)})
    ctx = _stale_ctx(s3, clock, started_ago=9 * 3600)
    ctx.remote = lambda session: pytest.fail("woke a session that is past its 8 hour life")
    assert wait.cmd_wait(ctx, ["aa11"], sleep=clock.sleep, clock=clock) == wait.STOPPED_EXIT


def test_read_failures_count_per_time_not_per_poll():
    from botocore.exceptions import EndpointConnectionError

    class Down(CountingS3):
        def get_object(self, Bucket, Key):
            raise EndpointConnectionError(endpoint_url="x")

    clock = Clock()
    s3 = Down(clock)
    with pytest.raises(wait.KrError, match=f"{wait.MAX_READ_FAILURES} times"):
        wait.cmd_wait(ctx_for(s3, [J1]), ["aa11"], sleep=clock.sleep, clock=clock)
    assert clock.t - 2_000_000_000.0 >= (wait.MAX_READ_FAILURES - 1) * wait.READ_FAILURE_TICK - 1


def test_reports_read_in_parallel_print_in_order(capsys):
    clock = Clock()
    barrier = threading.Barrier(2, timeout=5)

    class Slow(CountingS3):
        def get_object(self, Bucket, Key):
            if Key.endswith("output-final.log"):
                barrier.wait()  # both logs must be requested at the same time, or this times out
            return super().get_object(Bucket, Key)

    s3 = Slow(clock, {key(J1, "output-final.log"): "Summary\nfirst\n", key(J2, "output-final.log"): "Summary\nsecond\n"})
    report(s3, [J1, J2], {J1: "finished:0", J2: "finished:0"}, clock)
    out = capsys.readouterr().out
    assert out.index("first") < out.index("second")
