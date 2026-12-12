"""kr wait --report: push branch, settle retry of a late output-final.log, escape sequences in the log."""

from __future__ import annotations

import datetime
import io

from botocore.exceptions import ClientError
from test_wait import J1, Clock, ctx_for, key

from kiro_remote import wait


def test_log_branch_ignores_fetch_blocks():
    lines = ["To x", "   abc..def  agent/foo -> agent/foo", "From y", "   1234..5678  main       -> upstream/main"]
    assert wait.log_branch(lines) == "agent/foo"
    assert wait.log_branch(["   abc..def  main -> main"]) == "-"
    assert wait.log_branch(["From y", "   1234..5678  main -> upstream/main", "see agent/bar"]) == "agent/bar"


class LateS3:
    """output-final.log is missing for the first `missing` reads; the exit code is `age` seconds old at clock t0."""

    def __init__(self, clock, log, missing, age=1.0):
        self.clock, self.log, self.missing, self.reads = clock, log, missing, 0
        self.modified = clock.t - age
        self.objects = {key(J1, "exit_code-live"): "0", key(J1, "result-live"): "{}"}  # a runtime that writes the log promptly

    def get_object(self, Bucket, Key):
        if Key.endswith("output-final.log"):
            self.reads += 1
            if self.reads <= self.missing:
                raise ClientError({"Error": {"Code": "NoSuchKey"}}, "GetObject")
            return {"Body": io.BytesIO(self.log.encode())}
        if Key not in self.objects:
            raise ClientError({"Error": {"Code": "NoSuchKey"}}, "GetObject")
        return {"Body": io.BytesIO(self.objects[Key].encode()),
                "LastModified": datetime.datetime.fromtimestamp(self.modified, datetime.timezone.utc)}


def test_report_waits_for_late_log(capsys):
    clock = Clock()
    s3 = LateS3(clock, "Summary\nLate but whole\nTo u\n * [new branch] HEAD -> agent/late\n", missing=2)
    code = wait.cmd_wait(ctx_for(s3, [J1]), ["aa11"], report=True, sleep=clock.sleep, clock=clock)
    out = capsys.readouterr().out
    assert code == 0 and s3.reads == 3
    assert out.count("== ") == 1 and "branch agent/late" in out and "Late but whole" in out
    assert "not found" not in out


def test_report_gives_up_when_exit_code_is_old(capsys):
    clock = Clock()
    s3 = LateS3(clock, "", missing=99, age=120)
    wait.cmd_wait(ctx_for(s3, [J1]), ["aa11"], report=True, sleep=clock.sleep, clock=clock)
    assert "output-final.log not found" in capsys.readouterr().out
    assert s3.reads == 1


def test_report_gives_up_after_cap_without_lastmodified(capsys):
    clock = Clock()
    s3 = LateS3(clock, "", missing=99)
    s3.objects = {key(J1, "result-live"): "{}"}  # no exit_code object to date: first-seen time decides
    ctx = ctx_for(s3, [J1])
    states, reported, seen = {J1: "finished:0"}, set(), {}
    for _ in range(80):
        wait._report_new(ctx, s3, "b", [J1], states, reported, 5, clock=clock, first_seen=seen)
        clock.sleep(1)
    assert reported == {J1} and 8 <= s3.reads <= 12  # settles for SETTLE_CAP_SECONDS (10 s), then reports
    assert "not found" in capsys.readouterr().out


def test_report_strips_escape_sequences_and_splits_on_newline_only(capsys):
    clock = Clock()
    log = "\x1b]0;title\x07\x1b[32mSummary\x1b[0m\nGreen \x1b[1;31mline\x1b[0m\x0cnext x\rbar\nTo u\n * [new branch] HEAD -> agent/x\n"
    s3 = LateS3(clock, log, missing=0)
    wait.cmd_wait(ctx_for(s3, [J1]), ["aa11"], report=True, sleep=clock.sleep, clock=clock)
    out = capsys.readouterr().out
    assert "\x1b" not in out and "\r" not in out and "\x0c" not in out
    assert "summary: Green line" in out and "branch agent/x" in out
    assert "   | Green linenext xbar" in out


def test_stopped_job_reports_at_once(capsys):
    clock = Clock()
    s3 = LateS3(clock, "", missing=99)
    wait._report_new(ctx_for(s3, [J1]), s3, "b", [J1], {J1: "stopped"}, set(), 5, clock=clock)
    assert "exit stopped" in capsys.readouterr().out and s3.reads == 1
