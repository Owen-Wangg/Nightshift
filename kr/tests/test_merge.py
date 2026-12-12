"""Tests for kr merge: the pure helpers, the command builder and the merge script on real git repositories."""

from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import sys
import zlib
from pathlib import Path

import pytest

from kiro_remote import merge as m
from kiro_remote import merge_remote as mr
from kiro_remote.config import KrError

posix_only = pytest.mark.skipif(
    not sys.platform.startswith("linux") or shutil.which("bash") is None or shutil.which("git") is None,
    reason="needs bash and git on a POSIX system",
)

OPEN, CLOSE = "<" * 7, ">" * 7  # built at run time so this file itself holds no conflict marker


# ------------------------------------------------------------------ pure helpers


def test_glob_matching_selects_sorts_and_dedupes():
    heads = ["main", "agent/office-b", "agent/office-a", "agent/other", "agent/office-a2"]
    selected, unmatched = mr.match_branches(["agent/office-*"], heads)
    assert selected == ["agent/office-a", "agent/office-a2", "agent/office-b"] and unmatched == []
    selected, _ = mr.match_branches(["agent/other", "agent/office-?", "agent/other"], heads)
    assert selected == ["agent/other", "agent/office-a", "agent/office-b"]


def test_glob_matching_reports_empty_globs_and_keeps_exact_names():
    selected, unmatched = mr.match_branches(["agent/none-*", "agent/missing"], ["agent/a"])
    assert selected == ["agent/missing"] and unmatched == ["agent/none-*"]


def test_glob_matching_never_selects_excluded_branches():
    heads = ["main", "agent/a", "agent/integration-x"]
    selected, unmatched = mr.match_branches(["*", "agent/integration-*"], heads, exclude=("main", "agent/integration-x"))
    assert selected == ["agent/a"] and unmatched == ["agent/integration-*"]


def test_glob_is_case_sensitive():
    assert mr.match_branches(["agent/A*"], ["agent/abc"])[0] == []


def pair(a, b, files, auto=()):
    return {"a": a, "b": b, "files": list(files), "auto": list(auto)}


def test_order_puts_conflict_free_branches_first_and_the_worst_last():
    pairs = [pair("c", "d", ["x.py"]), pair("c", "e", ["y.py", "z.py"]), pair("d", "e", ["w.py"])]
    order = mr.order_branches(["e", "d", "c", "b", "a"], pairs)
    assert order[:2] == ["a", "b"]
    assert order[-1] == "e"  # in two pairs and three files
    assert sorted(order) == ["a", "b", "c", "d", "e"]


def test_order_ignores_input_order_and_union_only_conflicts_count_least():
    pairs = [pair("a", "b", ["docs/x.md"], auto=["docs/x.md"]), pair("b", "c", ["s.py"])]
    first = mr.order_branches(["a", "b", "c"], pairs)
    assert first == mr.order_branches(["c", "b", "a"], pairs) == ["a", "c", "b"]


def test_parse_merge_tree_reads_the_conflicted_file_section():
    out = "abc123\0src/a.py\0docs/b.md\0src/a.py\0\0Auto-merging x\0"
    assert mr.parse_merge_tree(out) == ["docs/b.md", "src/a.py"]
    assert mr.parse_merge_tree("abc123\0") == []


def test_policy_union_only_for_docs_markdown_and_changelogs():
    assert mr.union_ok("docs/guide.md") and mr.union_ok("docs/a/b.MD")
    assert mr.union_ok("CHANGELOG.md") and mr.union_ok("pkg/changelog") and mr.union_ok("HISTORY.rst")
    assert mr.union_ok("docs/changelog.md")
    assert not mr.union_ok("src/app.py") and not mr.union_ok("README.md") and not mr.union_ok("docs/data.json")
    assert not mr.union_ok("src/changelog_parser.py")


def test_fixture_paths():
    for path in ("tests/data/x.txt", "kr/tests/test_a.py", "src/test_x.py", "a/__fixtures__/b", "web/app.spec.ts"):
        assert mr.is_fixture(path), path
    for path in ("src/app.py", "docs/guide.md", "contest/a.py"):
        assert not mr.is_fixture(path), path


def diff_with(path, line):
    return f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n@@ -1 +1,2 @@\n x\n{line}\n"


def test_added_markers_flags_added_lines_outside_fixtures_only():
    assert mr.added_markers(diff_with("src/a.py", f"+{OPEN} HEAD")) == ["src/a.py"]
    assert mr.added_markers(diff_with("src/a.py", f"+{CLOSE} branch")) == ["src/a.py"]
    assert mr.added_markers(diff_with("tests/fixtures/a.txt", f"+{OPEN} HEAD")) == []
    assert mr.added_markers(diff_with("src/a.py", f" {OPEN} HEAD")) == []  # context line, not added
    assert mr.added_markers(diff_with("src/a.py", f"+{OPEN}{OPEN}x")) == []  # longer run: not a marker
    assert mr.added_markers(diff_with("src/a.py", "+++ b/looks-like-a-header")) == []
    assert mr.added_markers(diff_with("src/a.py", "+=======")) == []


