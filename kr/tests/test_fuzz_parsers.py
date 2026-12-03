"""Hostile-input tests for the tar fallback extractor and the flow marker parsers."""

from __future__ import annotations

import io
import os
import sys
import tarfile
from pathlib import Path

import pytest
from test_durable_results import load_kr_remote  # noqa: F401  (fixture kr_remote)

from kiro_remote import commands as c
from kiro_remote.config import KrError


def _tar(tmp_path, members):
    path = tmp_path / "a.tar"
    with tarfile.open(path, "w") as tar:
        for name, kind, link in members:
            info = tarfile.TarInfo(name)
            if kind == "sym":
                info.type, info.linkname = tarfile.SYMTYPE, link
            elif kind == "hard":
                info.type, info.linkname = tarfile.LNKTYPE, link
            elif kind == "dir":
                info.type, info.mode = tarfile.DIRTYPE, 0o755
            else:
                data = b"x"
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
                continue
            tar.addfile(info)
    return path


def _escaped(dest):
    """Any entry under dest that resolves outside it."""
    root = dest.resolve()
    for p in dest.rglob("*"):
        try:
            r = p.resolve()
        except (RuntimeError, OSError):
            continue  # a symlink loop stays inside dest
        if r != root and root not in r.parents:
            return str(p)
    return None


CHAINS = [
    # a -> sub/.. looks like the root lexically; b -> a/.. then really leaves it
    [("sub", "dir", None), ("a", "sym", "sub/.."), ("b", "sym", "a/..")],
    [("sub", "dir", None), ("a", "sym", "sub/../sub"), ("b", "sym", "a/../..")],
    [("d", "dir", None), ("d/a", "sym", "."), ("b", "sym", "d/a/../..")],
    [("a", "sym", "."), ("b", "sym", "a/..")],
]


@pytest.mark.skipif(os.name != "posix", reason="symlinks")
@pytest.mark.parametrize("members", CHAINS)
def test_manual_extract_refuses_link_chains_that_leave_dest(tmp_path, members):
    archive = _tar(tmp_path, members)
    dest = tmp_path / "out"
    dest.mkdir()
    try:
        with tarfile.open(archive) as tar:
            c._safe_extract(tar, dest)
    except (KrError, OSError):
        pass
    assert _escaped(dest) is None


@pytest.mark.skipif(os.name != "posix", reason="symlinks")
def test_manual_extract_random_archives_never_escape(tmp_path):
    import random
    rng = random.Random(7)
    names = ["a", "b", "d", "d/a", "d/b", "a/x", "b/x", "d/a/x", "./a", "d/./b"]
    targets = [".", "..", "a", "d", "d/a", "a/..", "d/..", "b/../..", "d/a/..", "../a", "a/../d"]
    for n in range(300):
        members = []
        for _ in range(rng.randint(1, 6)):
            members.append((rng.choice(names), rng.choice(["file", "dir", "sym", "hard"]), rng.choice(targets)))
        archive = _tar(tmp_path, members)
        dest = tmp_path / f"out{n}"
        dest.mkdir()
        try:
            with tarfile.open(archive) as tar:
                c._safe_extract(tar, dest)
        except (KrError, OSError, tarfile.TarError, KeyError):
            pass
        assert _escaped(dest) is None, members


@pytest.mark.skipif(os.name != "posix", reason="symlinks")
@pytest.mark.parametrize("members", [
    [("h", "hard", "missing")],  # tarfile itself raises KeyError for this
    CHAINS[0],
])
@pytest.mark.parametrize("legacy", [False, True])
def test_fetch_turns_hostile_archives_into_a_kr_error(tmp_path, monkeypatch, members, legacy):
    from unittest.mock import MagicMock

    from test_commands import FakeRemote, legacy_tarfile

    from kiro_remote.config import Config
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path))
    Config(profile=None, region="ca-central-1", prefix="kr", developer="jane-doe", github_user="jane",
           bucket="bkt", runtime_arn="arn:x:runtime/rt-1", stack="kr-dev-jane-doe").save()
    boto = MagicMock()
    monkeypatch.setattr(c, "make_session", lambda *a: boto)
    ctx = c.Context()
    src = _tar(tmp_path, members)
    boto.client.return_value.download_file.side_effect = lambda b, k, target: Path(target).write_bytes(
        src.read_bytes())
    if legacy:
        legacy_tarfile(monkeypatch)
    dest = tmp_path / "dest"
    try:
        c._fetch(ctx, FakeRemote(json_replies=[{}]), "j20260101-000000-abcd", ["a"], dest)
    except KrError:
        pass  # refused cleanly; anything else (KeyError, RuntimeError) fails the test
    assert not dest.exists() or _escaped(dest) is None


