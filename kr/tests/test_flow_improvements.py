"""kr flow: dead jobs, test start retries, marker nonce and parsing, Ctrl-C cleanup message."""

from __future__ import annotations

import io

import pytest
from botocore.exceptions import ClientError
from test_flow import FakeS3Jobs, FakeStarter, ctx, manifest, manifest_file, prepare_command, run_to  # noqa: F401

from kiro_remote import flow as f

NONCE = "0123456789abcdef"


def after_work(nonce=""):
    state = f.new_state(manifest(), 30, nonce=nonce)
    return f.advance(state, {r.key: f.JobResult("w-" + r.key, 0, "") for r in state.pending})


# ---- (1) dead jobs


def test_dead_worker_gets_a_fix_round_but_a_timed_out_one_stays_unknown():
    state = f.new_state(manifest(), 30)
    dead = f.JobResult("w1", None, "", "crashed", dead=True)
    ok = f.JobResult("w2", 0, "")
    nxt = f.advance(state, {"work:a:0": dead, "work:b:0": ok})
    assert nxt.phase == "test" and not any(t.unknown for t in nxt.tasks)
    nxt = f.advance(state, {"work:a:0": dead, "work:b:0": dead})
    assert nxt.phase == "fix" and nxt.fix_rounds == 1
    assert nxt.pending[0].base == state.manifest.base  # nothing pushed: start again from the base
    timed_out = f.JobResult("w1", None, "", "no exit code after 300 minutes")
    assert f.advance(state, {"work:a:0": timed_out, "work:b:0": ok}).outcome == "unresolved"


class FakeS3:
    def __init__(self, files):
        self.files = files

    def get_object(self, Bucket, Key):
        if Key not in self.files:
            raise ClientError({"Error": {"Code": "NoSuchKey"}}, "GetObject")
        return {"Body": io.BytesIO(self.files[Key].encode())}


def test_s3_reader_marks_crashed_and_unreadable_jobs_dead():
    from kiro_remote.aws import job_prefix

    prefix = job_prefix("dev", "job1")
    stale = f.S3Reader(FakeS3({prefix + "heartbeat": "100"}), "b", "dev", now=lambda: 100 + f.DEAD_SECONDS + 60)
    assert stale.read("job1").dead is True
    garbled = f.S3Reader(FakeS3({prefix + "exit_code": "oops"}), "b", "dev")
    result = garbled.read("job1")
    assert result.exit_code is None and result.dead is True
    fresh = f.S3Reader(FakeS3({prefix + "heartbeat": "100"}), "b", "dev", now=lambda: 160)
    assert fresh.read("job1") is None


# ---- (2) test jobs that never started


def test_unstarted_test_job_is_retried_without_a_fix_round():
    state = after_work()
    nxt = f.advance(state, {"test:a:0": f.JobResult(None, None, "", "refused"),
                            "test:b:0": f.JobResult("tb", 0, "KR_CHANGED_DONE")})
    assert nxt.phase == "test" and nxt.fix_rounds == 0
    assert [r.task for r in nxt.pending] == ["a"] and nxt.pending[0].key != "test:a:0"
    done = f.advance(nxt, {nxt.pending[0].key: f.JobResult("ta", 0, "KR_CHANGED_DONE")})
    assert done.phase == "review" and done.fix_rounds == 0


def test_start_retries_are_bounded_and_then_count_as_a_failure():
    state = after_work()
    for _ in range(f.MAX_START_RETRIES):
        state = f.advance(state, {r.key: f.JobResult(None, None, "", "refused") for r in state.pending})
        assert state.phase == "test" and state.fix_rounds == 0
    state = f.advance(state, {r.key: f.JobResult(None, None, "", "refused") for r in state.pending})
    assert state.phase == "fix" and state.fix_rounds == 1


# ---- (3) nonce