def test_parse_result_takes_the_last_valid_line():
    log = ('noise\nKR_MERGE_RESULT {"status":"fake"}\r\ntests print KR_MERGE_RESULT not-json\n'
           'KR_MERGE_RESULT {"status":"ok","merged":["a"]}\n')
    assert mr.parse_result(log) == {"status": "ok", "merged": ["a"]}
    assert mr.parse_result("KR_MERGE_RESULT [1]\nnothing") is None
    assert mr.parse_result("") is None


def test_marker_gets_the_nonce():
    assert mr.marker("KR_INTEGRATE_DONE") == "KR_INTEGRATE_DONE"
    assert mr.marker("KR_INTEGRATE_DONE", "ab12") == "KR_INTEGRATE_DONE_ab12"


# ------------------------------------------------------------------ the kr side


def test_into_and_pattern_checks():
    assert m.check_into("agent/integration-x") and m.check_into("integration/x-1")
    for bad in ("main", "agent/x", "integration/", "integration/../x", "agent/integration-", "develop"):
        with pytest.raises(KrError):
            m.check_into(bad)
    assert m.check_into(m.default_into()).startswith("agent/integration-merge-")
    assert m.check_patterns(["agent/office-*", "agent/a"]) == ["agent/office-*", "agent/a"]
    for bad in ([], ["-rf"], ["a b"], ["a;b"], ["a/../b"], ["$(x)"]):
        with pytest.raises(KrError):
            m.check_patterns(bad)


def test_build_command_ships_the_script_and_quotes_every_argument():
    command = m.build_command("https://github.com/me/r.git", "main", "agent/integration-x", ["agent/a-*"],
                              test="npm test && echo 'ok'", push_partial=True)
    first, second = command.split("\n")[:2]
    assert first.startswith("# kr merge agent/integration-x") and second.startswith("python3 -c ")
    # the compressed payload is the script, byte for byte (LF endings)
    token = next(t for t in second.split(" ") if len(t) > 500)
    assert zlib.decompress(base64.b64decode(token)) == Path(mr.__file__).read_bytes().replace(b"\r\n", b"\n")
    assert "--push-partial" in second and "'npm test && echo '\"'\"'ok'\"'\"''" in second
    assert second.rstrip().endswith("-- 'agent/a-*'")


def test_integrate_command_uses_the_flow_markers_and_no_tests():
    command = m.integrate_command(["agent/a", "agent/b"], None, "agent/integration-x", "origin", "n0nce")
    assert "--flow --nonce n0nce" in command and "--test" not in command and "--base" not in command
    assert "-- agent/a agent/b" in command


def test_format_report_lists_every_branch_and_pair():
    result = {"into": "agent/integration-x", "head": "a" * 40, "pushed": False, "test_exit": None,
              "merged": ["agent/a"], "conflicted": [{"branch": "agent/c", "files": ["s.py"], "with": ["agent/b"]}],
              "refused": [{"branch": "agent/d", "files": ["t.py"]}],
              "skipped": [{"branch": "agent/e", "reason": "not found on the fork"}],
              "conflict_pairs": [pair("agent/b", "agent/c", ["s.py", "docs/x.md"], ["docs/x.md"])],
              "seconds": {"fetch": 1.5, "total": 3}}
    text = m.format_report(result)
    for needle in ("agent/a  merged", "agent/c  conflict  s.py (with agent/b)", "agent/d  refused", "conflict markers in t.py",
                   "agent/e  skipped", "not found on the fork", "agent/b <-> agent/c: s.py, docs/x.md (union-merged: docs/x.md)",
                   "(not pushed)", "Tests: not run", "fetch 1.5, total 3"):
        assert needle in text


def test_resolve_prompt_has_report_intent_and_push_instruction():
    result = {"into": "integration/x", "merged": ["agent/a"], "refused": [],
              "conflicted": [{"branch": "agent/c", "files": ["s.py"], "with": ["agent/b"]}],
              "conflict_pairs": [pair("agent/b", "agent/c", ["s.py"])]}
    text = m.resolve_prompt(result, "make test", {"agent/c": "Rename the parser"})
    assert "agent/c: s.py" in text and "Rename the parser" in text and "agent/b <-> agent/c" in text
    assert "make test" in text and "git push origin integration/x" in text and "Never push to main" in text


def test_exit_codes_are_new_and_distinct():
    codes = {m.EXIT_CONFLICTS, m.EXIT_REFUSED, m.EXIT_TESTS}
    assert codes == {7, 8, 9}
    assert codes.isdisjoint({0, 1, 2, 3, 4, 5, 6, 124, 130, 143})


