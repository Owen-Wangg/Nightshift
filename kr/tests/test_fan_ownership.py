"""kr fan: per-line [files: ...] ownership, overlap check and --allow-overlap."""
import pytest
import test_commands as tc
from test_commands import FakeRemote, fan_file, use_remote

from kiro_remote import commands as c
from kiro_remote.config import KrError

ctx = tc.ctx  # fixture shared with test_commands.py


def specs_of(remote):
    return [item["spec"] for item in remote.start_many_calls[0]]


def test_read_fan_lines_parses_role_and_files_and_keeps_plain_lines(tmp_path):
    path = fan_file(tmp_path, "qa: [files: tests/, docs/a.md] Run it\n[Files:src/x.py] Fix X\nPlain\n")
    assert c.read_fan_lines(path, 8) == [("qa", ("tests/", "docs/a.md"), "Run it"),
                                         (None, ("src/x.py",), "Fix X"), (None, (), "Plain")]
    assert c.read_fan_entries(path, 8) == [("qa", "Run it"), (None, "Fix X"), (None, "Plain")]


@pytest.mark.parametrize("line, message", [("[files: ] Fix", "lists no file"), ("[files: , ,] Fix", "lists no file"),
                                           ("[files: ../x] Fix", "relative to the repository"),
                                           ("[files: /etc/passwd] Fix", "relative to the repository"),
                                           ("[files: a.py]", "prompt is empty")])
def test_bad_files_tags_are_refused_with_the_line_number(tmp_path, line, message):
    with pytest.raises(KrError, match=rf"line 2: .*{message}"):
        c.read_fan_lines(fan_file(tmp_path, f"ok\n{line}\n"), 8)


def test_declared_files_add_a_sentence_and_plain_lines_are_unchanged(ctx, monkeypatch, tmp_path):
    remote = use_remote(ctx, monkeypatch, FakeRemote())
    assert c.cmd_fan(ctx, fan_file(tmp_path, "[files: src/a.py, docs/] Fix A\nFix B\n"), "o/r", None, None, False) == 0
    first, second = [s["prompt"] for s in specs_of(remote)]
    assert first.startswith("Fix A\n\n") and "only these paths: src/a.py, docs/" in first and "[files" not in first
    assert second == "Fix B"


def test_overlapping_lines_are_refused_before_anything_starts(ctx, monkeypatch, tmp_path):
    remote = use_remote(ctx, monkeypatch, FakeRemote())
    text = "[files: src/] A\n[files: docs/] B\n[files: src/a.py] C\nNo files\n"
    with pytest.raises(KrError) as error:
        c.cmd_fan(ctx, fan_file(tmp_path, text), "o/r", None, None, False)
    message = str(error.value)
    assert "line 1 and line 3: 'src/' overlaps 'src/a.py'" in message and "--allow-overlap" in message
    assert "line 2" not in message and "line 4" not in message
    assert remote.start_many_calls == [] and remote.woken == 0


def test_allow_overlap_starts_the_jobs(ctx, monkeypatch, tmp_path):
    remote = use_remote(ctx, monkeypatch, FakeRemote())
    text = "[files: src/] A\n[files: src/a.py] B\n"
    assert c.cmd_fan(ctx, fan_file(tmp_path, text), "o/r", None, None, False, allow_overlap=True) == 0
    assert len(specs_of(remote)) == 2


def test_disjoint_and_undeclared_lines_start_without_the_flag(ctx, monkeypatch, tmp_path):
    remote = use_remote(ctx, monkeypatch, FakeRemote())
    assert c.cmd_fan(ctx, fan_file(tmp_path, "[files: src/] A\n[files: docs/] B\nC\nD\n"), "o/r", None, None, False) == 0
    assert len(specs_of(remote)) == 4


def test_allow_overlap_flag_reaches_cmd_fan(monkeypatch):
    from kiro_remote import cli

    seen = {}
    monkeypatch.setattr(c, "Context", lambda *a: object())
    monkeypatch.setattr(c, "cmd_fan", lambda *a, **k: seen.update(k) or 0)
    assert cli.main(["fan", "p.txt", "--allow-overlap"]) == 0
    assert seen == {"allow_overlap": True}
