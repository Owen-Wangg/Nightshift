"""Time-sensitive numbers in README and docs are pinned to the constants or templates they describe."""

import re
from pathlib import Path

import pytest
import yaml

from nightshift import commands, provisioning

ROOT = Path(__file__).resolve().parents[2]
TEMPLATES = ROOT / "kr" / "src" / "nightshift" / "templates"
# Current docs only: the changelog, change fragments and research notes record history.
DOCS = [ROOT / "README.md", *sorted((ROOT / "docs").glob("*.md"))]
DOCS = [p for p in DOCS if p.name != "changelog.md"]


class _Loader(yaml.SafeLoader):
    pass


# CloudFormation short tags (!Sub, !Ref, ...) are irrelevant here; read them as plain values.
_Loader.add_multi_constructor("!", lambda loader, suffix, node: None)


def _template(name: str) -> dict:
    return yaml.load((TEMPLATES / name).read_text(encoding="utf-8"), Loader=_Loader)


def _lines(pattern: str) -> list[tuple[str, str]]:
    return [(p.name, m.group(0)) for p in DOCS for m in re.finditer(pattern, p.read_text(encoding="utf-8"))]


# ---- vCPU and memory -------------------------------------------------------------------------------

def _sizes() -> set[tuple[int, int]]:
    """(vCPU, GB) of the default session and of its burst ceiling, from the template default."""
    mib = _template("developer.yaml")["Parameters"]["MemoryMiB"]["Default"]
    gb = mib // 1024
    return {(gb // 4, gb), (gb // 4 * 4, gb * 4)}  # 1 vCPU per 4 GB; bursts to 4x


def test_cli_memory_default_matches_template() -> None:
    template = _template("developer.yaml")["Parameters"]["MemoryMiB"]
    text = (ROOT / "kr" / "src" / "nightshift" / "cli.py").read_text(encoding="utf-8")
    assert f"default={template['Default']}, choices={template['AllowedValues']}" in text


def test_default_size_is_two_vcpu_eight_gb() -> None:
    assert _sizes() == {(2, 8), (8, 32)}


def test_docs_vcpu_and_memory_match_template() -> None:
    allowed = _sizes()
    found = _lines(r"\b\d+ vCPU (?:and|/) \d+ GB")
    assert found, "no vCPU/GB statement found; if the docs dropped it, delete this test"
    for doc, text in found:
        vcpu, gb = (int(n) for n in re.findall(r"\d+", text))
        assert (vcpu, gb) in allowed, f"{doc}: {text!r} does not match the template default {sorted(allowed)}"


# ---- spend cap -------------------------------------------------------------------------------------

def test_job_cap_constant_matches_template() -> None:
    assert commands.DEFAULT_JOB_MAX_USD == _template("developer.yaml")["Parameters"]["JobMaxUsd"]["Default"]


def test_docs_job_cap_matches_template() -> None:
    cap = _template("developer.yaml")["Parameters"]["JobMaxUsd"]["Default"]
    found = _lines(r"default (\d+) USD|(\d+) USD default")
    assert found
    for doc, text in found:
        assert int(re.search(r"\d+", text).group()) == cap, f"{doc}: {text!r} but JobMaxUsd defaults to {cap}"


# ---- Regions ---------------------------------------------------------------------------------------

def test_supported_regions_match_base_template() -> None:
    mapped = set(_template("base.yaml")["Mappings"]["AgentCoreAZs"])
    assert mapped == set(provisioning.SUPPORTED_REGIONS)


@pytest.mark.parametrize("name", ["README.md", "docs/getting-started.md", "docs/deployment-guide.md"])
def test_documented_region_lists_match_code(name: str) -> None:
    text = (ROOT / name).read_text(encoding="utf-8")
    # Only the sentence that holds the list: a later sentence may name an unsupported Region on purpose.
    lines = [re.split(r"(?<=`)\. ", ln[ln.index("Region"):])[0] for ln in text.splitlines() if "Region" in ln]
    lines = [ln for ln in lines if len(set(re.findall(r"`([a-z]{2}-[a-z]+-\d)`", ln))) >= 4]
    assert lines, f"{name} no longer lists the supported Regions; delete this case if intended"
    for ln in lines:
        assert set(re.findall(r"`([a-z]{2}-[a-z]+-\d)`", ln)) == set(provisioning.SUPPORTED_REGIONS), ln[:120]


# ---- cold start ------------------------------------------------------------------------------------

def test_cold_start_figure_is_one_number_everywhere() -> None:
    """The docs say "cold start ... about N s"; the shard message in code is the source."""
    code = (ROOT / "kr" / "src" / "nightshift" / "shard.py").read_text(encoding="utf-8")
    m = re.search(r"cold start takes about (\d+) s", code)
    assert m, "shard.py no longer states the cold start"
    expected = m.group(1)
    found = _lines(r"(?:cold start of|cold one \(|cold start) about \d+ s|about \d+ s\) only when none")
    assert found
    for doc, text in found:
        assert re.search(r"\d+", text).group() == expected, f"{doc}: {text!r} but shard.py says {expected} s"
    # "the 25 s cold start" form
    for doc, text in _lines(r"\bthe \d+ s cold start"):
        assert re.search(r"\d+", text).group() == expected, f"{doc}: {text!r}"