# ------------------------------------------------------------------ the script on real repositories


def git(cwd, *args, check=True):
    env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull)
    done = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "core.autocrlf=false",
                           *args], cwd=cwd, capture_output=True, check=False, env=env)
    if check and done.returncode:
        raise AssertionError(done.stderr.decode())
    return done.stdout.decode().strip()


class Fork:
    """A bare 'fork', a seed clone that makes branches and a workspace clone the script runs in."""

    def __init__(self, tmp_path):
        self.bare = tmp_path / "fork.git"
        self.seed = tmp_path / "seed"
        self.work = tmp_path / "work"
        git(tmp_path, "init", "-q", "--bare", "-b", "main", str(self.bare))
        git(tmp_path, "clone", "-q", str(self.bare), str(self.seed))
        git(self.seed, "checkout", "-q", "-b", "main")
        self.write("README.md", b"hello\n")
        self.write("src/app.py", b"line1\nline2\nline3\n")
        self.write("docs/guide.md", b"# Guide\n")
        self.write("CHANGELOG.md", b"# Changelog\n")
        git(self.seed, "add", "-A")
        git(self.seed, "commit", "-q", "-m", "init")
        git(self.seed, "push", "-q", "origin", "main")
        git(tmp_path, "clone", "-q", str(self.bare), str(self.work))

    def write(self, path, data):
        target = self.seed / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)

    def branch(self, name, files, message=None):
        git(self.seed, "checkout", "-q", "-B", name, "origin/main")
        for path, data in files.items():
            self.write(path, data)
        git(self.seed, "add", "-A")
        git(self.seed, "commit", "-q", "-m", message or f"work on {name}")
        git(self.seed, "push", "-q", "origin", name)
        git(self.seed, "checkout", "-q", "main")

    def run(self, *branches, into="agent/integration-t", test=None, extra=(), env=None):
        args = [sys.executable, mr.__file__, "--remote", str(self.bare), "--base", "main", "--into", into, *extra]
        if test:
            args += ["--test", test]
        done = subprocess.run([*args, "--", *branches], cwd=self.work, capture_output=True, text=True,
                              encoding="utf-8", env=dict(os.environ, **(env or {})), check=False)
        return done.returncode, done.stdout + done.stderr, mr.parse_result(done.stdout)

    def heads(self):
        return {ref.split()[1][len("refs/heads/"):]: ref.split()[0]
                for ref in git(self.bare, "for-each-ref", "--format=%(objectname) %(refname)", "refs/heads").splitlines()}

    def show(self, branch, path):
        done = subprocess.run(["git", "-C", str(self.bare), "show", f"{branch}:{path}"], capture_output=True, check=True)
        return done.stdout


@pytest.fixture
def fork(tmp_path):
    return Fork(tmp_path)


@pytest.fixture(params=["merge-tree", "trial"])
def both_prechecks(request, monkeypatch):
    """Run a test once with git merge-tree and once with the trial-merge fallback of git older than 2.38."""
    if request.param == "trial":
        monkeypatch.setenv("KR_MERGE_NO_MERGE_TREE", "1")
    return request.param


@posix_only
def test_clean_merge_pushes_only_the_integration_branch(fork, both_prechecks):
    fork.branch("agent/a", {"a.txt": b"a\n"})
    fork.branch("agent/b", {"b.txt": b"b\n"})
    fork.branch("agent/c", {"c.txt": b"c\n"})
    main_before = fork.heads()["main"]
    code, out, result = fork.run("agent/*", test="test -f a.txt && test -f b.txt && test -f c.txt")
    assert code == 0, out
    assert result["status"] == "ok" and sorted(result["merged"]) == ["agent/a", "agent/b", "agent/c"]
    assert result["conflicted"] == [] and result["test_exit"] == 0 and result["pushed"] is True
    heads = fork.heads()
    assert heads["main"] == main_before and heads["agent/integration-t"] == result["head"]
    parents = git(fork.bare, "log", "--merges", "--format=%P", "agent/integration-t").splitlines()
    assert len(parents) == 3  # one --no-ff merge commit per branch
    assert set(result["seconds"]) >= {"fetch", "precheck", "merge", "test", "push", "total"}
    assert not [r for r in git(fork.work, "for-each-ref", "refs/kr-merge").splitlines()]
    assert git(fork.work, "worktree", "list").count("\n") == 0  # the throwaway worktrees are gone


