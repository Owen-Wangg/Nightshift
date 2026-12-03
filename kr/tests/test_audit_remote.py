"""Regression tests for the remote/doctor audit."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from kiro_remote import doctor


def _with_offset(delta: timedelta, hours: int) -> str:
    when = (datetime.now(timezone.utc) + delta).astimezone(timezone(timedelta(hours=hours)))
    return when.strftime("%Y-%m-%d %H:%M:%S %z")


def test_days_until_reads_numeric_utc_offset():
    assert doctor._days_until(_with_offset(timedelta(days=3, hours=1), -7)) == 3


def test_days_until_applies_the_offset_instead_of_assuming_utc():
    # "now+1h" written in UTC-7 must be 0 days away; reading the clock digits as UTC would give -1.
    assert doctor._days_until(_with_offset(timedelta(hours=1), -7)) == 0


def test_wake_does_not_sleep_past_its_deadline(monkeypatch):
    import types

    from botocore.exceptions import ClientError

    from kiro_remote import remote as r

    busy = ClientError({"Error": {"Code": "ThrottlingException", "Message": "x"}}, "InvokeAgentRuntime")
    clock = [0.0]
    sleeps = []

    class FakeClient:
        def invoke_agent_runtime(self, **kwargs):
            raise busy

    monkeypatch.setattr(r.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(r.time, "sleep", lambda s: (sleeps.append(s), clock.__setitem__(0, clock[0] + s)))
    monkeypatch.setattr(r.random, "random", lambda: 0.99)
    monkeypatch.setattr(r, "WAKE_RETRY_SECONDS", 3)
    remote = r.Remote(types.SimpleNamespace(client=lambda *a, **k: FakeClient()), "arn:x", "sess")
    try:
        remote.wake()
    except ClientError:
        pass
    assert clock[0] <= 3
