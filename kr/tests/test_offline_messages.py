"""kr fails fast and plainly when offline, logged out, or not onboarded."""

import types

import pytest
from botocore.exceptions import (
    ClientError,
    ConnectTimeoutError,
    EndpointConnectionError,
    InvalidRegionError,
    NoCredentialsError,
    TokenRetrievalError,
)

from kiro_remote import aws
from kiro_remote import remote as r


def _wake_with(monkeypatch, error, retry_seconds=150):
    clock = [0.0]
    calls = []

    class FakeClient:
        def invoke_agent_runtime(self, **kwargs):
            calls.append(clock[0])
            clock[0] += 10  # each attempt spends its connect timeouts
            raise error

    monkeypatch.setattr(r.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(r.time, "sleep", lambda s: clock.__setitem__(0, clock[0] + s))
    monkeypatch.setattr(r, "WAKE_RETRY_SECONDS", retry_seconds)
    remote = r.Remote(types.SimpleNamespace(client=lambda *a, **k: FakeClient()), "arn:x", "sess")
    with pytest.raises(type(error)):
        remote.wake()
    return clock[0], calls


@pytest.mark.parametrize("error", [EndpointConnectionError(endpoint_url="https://x"),
                                   ConnectTimeoutError(endpoint_url="https://x")])
def test_wake_gives_up_quickly_when_offline(monkeypatch, error):
    elapsed, calls = _wake_with(monkeypatch, error)
    assert elapsed <= 35 and len(calls) <= 3


def test_wake_still_retries_throttling_for_the_full_window(monkeypatch):
    err = ClientError({"Error": {"Code": "ThrottlingException", "Message": "x"}}, "InvokeAgentRuntime")
    elapsed, calls = _wake_with(monkeypatch, err)
    assert elapsed > 100 and len(calls) > 5


def test_http_client_uses_a_short_connect_timeout():
    seen = {}
    boto = types.SimpleNamespace(client=lambda name, config: seen.update(cfg=config))
    r.Remote(boto, "arn:x", "sess")._http_client()
    assert seen["cfg"].connect_timeout <= 5
    assert aws.CLIENT_CONFIG.connect_timeout <= 5


def test_hints_one_line_per_case(monkeypatch):
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    cases = {
        "offline": (EndpointConnectionError(endpoint_url="https://x"), "offline"),
        "sso": (TokenRetrievalError(provider="sso", error_msg="expired"), "aws sso login --profile P"),
        "nocreds": (NoCredentialsError(), "aws sso login --profile P"),
        "region": (InvalidRegionError(region_name="bad region"), "region"),
        "runtime": (ClientError({"Error": {"Code": "ResourceNotFoundException",
                                           "Message": "Runtime arn:x not found"}}, "InvokeAgentRuntime"),
                    "kr onboard"),
        "stack": (ClientError({"Error": {"Code": "ValidationError",
                                         "Message": "Stack with id kr does not exist"}}, "DescribeStacks"),
                  "kr onboard"),
    }
    for name, (error, needle) in cases.items():
        hint = aws.login_hint(error, "P")
        assert hint and "\n" not in hint and "Traceback" not in hint, name
        assert needle in hint, name


def test_unrelated_not_found_gets_no_onboard_hint():
    err = ClientError({"Error": {"Code": "ResourceNotFoundException", "Message": "session gone"}}, "Stop")
    assert aws.login_hint(err, "P") is None


def test_run_offline_says_it_plainly_without_the_endpoint_url(monkeypatch):
    error = EndpointConnectionError(endpoint_url="http://127.0.0.1:1/runtimes/arn%3Aaws%2Frt/invocations")
    remote = r.Remote(types.SimpleNamespace(), "arn:x", "sess")
    monkeypatch.setattr(remote, "wake", lambda deadline=None: (_ for _ in ()).throw(error))
    with pytest.raises(r.KrError) as caught:
        remote.run("true")
    assert "offline" in str(caught.value) and "127.0.0.1" not in str(caught.value)


def test_wake_stops_at_the_deadline_it_is_given(monkeypatch):
    err = ClientError({"Error": {"Code": "ThrottlingException", "Message": "x"}}, "InvokeAgentRuntime")
    clock = [0.0]

    class Busy:
        def invoke_agent_runtime(self, **kwargs):
            raise err

    monkeypatch.setattr(r.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(r.time, "sleep", lambda s: clock.__setitem__(0, clock[0] + s))
    remote = r.Remote(types.SimpleNamespace(client=lambda *a, **k: Busy()), "arn:x", "sess")
    with pytest.raises(ClientError):
        remote.wake(30.0)
    assert clock[0] <= 30


def test_run_does_not_retry_the_connection_after_the_shared_budget_is_spent(monkeypatch):
    clock = [0.0]
    tries = []
    monkeypatch.setattr(r.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(r.time, "sleep", lambda s: clock.__setitem__(0, clock[0] + s))
    remote = r.Remote(types.SimpleNamespace(), "arn:x", "sess")
    monkeypatch.setattr(remote, "wake", lambda deadline=None: clock.__setitem__(0, r.WAKE_RETRY_SECONDS - 0.5))

    async def fail(script, flt):
        tries.append(clock[0])
        raise ConnectTimeoutError(endpoint_url="https://x")

    monkeypatch.setattr(remote, "_run_script", fail)
    with pytest.raises(r.KrError):
        remote.run("true")
    assert len(tries) == 1  # the wake used the budget, so no second WebSocket try