@posix_only
def test_one_conflict_is_reported_with_files_and_nothing_is_pushed(fork, both_prechecks):
    fork.branch("agent/a", {"a.txt": b"a\n"})
    fork.branch("agent/b", {"src/app.py": b"line1\nB\nline3\n"})
    fork.branch("agent/c", {"src/app.py": b"line1\nC\nline3\n"})
    code, out, result = fork.run("agent/a", "agent/b", "agent/c", test="exit 5")
    assert code == 7, out
    assert result["status"] == "conflicts" and result["test_exit"] is None and result["pushed"] is False
    assert result["order"][0] == "agent/a"
    assert len(result["merged"]) == 2 and "agent/a" in result["merged"]
    (conflict,) = result["conflicted"]
    assert conflict["files"] == ["src/app.py"] and conflict["with"] == [
        n for n in ("agent/b", "agent/c") if n != conflict["branch"]]
    assert [(p["a"], p["b"], p["files"]) for p in result["conflict_pairs"]] == [("agent/b", "agent/c", ["src/app.py"])]
    assert "agent/integration-t" not in fork.heads()


@posix_only
def test_every_conflicting_pair_is_reported_in_one_go(fork):
    fork.branch("agent/a", {"src/app.py": b"A\nline2\nline3\n"})
    fork.branch("agent/b", {"src/app.py": b"B\nline2\nline3\n", "README.md": b"b\n"})
    fork.branch("agent/c", {"README.md": b"c\n"})
    fork.branch("agent/d", {"d.txt": b"d\n"})
    code, _, result = fork.run("agent/*")
    assert code == 7
    pairs = {(p["a"], p["b"]): p["files"] for p in result["conflict_pairs"]}
    assert pairs == {("agent/a", "agent/b"): ["src/app.py"], ("agent/b", "agent/c"): ["README.md"]}
    assert result["order"][-1] == "agent/b" and result["order"][0] == "agent/d"
    assert result["merged"] == ["agent/d", "agent/a", "agent/c"]
    assert [c["branch"] for c in result["conflicted"]] == ["agent/b"]
    assert result["conflicted"][0]["with"] == ["agent/a", "agent/c"]


@posix_only
def test_docs_and_changelog_conflicts_are_union_merged(fork, both_prechecks):
    fork.branch("agent/a", {"docs/guide.md": b"# Guide\nfrom a\n", "CHANGELOG.md": b"# Changelog\n- a\n"})
    fork.branch("agent/b", {"docs/guide.md": b"# Guide\nfrom b\n", "CHANGELOG.md": b"# Changelog\n- b\n"})
    code, out, result = fork.run("agent/a", "agent/b")
    assert code == 0, out
    assert sorted(result["merged"]) == ["agent/a", "agent/b"] and result["conflicted"] == []
    assert [p["auto"] for p in result["conflict_pairs"]] == [["CHANGELOG.md", "docs/guide.md"]]
    guide = fork.show("agent/integration-t", "docs/guide.md").decode()
    assert "from a" in guide and "from b" in guide and OPEN not in guide
    log = fork.show("agent/integration-t", "CHANGELOG.md").decode()
    assert "- a" in log and "- b" in log and OPEN not in log


@posix_only
def test_a_code_file_conflict_next_to_a_docs_conflict_stays_a_conflict(fork):
    fork.branch("agent/a", {"docs/guide.md": b"# Guide\na\n", "src/app.py": b"A\nline2\nline3\n"})
    fork.branch("agent/b", {"docs/guide.md": b"# Guide\nb\n", "src/app.py": b"B\nline2\nline3\n"})
    code, _, result = fork.run("agent/a", "agent/b")
    assert code == 7 and result["merged"] == ["agent/a"]
    assert result["conflicted"][0]["files"] == ["src/app.py"]
    assert result["conflicted"][0]["auto"] == ["docs/guide.md"]


@posix_only
def test_crlf_and_utf8_bytes_survive_and_no_bom_is_written(fork):
    crlf = "# Gu\u00efde\r\nline \u2713\r\n".encode()
    fork.branch("agent/a", {"win.txt": b"a\r\nb\r\n", "docs/guide.md": b"\xef\xbb\xbf# Guide\r\nfrom a \xe2\x9c\x93\r\n"})
    fork.branch("agent/b", {"docs/guide.md": b"# Guide\r\nfrom b \xc3\xa9\r\n", "uni.txt": crlf})
    code, out, _ = fork.run("agent/a", "agent/b")
    assert code == 0, out
    assert fork.show("agent/integration-t", "win.txt") == b"a\r\nb\r\n"
    assert fork.show("agent/integration-t", "uni.txt") == crlf
    guide = fork.show("agent/integration-t", "docs/guide.md")
    assert not guide.startswith(b"\xef\xbb\xbf") and b"\r\n" in guide
    assert guide.decode("utf-8").count("\n") == guide.count(b"\r\n")  # every line ending stayed CRLF
    assert "from a \u2713" in guide.decode() and "from b \u00e9" in guide.decode()


