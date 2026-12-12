"""kr wait --report and kr fan --wait."""

from __future__ import annotations

from test_wait import J1, J2, Clock, FakeS3, ctx_for, key

from kiro_remote import cli, wait
from kiro_remote.aws import poll_delay

LOG = "Summary\nAdded retry to the uploader\nmore\nTo github.com:me/r.git\n * [new branch]      HEAD -> agent/retry-upload\ndone\n"


def test_poll_schedule_is_fast_then_capped_at_3():
    delays = [poll_delay(n, wait.POLL_SECONDS, wait.FIRST_POLL_SECONDS) for n in range(6)]
    assert delays == [0.5, 0.5, 1.0, 2.0, 3, 3]


def test_log_branch_and_summary():
    lines = LOG.splitlines()
    assert wait.log_branch(lines) == "agent/retry-upload"
    assert wait.log_summary(lines) == "Added retry to the uploader"
    assert wait.log_branch(["nothing"]) == "-"
    assert wait.log_summary(["", "first", "second"]) == "first"


def test_report_prints_once_per_job_with_tail(capsys):
    clock = Clock()
    s3 = FakeS3({key(J1, "exit_code-live"): "0", key(J1, "output-final.log"): LOG,
                 key(J2, "heartbeat-live"): str(int(clock.t))})

    def sleep(seconds):
        clock.sleep(seconds)
        s3.objects[key(J2, "exit_code-live")] = "2"

    code = wait.cmd_wait(ctx_for(s3), ["aa11", "bb22"], report=True, tail=2, sleep=sleep, clock=clock)
    out = capsys.readouterr().out
    assert code == 1
    assert out.count(f"== {J1}  exit 0  branch agent/retry-upload") == 1
    assert "summary: Added retry to the uploader" in out
    assert "| done" in out and "| more" not in out
    assert out.count(f"== {J2}  exit 2") == 1 and "output-final.log not found" in out


def test_no_report_by_default(capsys):
    s3 = FakeS3({key(J1, "exit_code-live"): "0", key(J1, "output-final.log"): LOG})
    assert wait.cmd_wait(ctx_for(s3), ["aa11"], sleep=lambda s: None, clock=Clock()) == 0
    assert "==" not in capsys.readouterr().out


def test_cli_flags_parse():
    parser = cli._parser()
    args = parser.parse_args(["wait", "aa11", "--report", "--tail", "5"])
    assert args.report and args.tail == 5
    args = parser.parse_args(["fan", "p.txt", "--wait", "--report"])
    assert args.wait and args.report and args.tail == 20


def test_fan_wait_conflicts_with_stop_when_done():
    import pytest

    from kiro_remote import commands
    from kiro_remote.config import KrError

    with pytest.raises(KrError, match="--wait and --stop-when-done"):
        commands.cmd_fan(None, "p.txt", None, None, None, False, wait=True, stop_when_done=True)
