"""Clear error messages: offline, expired login, bad keys, doctor advice."""
import time

import pytest
from botocore.config import Config
from botocore.exceptions import (
    ConnectTimeoutError,
    EndpointConnectionError,
    NoCredentialsError,
    SSOTokenLoadError,
    TokenRetrievalError,
    UnauthorizedSSOTokenError,
)

from kiro_remote import aws, doctor, provisioning


def test_offline_budget_is_short():
    cfg = aws.client_config()
    assert cfg.connect_timeout <= 5
    assert cfg.retries["total_max_attempts"] * cfg.connect_timeout <= 15  # offline: about 15 s at most
    assert cfg.read_timeout >= 60  # long calls are not shortened


@pytest.mark.parametrize("error", [
    EndpointConnectionError(endpoint_url="https://sts.ca-central-1.amazonaws.com"),
    ConnectTimeoutError(endpoint_url="https://sts.ca-central-1.amazonaws.com")])
def test_network_errors_say_aws_unreachable(error):
    hint = aws.login_hint(error, "dev")
    assert hint.startswith("AWS could not be reached") and "internet connection or VPN" in hint


def test_offline_fails_fast_with_one_line(monkeypatch, capsys):
    """A dead endpoint (reserved TEST-NET address, refused fast) fails within 15 s with no traceback."""
    from kiro_remote import cli

    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "x")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "y")
    session = aws.make_session(None, "ca-central-1")
    client = session.client("sts", endpoint_url="http://127.0.0.1:9", config=Config(connect_timeout=1))
    start = time.time()
    with pytest.raises(Exception) as caught:
        client.get_caller_identity()
    assert time.time() - start < 15
    hint = aws.login_hint(caught.value, None)
    assert hint and "AWS could not be reached" in hint and "Traceback" not in hint
    assert cli  # imported to make sure the module loads


@pytest.mark.parametrize("error", [TokenRetrievalError(provider="sso", error_msg="x"),
                                   SSOTokenLoadError(error_msg="x"),
                                   UnauthorizedSSOTokenError(), NoCredentialsError()])
def test_expired_login_names_profile_and_command(error):
    hint = aws.login_hint(error, "dev")
    assert "profile 'dev'" in hint and "aws sso login --profile dev" in hint


def test_expired_token_client_error():
    from botocore.exceptions import ClientError

    error = ClientError({"Error": {"Code": "ExpiredToken", "Message": "The security token expired"}}, "ListObjectsV2")
    assert "aws sso login --profile dev" in aws.login_hint(error, "dev")


def test_github_401_names_command(monkeypatch):
    import urllib.error

    def boom(*a, **k):
        raise urllib.error.HTTPError("u", 401, "no", {}, None)

    monkeypatch.setattr(provisioning.urllib.request, "urlopen", boom)
    with pytest.raises(provisioning.KrError) as caught:
        provisioning.check_github_token("t")
    assert "kr keys" in str(caught.value)


def _lines(fn):
    lines = []
    fn(lambda level, what, fix=None: lines.append((level, what, fix)))
    return lines


def test_doctor_kiro_key_missing_names_key_and_command():
    (level, what, fix), = _lines(lambda r: doctor._report_kiro_key(
        {"kiro_key": False, "kiro_key_error": "ResourceNotFoundException"}, ("kiro",), r))
    assert level == "FAIL" and "Kiro API key" in what and "ResourceNotFoundException" in what
    assert "kr keys" in fix


def test_doctor_failures_always_end_with_a_command(monkeypatch):
    seen = []
    monkeypatch.setattr(doctor, "_report", lambda level, what, fix=None, result=None: seen.append((level, what, fix)))
    doctor._check_results_read(type("S", (), {"client": lambda self, n: (_ for _ in ()).throw(
        RuntimeError("boom"))})(), type("C", (), {"developer": "d", "bucket": "b", "profile": "dev"})(), doctor._report)
    assert any("kr doctor" in (fix or "") for _, _, fix in seen)
