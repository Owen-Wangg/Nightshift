"""Speed fixes: batched branch deletion in kr ship, adaptive flow polling, full final-log fast path."""

from __future__ import annotations

import types

from kiro_remote import flow as f
from kiro_remote import ship
from kiro_remote.config import KrError


def fake(merged, push_fail_batch=False, calls=None):
    calls = [] if calls is None else calls

    def run(args, cwd=None, check=True):
        calls.append(list(args))
        rc, out = 0, ""
        if args[:2] == ["git", "ls-remote"]:
            out = "ref: refs/heads/main\tHEAD\n"
        elif args[:3] == ["git", "merge-base", "--is-ancestor"]:
            rc = 0 if args[3].rsplit("/", 2)[-2] + "/" + args[3].rsplit("/", 1)[-1] in merged or args[3].split("origin/")[-1] in merged else 1
        elif args[:2] == ["git", "push"]:
            names = args[args.index("--delete") + 1:]
            if push_fail_batch and len(names) > 1:
                rc, out = 1, "".join(f"!\t:refs/heads/{n}\t[remote rejected]\n" for n in names)
            else:
                out = "".join(f"-\t:refs/heads/{n}\t[deleted] (none)\n" for n in names)
        res = types.SimpleNamespace(returncode=rc, stdout=out, stderr="")
        if check and rc:
            raise KrError("failed")
        return res

    return run, calls


def names(calls, verb):
    return [c for c in calls if c[:2] == ["git", verb]]


def test_three_merged_branches_one_fetch_one_push(monkeypatch):
    br = ["agent/a", "agent/b", "agent/c"]
    run, calls = fake(set(br))
    monkeypatch.setattr(ship, "run", run)
    assert ship.delete_merged(".", "origin", br) == (br, [])
    assert names(calls, "fetch") == [["git", "fetch", "origin", *br]]
    pushes = names(calls, "push")
    assert len(pushes) == 1 and pushes[0][-4:] == ["--delete", *br]


def test_unmerged_kept_and_not_pushed(monkeypatch):
    run, calls = fake({"agent/a"})
    monkeypatch.setattr(ship, "run", run)
    deleted, kept = ship.delete_merged(".", "origin", ["agent/a", "agent/b", "main", "other/x"])
    assert (deleted, kept) == (["agent/a"], ["agent/b"])
    assert names(calls, "fetch") == [["git", "fetch", "origin", "agent/a", "agent/b"]]
    assert names(calls, "push")[0][-2:] == ["--delete", "agent/a"]


def test_nothing_to_delete_runs_no_fetch_or_push(monkeypatch):
    run, calls = fake(set())
    monkeypatch.setattr(ship, "run", run)
    assert ship.delete_merged(".", "origin", ["main"]) == ([], [])
    assert not names(calls, "fetch") and not names(calls, "push")


def test_batch_rejected_falls_back_to_one_push_per_branch(monkeypatch):
    br = ["agent/a", "agent/b", "agent/c"]
    run, calls = fake(set(br), push_fail_batch=True)
    monkeypatch.setattr(ship, "run", run)
    assert ship.delete_merged(".", "origin", br) == (br, [])
    pushes = names(calls, "push")
    assert len(pushes) == 4 and [p[-1] for p in pushes[1:]] == br


def test_flow_poll_interval_by_job_count():
    assert f.poll_seconds(0) == f.poll_seconds(4) == f.POLL_FEW_SECONDS == 2.0
    assert f.poll_seconds(5) == f.poll_seconds(40) == f.POLL_SECONDS == 4.0


def _wait(n, poll):
    sleeps, clock = [], {"t": 0.0}

    class Reader:
        def read(self, job_id):
            return f.JobResult(job_id, 0, "") if len(sleeps) >= 8 else None

    def sleep(s):
        sleeps.append(s)
        clock["t"] += s

    reqs = [types.SimpleNamespace(key=f"k{i}") for i in range(n)]
    started = {r.key: f.Started(f"j{i}", None) for i, r in enumerate(reqs)}
    f.wait_for_batch(reqs, started, Reader(), sleep, lambda: clock["t"], poll=poll, timeout=10_000)
    return sleeps


def test_wait_for_batch_uses_adaptive_cap():
    assert max(_wait(3, None)) == 2.0 and max(_wait(6, None)) == 4.0
    assert max(_wait(6, 10)) == 10  # an explicit poll still wins


def test_complete_final_log_needs_no_log_wait():
    class Body:
        def __init__(self, t): self.t = t
        def read(self): return self.t.encode()

    class S3:
        def get_object(self, Bucket, Key):
            if Key.endswith("/exit_code"):
                return {"Body": Body("0")}
            if Key.endswith("output-final.log"):
                return {"Body": Body("work done\n"), "Metadata": {}}
            from botocore.exceptions import ClientError
            raise ClientError({"Error": {"Code": "NoSuchKey"}}, "GetObject")

    r = f.S3Reader(S3(), "b", "dev")
    res = r.read("job1")
    assert res is not None and res.exit_code == 0