@posix_only
def test_a_branch_that_commits_conflict_markers_is_refused(fork, both_prechecks):
    fork.branch("agent/good", {"good.txt": b"ok\n"})
    fork.branch("agent/bad", {"src/oops.py": f"x = 1\n{OPEN} HEAD\ny\n{CLOSE} other\n".encode()})
    code, out, result = fork.run("agent/good", "agent/bad")
    assert code == 8, out
    assert result["status"] == "refused" and result["merged"] == ["agent/good"]
    assert result["refused"] == [{"branch": "agent/bad", "files": ["src/oops.py"]}]
    assert result["pushed"] is False and "agent/integration-t" not in fork.heads()


@posix_only
def test_markers_in_test_fixtures_are_allowed(fork):
    fork.branch("agent/a", {"kr/tests/fixtures/conflict.txt": f"{OPEN} HEAD\nx\n{CLOSE} b\n".encode()})
    code, out, result = fork.run("agent/a")
    assert code == 0, out
    assert result["merged"] == ["agent/a"] and result["pushed"] is True


@posix_only
def test_a_failure_before_a_pipe_still_blocks_the_push(fork):
    fork.branch("agent/a", {"a.txt": b"a\n"})
    code, _out, result = fork.run("agent/a", test="(exit 4) | cat")
    assert code == 9 and result["status"] == "tests-failed" and result["test_exit"] == 4 and result["pushed"] is False


@posix_only
def test_failing_tests_block_the_push(fork):
    fork.branch("agent/a", {"a.txt": b"a\n"})
    code, out, result = fork.run("agent/a", test="echo running-tests; exit 3")
    assert code == 9 and "running-tests" in out
    assert result["status"] == "tests-failed" and result["test_exit"] == 3 and result["pushed"] is False
    assert "agent/integration-t" not in fork.heads()


@posix_only
def test_without_a_test_command_the_branch_is_pushed_and_says_so(fork):
    fork.branch("agent/a", {"a.txt": b"a\n"})
    code, out, result = fork.run("agent/a")
    assert code == 0 and result["test_exit"] is None and "tests were not run" in out


@posix_only
def test_push_partial_pushes_the_clean_part_when_conflicts_remain(fork):
    fork.branch("agent/a", {"a.txt": b"a\n"})
    fork.branch("agent/b", {"src/app.py": b"B\nline2\nline3\n"})
    fork.branch("agent/c", {"src/app.py": b"C\nline2\nline3\n"})
    code, _, result = fork.run("agent/*", extra=["--push-partial"])
    assert code == 7 and result["pushed"] is True
    assert fork.heads()["agent/integration-t"] == result["head"]
    assert fork.heads()["main"] == git(fork.work, "rev-parse", "origin/main")


@posix_only
def test_refuses_main_and_an_existing_integration_branch(fork):
    fork.branch("agent/a", {"a.txt": b"a\n"})
    for into in ("main", "develop", "agent/x"):
        code, out, result = fork.run("agent/a", into=into)
        assert code == 2 and result["status"] == "error", out
    assert fork.run("agent/a")[0] == 0
    code, out, result = fork.run("agent/a")  # the branch exists now: never rewritten
    assert code == 2 and "already exists" in out


@posix_only
def test_missing_empty_and_already_merged_branches_are_skipped(fork):
    fork.branch("agent/a", {"a.txt": b"a\n"})
    git(fork.seed, "push", "-q", "origin", "origin/main:refs/heads/agent/old")
    code, out, result = fork.run("agent/a", "agent/old", "agent/zzz-*")
    assert code == 0, out
    assert result["merged"] == ["agent/a"]
    reasons = {s["branch"]: s["reason"] for s in result["skipped"]}
    assert reasons == {"agent/old": "already in main", "agent/zzz-*": "no branch matches this glob"}


@posix_only
def test_named_branch_missing_on_the_fork_fails_with_exit_2(fork):
    fork.branch("agent/a", {"a.txt": b"a\n"})
    code, _, result = fork.run("agent/a", "agent/ghost")
    assert code == 2 and result["status"] == "error" and "agent/ghost" in result["error"]
    assert result["pushed"] is False


@posix_only
def test_no_branch_to_merge_is_an_error(fork):
    code, _, result = fork.run("agent/nothing-*")
    assert code == 2 and result["status"] == "error" and "no branch to merge" in result["error"]


@posix_only
def test_flow_mode_prints_the_flow_markers_with_the_nonce(fork):
    fork.branch("agent/a", {"a.txt": b"a\n"})
    code, out, _ = fork.run("agent/a", extra=["--flow", "--nonce", "n123"])
    assert code == 0 and "\nKR_INTEGRATE_DONE_n123\n" in out
    fork.branch("agent/b", {"src/app.py": b"B\nline2\nline3\n"})
    fork.branch("agent/c", {"src/app.py": b"C\nline2\nline3\n"})
    code, out, _ = fork.run("agent/b", "agent/c", into="agent/integration-u", extra=["--flow", "--nonce", "n123"])
    assert code == 7 and "KR_INTEGRATE_DONE" not in out
    line = next(x for x in out.splitlines() if x.startswith("KR_INTEGRATE_CONFLICT_n123 "))
    assert line.split()[1] in ("agent/b", "agent/c")


