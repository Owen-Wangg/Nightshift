"""r4-image: build phase lines, URI spelling in the upgrade wait, poll schedule, image build config."""
from __future__ import annotations

from pathlib import Path

from kiro_remote import provisioning

ARN = "arn:aws:bedrock-agentcore:ca-central-1:1:runtime/kr_runtime-abc123"
IMAGE = "123.dkr.ecr.ca-central-1.amazonaws.com/kr-agent:build-9"
ROOT = Path(__file__).resolve().parents[2]


class Control:
    def __init__(self, replies):
        self.replies, self.calls = replies, 0

    def get_agent_runtime(self, agentRuntimeId):
        reply = self.replies[min(self.calls, len(self.replies) - 1)]
        self.calls += 1
        status, uri, updated = reply
        return {"status": status, "lastUpdatedAt": updated,
                "agentRuntimeArtifact": {"containerConfiguration": {"containerUri": uri}}}


class Session:
    def __init__(self, control):
        self.control = control

    def client(self, name):
        return self.control


def test_image_ref_ignores_registry_host():
    ref = provisioning._image_ref
    assert ref(IMAGE) == ref("999.dkr.ecr.us-east-1.amazonaws.com/kr-agent:build-9")
    assert ref(IMAGE) != ref(IMAGE.replace("build-9", "build-8"))
    assert ref("host:5000/a/b:t") == ("a/b", "t")
    assert ref("1.dkr.ecr.r.amazonaws.com/kr-agent@sha256:abc") == ("kr-agent", "")


def test_wait_accepts_same_repo_and_tag_on_another_registry_host():
    other = "999.dkr.ecr.us-east-1.amazonaws.com/kr-agent:build-9"
    control = Control([("READY", other, 1)])
    assert provisioning._wait_runtime_image(Session(control), ARN, IMAGE, lambda s: None) is True
    assert control.calls == 1


def test_wait_accepts_ready_digest_uri_after_20_seconds_when_updated():
    digest = "123.dkr.ecr.ca-central-1.amazonaws.com/kr-agent@sha256:" + "a" * 64
    sleeps: list[float] = []
    replies = [("UPDATING", "old:build-4", 1)] + [("READY", digest, 2)] * 40
    control = Control(replies)
    assert provisioning._wait_runtime_image(Session(control), ARN, IMAGE, sleeps.append) is True
    assert sum(sleeps) <= 22 and control.calls < provisioning.RUNTIME_READY_POLLS


def test_wait_does_not_accept_ready_digest_uri_that_never_changed():
    digest = "r/kr-agent@sha256:" + "a" * 64
    control = Control([("READY", digest, 1)])
    assert provisioning._wait_runtime_image(Session(control), ARN, IMAGE, lambda s: None) is False
    assert control.calls == provisioning.RUNTIME_READY_POLLS


def test_poll_interval_is_5_seconds_after_30():
    assert [provisioning.poll_interval(t) for t in (0, 29, 30, 60, 900)] == [2, 2, 5, 5, 5]


def test_phase_lines_print_seconds_and_skip_completed():
    build = {"phases": [{"phaseType": "SUBMITTED", "durationInSeconds": 0},
                        {"phaseType": "BUILD", "durationInSeconds": 181.4},
                        {"phaseType": "COMPLETED"}, {"phaseType": "QUEUED"}]}
    assert provisioning._phase_lines(build) == ["  SUBMITTED: 0 s", "  BUILD: 181 s"]
    assert provisioning._phase_lines({}) == []


def test_template_and_dockerfile_use_layer_cache_buildkit_and_parallel_sync():
    yaml = (ROOT / "kr/src/kiro_remote/templates/base.yaml").read_text(encoding="utf-8")
    assert "LOCAL_DOCKER_LAYER_CACHE" in yaml and "DOCKER_BUILDKIT=1 docker build" in yaml
    docker = (ROOT / "kiro/Dockerfile").read_text(encoding="utf-8")
    assert 'UV_PROJECT_ENVIRONMENT="/tmp/kr-venv-$py"' in docker
    assert 'wait "$pid"' in docker
