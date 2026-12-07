"""Windows editors and clones: BOMs in kr's JSON files, CRLF in the image source, explicit encodings."""

from __future__ import annotations

import json
import pathlib
import zipfile

from kiro_remote import config, provisioning


def _cfg() -> dict:
    return {"profile": None, "region": "ca-central-1", "prefix": "p", "developer": "d", "github_user": "g",
            "bucket": "b", "runtime_arn": "arn", "stack": "s"}


def test_config_with_bom_loads(tmp_path, monkeypatch):
    """Notepad and PowerShell 5.1 (Set-Content -Encoding UTF8) save JSON with a BOM."""
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path))
    (tmp_path / "config.json").write_bytes(b"\xef\xbb\xbf" + json.dumps(_cfg()).encode())
    assert config.Config.load().developer == "d"


def test_state_with_bom_is_kept_not_set_aside(tmp_path, monkeypatch):
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path))
    path = tmp_path / "state.json"
    path.write_bytes(b"\xef\xbb\xbf" + json.dumps({"session": "kr-abc", "jobs": []}).encode())
    state = config.State.load()
    assert state.session == "kr-abc"
    assert path.exists() and not path.with_suffix(".json.bad").exists()


def _source(tmp_path):
    src = tmp_path / "kiro"
    src.mkdir()
    (src / "Dockerfile").write_bytes(b"FROM x\r\n")
    (src / "run.sh").write_bytes(b"#!/bin/bash\r\necho hi\r\n")
    (src / "steering").mkdir()
    (src / "steering" / "a.md").write_bytes(b"one\r\ntwo\r\n")
    return src


def test_image_zip_uses_lf_line_endings(tmp_path):
    src = _source(tmp_path)
    out = tmp_path / "x.zip"
    provisioning._zip_image_source(src, out)
    with zipfile.ZipFile(out) as z:
        assert z.read("run.sh") == b"#!/bin/bash\necho hi\n"
        assert z.read("steering/a.md") == b"one\ntwo\n"


def test_steering_hash_ignores_crlf(tmp_path):
    crlf = _source(tmp_path)
    lf = tmp_path / "lf"
    (lf / "steering").mkdir(parents=True)
    (lf / "Dockerfile").write_bytes(b"FROM x\n")
    (lf / "steering" / "a.md").write_bytes(b"one\ntwo\n")
    assert provisioning.steering_hashes(crlf) == provisioning.steering_hashes(lf)


def test_template_read_is_utf8_whatever_the_locale(monkeypatch):
    seen = {}
    real = pathlib.Path.read_text

    def spy(self, encoding=None, errors=None):
        seen["encoding"] = encoding
        return real(self, encoding=encoding, errors=errors)
    monkeypatch.setattr(pathlib.Path, "read_text", spy)
    name = next(p.name for p in provisioning.resources.files("kiro_remote").joinpath("templates").iterdir())
    provisioning._template(name)
    assert seen.get("encoding") == "utf-8"
