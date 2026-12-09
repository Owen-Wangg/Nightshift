"""Follow-ups: pip constraints for the image, malformed session ids in `kr stop`, shared say()."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import test_commands as tc
from botocore.exceptions import ClientError, EndpointConnectionError, ParamValidationError
from test_commands import use_remote
from test_cost_controls import remotes, tracked

from kiro_remote import commands, output, provisioning
from kiro_remote import sessions as sess
from kiro_remote.config import State

ctx = tc.ctx  # fixtures shared with test_commands.py

KIRO = Path(__file__).resolve().parents[2] / "kiro"
DOCKERFILE = (KIRO / "Dockerfile").read_text(encoding="utf-8")
BAD = "sess-short"  # fewer than 33 characters: AWS rejects it
GOOD = "sess-aaaaaa111111aaaaaa111111aaaaaa111111"


# ------------------------------------------------------------------ pip constraints


def _pins(text: str) -> dict[str, str]:
    return dict(re.findall(r"^([A-Za-z0-9_.-]+)==(\S+)$", text, re.MULTILINE))


def test_dockerfile_boto3_and_awscurl_pins_match_the_constraints_file():
    constraints = _pins((KIRO / "pip-constraints.txt").read_text(encoding="utf-8"))
    args = dict(re.findall(r"^ARG (SYSTEM_BOTO3_VERSION|AWSCURL_VERSION)=(\S+)$", DOCKERFILE, re.MULTILINE))
    assert set(args) == {"SYSTEM_BOTO3_VERSION", "AWSCURL_VERSION"}
    assert constraints["boto3"] == args["SYSTEM_BOTO3_VERSION"]
    assert constraints["awscurl"] == args["AWSCURL_VERSION"]
    # Every package the installs pull in is pinned too, not just the two top-level ones.
    assert {"botocore", "s3transfer", "urllib3", "requests"} <= set(constraints)


def test_dockerfile_installs_with_the_constraints_file_and_removes_it():
    installs = re.findall(r"pip3? install --quiet[^\n]*", DOCKERFILE)
    assert len(installs) == 2
    # Only the clean /opt/kr venv can take the constraints: in the system site-packages pip
    # cannot replace packages that awscli-2's RPM installed (awscrt), so the image build fails.
    assert ["--constraint /tmp/pip-constraints.txt" in line for line in installs] == [False, True]
    assert "COPY --chown=root:root --chmod=0644 pip-constraints.txt /tmp/pip-constraints.txt" in DOCKERFILE
    assert "rm -f /tmp/pip-constraints.txt" in DOCKERFILE


def test_constraints_file_is_in_the_image_zip_and_the_build_context():
    assert "pip-constraints.txt" in provisioning._IMAGE_INCLUDE
    assert "!pip-constraints.txt" in (KIRO / ".dockerignore").read_text().splitlines()
    names = {rel for _, rel in provisioning._image_files(KIRO)}
    assert "pip-constraints.txt" in names


# ------------------------------------------------------------------ kr stop and malformed ids


def _validation_errors():
    return [ParamValidationError(report="Invalid length for parameter runtimeSessionId"),
            ClientError({"Error": {"Code": "ValidationException", "Message": "bad id"}}, "StopRuntimeSession")]


@pytest.mark.parametrize("error", _validation_errors())
def test_stop_removes_a_malformed_session_that_aws_rejects(ctx, monkeypatch, capsys, error):
    ctx.state.touch_session(BAD)
    ctx.state.save()
    remote = use_remote(ctx, monkeypatch, tc.FakeRemote(BAD))
    remote.stop = lambda: (_ for _ in ()).throw(error)
    assert commands.cmd_stop(ctx, None) == 0
    err = capsys.readouterr().err
    assert "not valid" in err and "Removed it from local state" in err and "still listed" not in err
    state = State.load()
    assert state.session is None and state.sessions == []


def test_stop_keeps_a_malformed_session_on_a_non_validation_error(ctx, monkeypatch, capsys):
    ctx.state.touch_session(BAD)
    ctx.state.save()
    remote = use_remote(ctx, monkeypatch, tc.FakeRemote(BAD))
    for error in (EndpointConnectionError(endpoint_url="x"),
                  ClientError({"Error": {"Code": "AccessDeniedException", "Message": "no"}}, "StopRuntimeSession")):
        remote.stop = lambda error=error: (_ for _ in ()).throw(error)
        assert commands.cmd_stop(ctx, None) == 1
        assert "still listed" in capsys.readouterr().err
        assert [r.id for r in State.load().sessions] == [BAD]


def test_stop_keeps_a_well_formed_session_on_a_validation_error(ctx, monkeypatch, capsys):
    ctx.state.touch_session(GOOD)
    ctx.state.save()
    remote = use_remote(ctx, monkeypatch, tc.FakeRemote(GOOD))
    remote.stop = lambda: (_ for _ in ()).throw(ParamValidationError(report="something else"))
    assert commands.cmd_stop(ctx, None) == 1
    assert "still listed" in capsys.readouterr().err
    assert [r.id for r in State.load().sessions] == [GOOD]


@pytest.mark.parametrize("error", _validation_errors())
def test_stop_all_removes_malformed_sessions_and_stops_the_rest(ctx, monkeypatch, capsys, error):
    tracked(ctx, BAD, GOOD)
    assert State.load().malformed_sessions() == [BAD]
    made = remotes(ctx, monkeypatch, **{BAD: error})
    assert commands.cmd_stop(ctx, None, all_sessions=True) == 0
    assert made[GOOD].stopped
    err = capsys.readouterr().err
    assert "not a valid session ID" in err and "removed it from local state" in err and "FAILED" not in err
    state = State.load()
    assert state.sessions == [] and BAD in state.stopped


def test_stop_all_still_fails_for_a_malformed_session_with_a_network_error(ctx, monkeypatch, capsys):
    tracked(ctx, BAD)
    remotes(ctx, monkeypatch, **{BAD: EndpointConnectionError(endpoint_url="x")})
    assert commands.cmd_stop(ctx, None, all_sessions=True) == 1
    assert "FAILED to stop" in capsys.readouterr().err
    assert [r.id for r in State.load().sessions] == [BAD]


def test_rejected_session_id_needs_both_a_validation_error_and_a_malformed_id():
    validation = ParamValidationError(report="x")
    assert sess.rejected_session_id(validation, BAD)
    assert not sess.rejected_session_id(validation, GOOD)
    assert not sess.rejected_session_id(RuntimeError("x"), BAD)


# ------------------------------------------------------------------ shared say()


def test_commands_and_provisioning_use_the_shared_say():
    assert commands.say is output.say and provisioning.say is output.say


def test_lock_files_of_this_commit_go_into_the_zip_and_the_build_fails_without_them(tmp_path):
    import zipfile

    repo = tmp_path / "repo"
    (repo / "kiro" / "kr-lock").mkdir(parents=True)
    (repo / "kr").mkdir()
    (repo / "kiro" / "Dockerfile").write_text("x")
    (repo / "kiro" / "kr-lock" / "uv.lock").write_text("stale")
    (repo / "kr" / "pyproject.toml").write_text("[project]\n")
    (repo / "kr" / "uv.lock").write_text("fresh")
    out = tmp_path / "o.zip"
    provisioning._zip_image_source(repo / "kiro", out)
    archive = zipfile.ZipFile(out)
    assert sorted(archive.namelist()) == ["Dockerfile", "kr-lock/pyproject.toml", "kr-lock/uv.lock"]
    assert archive.read("kr-lock/uv.lock") == b"fresh"
    assert "!kr-lock" in (KIRO / ".dockerignore").read_text().splitlines()
    assert "kiro/kr-lock/" in (KIRO.parent / ".gitignore").read_text().splitlines()
    warm = DOCKERFILE.split("ARG KR_LOCK_REQUIRED=1")[1].split("playwright-cli --version")[0]
    assert "exit 1" in warm and "uv sync --locked --python" in warm and "src/kiro_remote/__init__.py" in warm
    assert "raw.githubusercontent.com" not in DOCKERFILE and "KR_LOCK_REF" not in DOCKERFILE