def test_nonce_is_in_every_prompt_and_markers_without_it_are_ignored():
    m = manifest(planner={"prompt": "p"})
    assert f"KR_PLAN_BEGIN_{NONCE}" in f.planner_prompt(m, NONCE)
    assert f"KR_REVIEW_DONE_{NONCE}" in f.review_prompt(m, "", NONCE)
    assert f"KR_FINDING_{NONCE} <task-id>" in f.review_prompt(m, "", NONCE)
    text = f.integrate_prompt(m, NONCE)
    assert f"KR_INTEGRATE_DONE_{NONCE}" in text and f"KR_INTEGRATE_CONFLICT_{NONCE}" in text
    assert f"KR_CHANGED_DONE_{NONCE}" in f.exec_test_command("agent/a", "t", check_files=True, nonce=NONCE)
    assert f.parse_plan("KR_PLAN_BEGIN\nx\nKR_PLAN_END", NONCE) is None
    assert f.parse_plan(f"KR_PLAN_BEGIN_{NONCE}\nx\nKR_PLAN_END_{NONCE}", NONCE) == "x"
    assert f.parse_review("KR_FINDING a: bad\nKR_REVIEW_DONE", NONCE) == (False, [])
    assert f.parse_review(f"KR_FINDING_{NONCE} a: bad\nKR_REVIEW_DONE_{NONCE}", NONCE) == (True, [("a", "bad")])
    assert f.malformed_findings("KR_FINDING a: bad", NONCE)  # a spoofed or un-nonced finding blocks, never passes
    assert f.changed_files("KR_CHANGED src/x\nKR_CHANGED_DONE", NONCE) is None
    log = f"KR_CHANGED_{NONCE} src/x\nKR_CHANGED_DONE_{NONCE}"
    assert f.changed_files(log, NONCE) == ["src/x"]


def test_spoofed_done_marker_cannot_pass_the_integration_step():
    state = f.new_state(manifest(), 30, nonce=NONCE)
    state = run_to(state, [lambda r: f.JobResult("w", 0, "")])
    state = f.advance(state, {r.key: f.JobResult("t", 0, f"KR_CHANGED_DONE_{NONCE}") for r in state.pending})
    state = f.advance(state, {"review:-:0": f.JobResult("r", 0, f"KR_REVIEW_DONE_{NONCE}")})
    assert state.phase == "integrate"
    assert f.advance(state, {"integrate:-:0": f.JobResult("i", 0, "KR_INTEGRATE_DONE")}).outcome == "integrate-failed"
    ok = f.advance(state, {"integrate:-:0": f.JobResult("i", 0, f"KR_INTEGRATE_DONE_{NONCE}")})
    assert ok.phase == "final-test"


def test_state_without_a_nonce_still_reads_plain_markers():
    assert f.FlowState.__dataclass_fields__["nonce"].default == ""
    assert f.parse_plan("KR_PLAN_BEGIN\nx\nKR_PLAN_END") == "x"


def test_run_flow_uses_a_random_nonce_per_flow():
    nonces = set()
    for _ in range(2):
        store = FakeS3Jobs()
        starter = FakeStarter(store)
        state = f.run_flow(manifest(), 8, starter, store, sleep=lambda s: None)
        assert state.outcome == "integrated" and len(state.nonce) == 16
        nonces.add(state.nonce)
    assert len(nonces) == 2


# ---- (4) and (5) finding text and marker matching


def test_finding_text_keeps_trailing_underscores_stars_and_spaces_but_loses_matching_decoration():
    assert f.parse_review("KR_FINDING a: rename foo_\n")[1] == [("a", "rename foo_")]
    assert f.parse_review("KR_FINDING a: glob src/*")[1] == [("a", "glob src/*")]
    assert f.parse_review("`KR_FINDING a: x.py: bad`")[1] == [("a", "x.py: bad")]
    assert f.parse_review("**KR_FINDING a: bad**")[1] == [("a", "bad")]


def test_markers_inside_prose_are_not_markers():
    assert f.parse_review("- Please print KR_REVIEW_DONE when finished")[0] is False
    assert f.parse_review("- KR_REVIEW_DONE is the last line")[0] is False
    assert f.parse_review("> KR_REVIEW_DONE")[0] is True
    assert f.parse_review("- said KR_FINDING a: bad") == (False, [])
    assert f._conflict("see KR_INTEGRATE_CONFLICT agent/b") == ""
    assert f._conflict("- KR_INTEGRATE_CONFLICT agent/b") == "KR_INTEGRATE_CONFLICT agent/b"


# ---- (6) Ctrl-C message


def test_ctrl_c_names_the_jobs_of_the_batch_in_flight(ctx, manifest_file, monkeypatch, capsys):  # noqa: F811
    remote, _ = prepare_command(ctx, monkeypatch)

    class Interrupted:
        def read(self, job_id):
            raise KeyboardInterrupt

    monkeypatch.setattr(f, "S3Reader", lambda *a: Interrupted())
    with pytest.raises(KeyboardInterrupt):
        f.cmd_flow(None, None, manifest_file, "o/r", 20, False)
    err = capsys.readouterr().err
    assert "job-plan:-:0"[-4:] in err and "may still be running" in err
    assert not remote.stopped