@posix_only
def test_default_base_is_the_forks_default_branch(fork):
    fork.branch("agent/a", {"a.txt": b"a\n"})
    args = [sys.executable, mr.__file__, "--remote", str(fork.bare), "--into", "agent/integration-d", "agent/a"]
    done = subprocess.run(args, cwd=fork.work, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stdout + done.stderr
    assert mr.parse_result(done.stdout)["base"] == "main"


@posix_only
def test_the_shipped_command_runs_end_to_end(fork):
    """The exact string kr sends (compressed script, quoted arguments) works under bash."""
    fork.branch("agent/a", {"a.txt": b"a\n"})
    fork.branch("agent/b", {"b.txt": b"b\n"})
    command = m.build_command(str(fork.bare), "main", "agent/integration-s", ["agent/*"], test="test -f b.txt")
    done = subprocess.run(["bash", "-c", command], cwd=fork.work, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stdout + done.stderr
    result = m.parse_result(done.stdout)
    assert sorted(result["merged"]) == ["agent/a", "agent/b"] and result["pushed"]
    assert json.dumps(result)  # the line parses as plain JSON


# ------------------------------------------------------------------ kr flow uses the same script


def _flow_manifest():
    from kiro_remote import flow as f

    return f.validate_manifest({"name": "demo", "goal": "g", "tasks": [
        {"id": "a", "branch": "agent/a", "files": ["src/a/"], "prompt": "do a"},
        {"id": "b", "branch": "agent/b", "files": ["src/b/"], "prompt": "do b"}],
        "test": {"command": "make test"}, "reviewer": {"prompt": "review"}})


def test_flow_integrate_is_the_merge_script_by_default():
    from kiro_remote import flow as f

    request = f.integrate_request(_flow_manifest(), "https://github.com/jane/r.git", "ab12cd34ab12cd34")
    assert request.kind == "integrate" and request.prompt is None and request.base is None
    assert "--into agent/integration-demo" in request.command and "--flow --nonce ab12cd34ab12cd34" in request.command
    assert "--remote https://github.com/jane/r.git" in request.command and "-- agent/a agent/b" in request.command
    assert "--test" not in request.command and "--base" not in request.command  # the final-test job runs the tests


def test_flow_integrate_falls_back_to_the_agent_job_only_with_resolve():
    from kiro_remote import flow as f

    request = f.integrate_request(_flow_manifest(), "origin", "ab12cd34ab12cd34", resolve=True)
    assert request.command is None and "KR_INTEGRATE_CONFLICT_ab12cd34ab12cd34" in request.prompt
    state = f.new_state(_flow_manifest(), 8, resolve=True)
    assert state.resolve is True and f.new_state(_flow_manifest(), 8).resolve is False


@posix_only
def test_flow_integrate_contract_markers_come_from_the_script(fork):
    """The script prints exactly what flow.advance reads: DONE with the nonce, or CONFLICT with branch names."""
    from kiro_remote import flow as f

    fork.branch("agent/a", {"a.txt": b"a\n"})
    fork.branch("agent/b", {"src/app.py": b"B\nline2\nline3\n"})
    fork.branch("agent/c", {"src/app.py": b"C\nline2\nline3\n"})
    nonce = "0123456789abcdef"
    done = subprocess.run(["bash", "-c", m.integrate_command(["agent/a"], "main", "agent/integration-ok", str(fork.bare), nonce)],
                          cwd=fork.work, capture_output=True, text=True, check=False)
    assert done.returncode == 0 and f._marker(done.stdout, "KR_INTEGRATE_DONE", nonce)
    bad = subprocess.run(["bash", "-c", m.integrate_command(["agent/b", "agent/c"], "main", "agent/integration-bad",
                                                            str(fork.bare), nonce)],
                         cwd=fork.work, capture_output=True, text=True, check=False)
    assert bad.returncode == 7 and not f._marker(bad.stdout, "KR_INTEGRATE_DONE", nonce)
    assert f._conflict(bad.stdout, nonce).startswith(f"KR_INTEGRATE_CONFLICT_{nonce} agent/")
    assert "agent/integration-bad" not in fork.heads()


def test_flow_stops_as_integrate_failed_on_the_script_conflict_line():
    from kiro_remote import flow as f

    state = f.new_state(_flow_manifest(), 30, nonce="n1")
    state = f.advance(state, {r.key: f.JobResult("w", 0, "") for r in state.pending})
    state = f.advance(state, {r.key: f.JobResult("t", 0, "KR_CHANGED_DONE_n1") for r in state.pending})
    state = f.advance(state, {"review:-:0": f.JobResult("r", 0, "KR_REVIEW_DONE_n1")})
    assert state.phase == "integrate" and state.pending[0].command
    failed = f.advance(state, {"integrate:-:0": f.JobResult("i", 7, "KR_INTEGRATE_CONFLICT_n1 agent/b\nKR_MERGE_RESULT {}")})
    assert failed.outcome == "integrate-failed" and "KR_INTEGRATE_CONFLICT_n1 agent/b" in failed.unresolved[0]


# ------------------------------------------------------------------ the command


def test_cli_routes_merge_and_flow_resolve():
    from unittest.mock import patch

    from kiro_remote import cli, flow
    from kiro_remote import commands as c

    with patch.object(c, "Context", autospec=True) as ctx, patch.object(m, "cmd_merge", autospec=True, return_value=7) as h:
        assert cli.main(["merge", "agent/a*", "agent/b", "--base", "dev", "--into", "integration/x", "--test", "make t",
                         "--resolve", "--repo", "o/r", "--new-session"]) == 7
    h.assert_called_once_with(ctx.return_value, ["agent/a*", "agent/b"], "dev", "integration/x", "make t", True, "o/r", True)
    with patch.object(c, "Context", autospec=True), patch.object(m, "cmd_merge", autospec=True, return_value=0) as h:
        assert cli.main(["merge", "agent/a"]) == 0
    assert h.call_args.args[2:] == ("main", None, None, False, None, False)
    with patch.object(flow, "cmd_flow", autospec=True, return_value=0) as h:
        assert cli.main(["flow", "m.yaml", "--resolve"]) == 0
    assert h.call_args.kwargs == {"resolve": True}


class _Remote:
    session_id = "s-1234567890"


def _fake_job(monkeypatch, log, state="7", resolve_calls=None):
    from kiro_remote import commands as c
    from kiro_remote.gitlocal import RepoSpec

    ctx = type("Ctx", (), {})()
    ctx.state = type("S", (), {"touch_session": lambda self, s: None, "save": lambda self: None})()
    ctx.work_session = lambda new, mode="run": _Remote()
    started = {}
    monkeypatch.setattr(c, "resolve_repo", lambda ctx, arg: RepoSpec("o/r", "https://github.com/o/r.git",
                                                                      "https://github.com/me/r.git"))
    monkeypatch.setattr(c, "_exec_repo", lambda ctx, root: {"slug": "o/r", "upstream": None, "remotes": []})
    monkeypatch.setattr(c, "_import_changes", lambda *a, **k: None)
    monkeypatch.setattr(c, "_clean_commit", lambda root, history, find: (None, find()))
    monkeypatch.setattr(c, "_start_recorded", lambda ctx, remote, job, mode, repo, summary, spec: started.update(spec=spec, summary=summary))
    monkeypatch.setattr("kiro_remote.gitlocal.repo_root", lambda: Path("."))

    def follow(remote, job_id, reader=None):
        import sys as _sys

        _sys.stdout.write(log)
        return state

    monkeypatch.setattr(c, "follow", follow)
    monkeypatch.setattr(c, "_run_job", lambda *a, **k: (resolve_calls.append(a) or (0, "job")) if resolve_calls is not None else (_ for _ in ()).throw(AssertionError("agent started")))
    monkeypatch.setattr(m, "branch_intents", lambda *a: {"agent/c": "Rename the parser"})
    return ctx, started


RESULT = {"status": "conflicts", "into": "agent/integration-x", "merged": ["agent/a"], "pushed": False,
          "conflicted": [{"branch": "agent/c", "files": ["s.py"], "with": ["agent/b"]}], "refused": [], "skipped": [],
          "conflict_pairs": [], "test_exit": None, "head": "f" * 40, "seconds": {"total": 1}}


def test_cmd_merge_prints_the_report_and_returns_the_job_exit_code(monkeypatch, capsys):
    ctx, started = _fake_job(monkeypatch, "KR_MERGE_RESULT " + json.dumps(RESULT) + "\n")
    assert m.cmd_merge(ctx, ["agent/*"], "main", "agent/integration-x", "make t", False, None) == 7
    captured = capsys.readouterr()
    assert "agent/c  conflict" in captured.out and "--resolve" in captured.err
    spec = started["spec"]
    assert spec["mode"] == "exec" and "--remote https://github.com/me/r.git" in spec["command"]
    assert "--push-partial" not in spec["command"] and "--test 'make t'" in spec["command"]


def test_cmd_merge_sends_the_fork_and_upstream_urls_in_the_allow_list(monkeypatch):
    ctx, started = _fake_job(monkeypatch, "KR_MERGE_RESULT " + json.dumps(RESULT) + "\n")
    m.cmd_merge(ctx, ["agent/*"], "main", "agent/integration-x", None, False, "o/r")
    assert started["spec"]["repo"]["remotes"] == ["https://github.com/me/r.git", "https://github.com/o/r.git"]


def test_cmd_merge_exposes_the_result_dict_and_keeps_the_exit_code(monkeypatch, capsys):
    ctx, _ = _fake_job(monkeypatch, "KR_MERGE_RESULT " + json.dumps(RESULT) + "\n")
    out: dict = {}
    assert m.cmd_merge(ctx, ["agent/*"], "main", "agent/integration-x", "make t", False, None, False, out) == 7
    assert out["merged"] == ["agent/a"] and out["head"] == "f" * 40


def test_cmd_merge_leaves_result_out_empty_without_a_result_line(monkeypatch, capsys):
    ctx, _ = _fake_job(monkeypatch, "no result\n")
    out: dict = {}
    assert m.cmd_merge(ctx, ["agent/a"], "main", "agent/integration-x", None, False, None, False, out) == 7
    assert out == {}


def test_cmd_merge_with_resolve_starts_one_agent_on_the_integration_branch(monkeypatch, capsys):
    calls = []
    ctx, started = _fake_job(monkeypatch, "KR_MERGE_RESULT " + json.dumps(RESULT) + "\n", resolve_calls=calls)
    assert m.cmd_merge(ctx, ["agent/*"], "main", "agent/integration-x", "make t", True, "o/r") == 0
    assert "--push-partial" in started["spec"]["command"]
    (call,) = calls
    prompt, repo_arg, base = call[1], call[2], call[3]
    assert repo_arg == "o/r" and base == "agent/integration-x"
    assert "agent/c: s.py" in prompt and "Rename the parser" in prompt and "make t" in prompt


def test_cmd_merge_does_not_start_an_agent_when_the_merge_succeeded_or_tests_failed(monkeypatch, capsys):
    ok = dict(RESULT, status="ok", conflicted=[], pushed=True, test_exit=0)
    ctx, _ = _fake_job(monkeypatch, "KR_MERGE_RESULT " + json.dumps(ok) + "\n", state="0")
    assert m.cmd_merge(ctx, ["agent/a"], "main", None, "make t", True, None) == 0
    err = capsys.readouterr().err
    assert "Pushed agent/integration-" in err and "compare/agent/integration-" in err
    red = dict(RESULT, status="tests-failed", conflicted=[], test_exit=2)
    ctx, _ = _fake_job(monkeypatch, "KR_MERGE_RESULT " + json.dumps(red) + "\n", state="9")
    assert m.cmd_merge(ctx, ["agent/a"], "main", "agent/integration-x", "make t", True, None) == 9


def test_cmd_merge_without_a_result_line_still_returns_a_failure(monkeypatch, capsys):
    ctx, _ = _fake_job(monkeypatch, "boom\n", state="0")
    assert m.cmd_merge(ctx, ["agent/a"], "main", "agent/integration-x", None, False, None) == 1
    assert "No KR_MERGE_RESULT line" in capsys.readouterr().err


def test_cmd_merge_warns_when_no_test_command_was_given(monkeypatch, capsys):
    ok = dict(RESULT, status="ok", conflicted=[], pushed=True)
    ctx, _ = _fake_job(monkeypatch, "KR_MERGE_RESULT " + json.dumps(ok) + "\n", state="0")
    assert m.cmd_merge(ctx, ["agent/a"], "main", "agent/integration-x", None, False, None) == 0
    assert "pushed untested" in capsys.readouterr().err


def test_cmd_merge_rejects_bad_input_before_starting_anything(monkeypatch):
    ctx, started = _fake_job(monkeypatch, "")
    for args in ((["agent/a"], "main", "main"), ([], "main", "agent/integration-x"), (["-x"], "main", None)):
        with pytest.raises(KrError):
            m.cmd_merge(ctx, args[0], args[1], args[2], None, False, None)
    assert started == {}


@posix_only
def test_test_command_that_commits_is_not_pushed(fork):
    fork.branch("agent/a", {"a.txt": b"a\n"})
    code, _out, result = fork.run(
        "agent/a", test="git -c user.name=x -c user.email=x@x commit --allow-empty -qm sneaky")
    assert code == 2 and result["status"] == "error" and result["pushed"] is False
    assert result["test_head"] != result["head"] and "moved HEAD" in result["error"]
    assert "agent/integration-t" not in fork.heads()


def test_cmd_merge_reads_a_result_streamed_during_the_import(monkeypatch, capsys):
    """exec-run prints the whole job output while _import_changes runs (one shell); the result must still count."""
    from kiro_remote import commands as c

    ctx, _ = _fake_job(monkeypatch, "")

    def streaming_import(*a, **k):
        import sys as _sys

        _sys.stdout.write("KR_MERGE_RESULT " + json.dumps(RESULT) + "\n")

    monkeypatch.setattr(c, "_import_changes", streaming_import)
    assert m.cmd_merge(ctx, ["agent/*"], "main", "agent/integration-x", "make t", False, None) == 7
    captured = capsys.readouterr()
    assert "agent/c  conflict" in captured.out
    assert "No KR_MERGE_RESULT line" not in captured.err