# ------------------------------------------------------------------ office /log offset


@pytest.mark.parametrize("raw", ["", "-", "--1", "-2", "+1", "1.0", "1e3", "0x10", " 1", "1 ", "1\n", "\u0663",
                                 "-\u0663", "9" * 19, "-" + "9" * 19, "1_0", "NaN", "\x00", "%00", "1" * 5000])
def test_office_log_offset_is_an_integer_of_at_least_minus_one(raw):
    from types import SimpleNamespace

    from kiro_remote import office
    seen, errors = [], []
    fake = SimpleNamespace(
        server=SimpleNamespace(data=SimpleNamespace(log=lambda job, off: seen.append(off) or {})),
        _error=lambda status, message: errors.append(status), _json=lambda status, payload: None)
    office.Handler._log(fake, "j20260101-000000-abcdef", {"offset": [raw]})
    assert (seen == [] and len(errors) == 1) or (len(seen) == 1 and not errors and -1 <= seen[0] < 10**18)
    if raw.strip() != raw or not raw.isascii():
        assert errors, raw


# ------------------------------------------------------------------ kr-remote validate_spec / import-bundle


def _json_values():
    return [None, True, 0, -1, 10**30, 1.5, "", "x", "o/r", "https://github.com/o/r", "https://github.com/o/r\n",
            "-oProxyCommand=x", "ext::sh -c id", [], ["https://github.com/o/r"], [1], {}, {"slug": "o/r"}]


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="kr-remote runs on the Linux microVM")
def test_validate_spec_only_raises_job_errors_and_requires_what_the_run_needs(kr_remote):
    import itertools
    values = _json_values()
    for mode in ("run", "resume", "exec"):
        for repo, prompt, command, resume in itertools.product(values, ["", "p"], ["", "c"], [None, "x", "j1\n"]):
            spec = {"mode": mode, "repo": repo, "prompt": prompt, "command": command, "resume_job": resume}
            try:
                kr_remote.validate_spec(spec)
            except kr_remote.JobError:
                continue
            if mode == "run":  # an accepted run job must not fail later on a missing repo.upstream
                assert isinstance(repo, dict) and isinstance(repo.get("upstream"), str), spec


# ------------------------------------------------------------------ state.json and config.json


def _hostile_documents():
    import random
    rng = random.Random(11)
    job = {"id": "j20260101-000000-abcd", "session": "s" * 33, "mode": "run", "repo": "o/r", "summary": "s",
           "started": 1.0}
    fixed = [b"", b"\xef\xbb\xbf", b"\xef\xbb\xbf{}", b"\xff\xfe\x00", b"\xc3\x28", b"null", b"[]", b"1", b'"x"',
             b"{", b"[" * 100000, b'{"a":' * 100000, b'{"jobs":' + b"[" * 50000 + b"]" * 50000 + b"}",
             b'{"jobs": null}', b'{"jobs": {}}', b'{"jobs": [1, null, "x", []]}',
             b'{"session_used": 1e999, "jobs": []}', b'{"session_used": NaN}', b'{"session_used": -Infinity}',
             b'{"session_used": ' + b"9" * 5000 + b"}", b'{"session_used": true}', b'{"session": 5}',
             b'{"stopped": "abc", "sessions": "abc"}', b'{"sessions": [{"id": "a", "started": 1e999}]}',
             b'{"sessions": [{"id": "a", "started": "x", "last_used": [], "mode": {}}]}',
             b'{"sessions": [{"id": ["a"]}, {"id": "a"}, {"id": "a"}]}']
    import json
    for started in (1e308, float("inf"), float("nan"), -1, True, None, "1", 10**400, 2**70):
        fixed.append(json.dumps({"jobs": [dict(job, started=started)], "session_used": started}).encode())
    for _ in range(200):
        fixed.append(bytes(rng.randrange(256) for _ in range(rng.randint(0, 60))))
    return fixed


