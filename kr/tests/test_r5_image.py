"""r5 image: no warm-up venvs left in the image, steering rules for speed."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOCKERFILE = (ROOT / "kiro" / "Dockerfile").read_text(encoding="utf-8")
AGENT = (ROOT / "kiro" / "steering" / "agent.md").read_text(encoding="utf-8")


def test_warmup_venvs_are_removed_in_the_same_layer():
    line = next(x for x in DOCKERFILE.splitlines() if "rm -rf /tmp/kr-lock" in x)
    assert "/tmp/kr-venv-" in line
    # Same RUN as the sync, so the venvs never reach a layer.
    assert DOCKERFILE.index("uv sync --locked") < DOCKERFILE.index(line)
    assert "RUN playwright-cli" not in DOCKERFILE[DOCKERFILE.index("uv sync --locked"):DOCKERFILE.index(line)]


def test_nothing_reads_the_warmup_venvs_at_runtime():
    for p in (ROOT / "kiro").rglob("*"):
        if p.is_file() and p.name != "Dockerfile" and p.stat().st_size < 1_000_000:
            try:
                text = p.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            assert "/tmp/kr-venv-3" not in text, p


def test_steering_speed_additions():
    assert "no `$var` in a write target" in AGENT
    assert "docs/changes/<slug>.md" in AGENT and "### " in AGENT
    assert "ruff first" in AGENT and "`tools/check.sh` once" in AGENT
    assert "`-n0` for 1 to 3 test files" in AGENT and "`-n 4`" in AGENT


def test_steering_keeps_safety_rules_and_stays_small():
    for s in ("NEVER push to `main`, `master` or `develop`", "Never force push", "## Guard layer"):
        assert s in AGENT
    assert len(AGENT.encode("utf-8")) < 16000