@pytest.mark.parametrize("raw", _hostile_documents())
def test_state_load_survives_any_file_content(tmp_path, monkeypatch, raw):
    from kiro_remote.config import State
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path))
    (tmp_path / "state.json").write_bytes(raw)
    state = State.load()
    assert isinstance(state.jobs, list)
    state.save()  # whatever was loaded must also be writable back
    State.load()


@pytest.mark.parametrize("raw", _hostile_documents())
def test_config_load_refuses_any_bad_file_with_a_kr_error(tmp_path, monkeypatch, raw):
    from kiro_remote.config import Config
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path))
    (tmp_path / "config.json").write_bytes(raw)
    try:
        Config.load()
    except KrError:
        pass


# ------------------------------------------------------------------ flow markers


def _noise(rng):
    parts = ["KR_PLAN_BEGIN", "KR_PLAN_END", "KR_FINDING", "KR_REVIEW_DONE", "KR_CHANGED", "KR_CHANGED_DONE",
             "KR_INTEGRATE_DONE", "KR_INTEGRATE_CONFLICT", "_", "abc", " ", "\t", "`", "**", "> ", "- ", ":", "t1",
             "\n", "\r", "\x1b[31m", "\u2028", "\x00", "é", "\\", '"', "<task-id>"]
    return "".join(rng.choice(parts) for _ in range(rng.randint(0, 25)))


def test_flow_parsers_never_crash_and_never_accept_unnonced_markers():
    import random

    from kiro_remote import flow
    rng = random.Random(3)
    nonce = "0123456789abcdef"
    for _ in range(2000):
        log = "\n".join(_noise(rng) for _ in range(rng.randint(0, 6)))
        for n in ("", nonce):
            flow.parse_plan(log, n)
            flow.parse_review(log, n)
            flow.malformed_findings(log, n)
            flow.changed_files(log, n)
            flow._conflict(log, n)
            flow.condense_log(log)
        # a log made only of plain (un-nonced) markers must prove nothing once the flow has a nonce
        plain = "\n".join(w for w in ("KR_PLAN_BEGIN", "plan", "KR_PLAN_END", "KR_REVIEW_DONE", "KR_INTEGRATE_DONE",
                                      "KR_CHANGED_DONE", "KR_CHANGED a.py", "KR_FINDING t1: x"))
        assert flow.parse_plan(plain, nonce) is None
        assert flow.parse_review(plain, nonce) == (False, [])
        assert flow.changed_files(plain, nonce) is None
        assert not flow._marker(plain, "KR_INTEGRATE_DONE", nonce)


# ------------------------------------------------------------------ identifiers with a trailing newline
# `$` matches before a final "\n", so re.match(r"^x$") accepted "x\n".


@pytest.mark.parametrize("value", ["j1\n", "agent/x\n", "main\n"])
def test_flow_branch_names_refuse_a_trailing_newline(value):
    from kiro_remote import flow
    for pattern in (flow._AGENT_BRANCH, flow._BASE_BRANCH):
        errors: list[str] = []
        if pattern.match(value) is None:
            continue
        assert flow._check_branch(value, errors, "x", pattern) is False


def test_flow_names_refuse_a_trailing_newline():
    from kiro_remote import flow
    assert flow._NAME.match("name\n") is None
    assert flow._TASK_ID.match("t1\n") is None


def test_extras_job_id_refuses_a_trailing_newline():
    from kiro_remote import extras
    assert extras.JOB_ID.match("j20260101-000000-abcd\n") is None


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="kr-remote runs on the Linux microVM")
@pytest.mark.parametrize("name,value", [
    ("JOB_ID_PATTERN", "j1\n"),
    ("GITHUB_HTTPS_URL", "https://github.com/o/r\n"),
    ("BUNDLE_REF_PATTERN", "refs/kr/x\n"),
    ("SLUG_PATTERN", "o/r\n"),
])
def test_kr_remote_patterns_refuse_a_trailing_newline(kr_remote, name, value):
    assert getattr(kr_remote, name).match(value) is None
    assert getattr(kr_remote, name).match(value.strip()) is not None
