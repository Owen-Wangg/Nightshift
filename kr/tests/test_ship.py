"""Tests for kr ship: gh and git mocked for the flow, real temporary repositories for the git checks."""

from __future__ import annotations

import json
import subprocess
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from kiro_remote import ship
from kiro_remote.cli import main
from kiro_remote.config import KrError

ENV = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]


def g(cwd, *args):
    return subprocess.run(["git", *ENV, *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def commit(cwd, name):
    (cwd / name).write_text(name)
    g(cwd, "add", name)
    g(cwd, "commit", "-m", name)


@pytest.fixture
def repos(tmp_path):
    """A bare 'upstream', a bare 'fork' and a clone whose remotes are origin (fork) and upstream."""
    up, fork, clone = tmp_path / "up.git", tmp_path / "fork.git", tmp_path / "clone"
    g(tmp_path, "init", "--bare", "-b", "main", str(up))
    g(tmp_path, "clone", str(up), str(clone))
    g(clone, "checkout", "-b", "main")
    commit(clone, "a")
    g(clone, "push", "origin", "main")
    g(tmp_path, "clone", "--bare", str(up), str(fork))
    g(clone, "remote", "rename", "origin", "upstream")
    g(clone, "remote", "add", "origin", str(fork))
    g(clone, "fetch", "origin")
    det = {"fork": "me/r", "upstream": "o/r", "fork_remote": "origin", "upstream_remote": "upstream"}
    return SimpleNamespace(up=up, fork=fork, clone=clone, det=det)


def test_check_main_accepts_clean_main(repos):
    ship.check_main(repos.clone, repos.det)


def test_check_main_refuses_unpushed_commit(repos):
    commit(repos.clone, "local")
    with pytest.raises(KrError, match="unpushed or diverged"):
        ship.check_main(repos.clone, repos.det)


def test_check_main_refuses_diverged_main(repos, tmp_path):
    other = tmp_path / "other"
    g(tmp_path, "clone", str(repos.up), str(other))
    commit(other, "remote-only")
    g(other, "push", "origin", "main")
    commit(repos.clone, "local")
    with pytest.raises(KrError, match="unpushed or diverged"):
        ship.check_main(repos.clone, repos.det)


def test_check_main_fast_forwards_fork_behind_upstream(repos, tmp_path):
    other = tmp_path / "other"
    g(tmp_path, "clone", str(repos.up), str(other))
    commit(other, "b")
    g(other, "push", "origin", "main")
    ship.check_main(repos.clone, repos.det)
    assert g(repos.fork, "rev-parse", "main") == g(other, "rev-parse", "HEAD")


def test_check_main_refuses_fork_ahead_of_upstream(repos, tmp_path):
    other = tmp_path / "other"
    g(tmp_path, "clone", str(repos.fork), str(other))
    commit(other, "fork-only")
    g(other, "push", "origin", "main")
    g(repos.clone, "fetch", "origin")
    g(repos.clone, "merge", "--ff-only", "origin/main")
    with pytest.raises(KrError, match="lacks"):
        ship.check_main(repos.clone, repos.det)


def test_check_clean_refuses_dirty_worktree(repos):
    ship.check_clean(repos.clone)
    (repos.clone / "a").write_text("changed")
    with pytest.raises(KrError, match="dirty"):
        ship.check_clean(repos.clone)


def test_fast_forward_main_moves_and_pushes_main(repos, tmp_path):
    other = tmp_path / "other"
    g(tmp_path, "clone", str(repos.up), str(other))
    commit(other, "b")
    g(other, "push", "origin", "main")
    ship.fast_forward_main(repos.clone, repos.det)
    assert g(repos.clone, "rev-parse", "main") == g(other, "rev-parse", "HEAD")
    assert g(repos.fork, "rev-parse", "main") == g(other, "rev-parse", "HEAD")


def test_fast_forward_main_from_another_branch(repos, tmp_path):
    other = tmp_path / "other"
    g(tmp_path, "clone", str(repos.up), str(other))
    commit(other, "b")
    g(other, "push", "origin", "main")
    g(repos.clone, "checkout", "-b", "work")
    ship.fast_forward_main(repos.clone, repos.det)
    assert g(repos.clone, "rev-parse", "main") == g(other, "rev-parse", "HEAD")


def test_fast_forward_refuses_diverged_main(repos, tmp_path):
    other = tmp_path / "other"
    g(tmp_path, "clone", str(repos.up), str(other))
    commit(other, "b")
    g(other, "push", "origin", "main")
    commit(repos.clone, "local")
    with pytest.raises(KrError):
        ship.fast_forward_main(repos.clone, repos.det)


def test_delete_merged_only_deletes_branches_in_main(repos):
    for name in ("agent/in-main", "agent/not-in-main"):
        g(repos.clone, "checkout", "-b", name, "main")
        commit(repos.clone, name.replace("/", "-"))
        g(repos.clone, "push", "origin", name)
    g(repos.clone, "checkout", "main")
    g(repos.clone, "merge", "--no-ff", "-m", "m", "agent/in-main")
    deleted, kept = ship.delete_merged(repos.clone, "origin",
                                       ["agent/in-main", "agent/not-in-main", "agent/gone", "main"])
    assert (deleted, kept) == (["agent/in-main"], ["agent/not-in-main"])
    heads = ship.fork_heads(repos.clone, "origin")
    assert "agent/not-in-main" in heads and "agent/in-main" not in heads and "main" in heads


def test_fork_heads(repos):
    assert ship.fork_heads(repos.clone, "origin") == ["main"]


# ---------------------------------------------------------------- mocked gh and git


def fake_run(calls, gh_view=None, prs="[]", fail=None, default="main", pr_base="main", pr_head="abc123",
             trees=None, subjects="", merge_commit="sq1"):
    trees = {"abc123": "T1", "sq1": "T1"} if trees is None else trees

    def run(args, cwd=None, check=True):
        calls.append(list(args))
        out = ""
        if fail and " ".join(args).startswith(fail):
            raise KrError("boom")
        if args[:3] == ["gh", "repo", "view"] and args[-1] == "defaultBranchRef":
            out = json.dumps({"defaultBranchRef": {"name": default}})
        elif args[:3] == ["gh", "repo", "view"]:
            out = json.dumps({**(gh_view or {"nameWithOwner": "me/r", "parent": {"name": "r", "owner": {"login": "o"}}}),
                              "defaultBranchRef": {"name": default}})
        elif args[:3] == ["gh", "pr", "list"]:
            out = prs
        elif args[:3] == ["gh", "pr", "view"] and args[-1] == "mergeCommit":
            out = json.dumps({"mergeCommit": {"oid": merge_commit} if merge_commit else None})
        elif args[:3] == ["gh", "pr", "view"]:
            out = json.dumps({"baseRefName": pr_base, "headRefOid": pr_head})
        elif args[:3] == ["gh", "pr", "create"]:
            out = "https://github.com/o/r/pull/7\n"
        elif args[:2] == ["git", "ls-remote"]:
            out = "abc\trefs/heads/agent/x\nabc\trefs/heads/main\n"
        elif args[:3] == ["git", "rev-parse", "--abbrev-ref"]:
            out = "main"
        elif args[:2] == ["git", "log"]:
            out = subjects
        elif args[:2] == ["git", "rev-parse"] and args[-1].endswith("^{tree}"):
            tree = trees.get(args[-1][:-len("^{tree}")])
            return subprocess.CompletedProcess(args, 0 if tree else 1, tree or "", "")
        return subprocess.CompletedProcess(args, 0, out, "")
    return run


def patch_common(monkeypatch, calls, merge_code=0, gh_view=None, result=None, **kw):
    monkeypatch.setattr(ship, "run", fake_run(calls, gh_view, **kw))
    monkeypatch.setattr(ship, "repo_root", lambda: "/repo")
    monkeypatch.setattr(ship, "remotes", lambda root: {"origin": "https://github.com/me/r.git",
                                                       "upstream": "https://github.com/o/r.git"})
    result = {"merged": ["agent/x"], "head": "abc123"} if result is None else result

    def fake_merge(*args):
        args[-1].update(result)
        return merge_code
    merge = MagicMock(side_effect=fake_merge)
    monkeypatch.setattr(ship.mg, "cmd_merge", merge)
    return merge


def names(calls):
    return [" ".join(c[:3]) for c in calls]


def test_detect_uses_gh_parent_and_remotes(monkeypatch):
    patch_common(monkeypatch, [])
    det = ship.detect("/repo", None)
    assert (det["fork"], det["upstream"], det["fork_remote"], det["upstream_remote"]) == ("me/r", "o/r", "origin", "upstream")


def test_detect_refuses_without_upstream(monkeypatch):
    patch_common(monkeypatch, [], gh_view={"nameWithOwner": "me/r", "parent": None})
    with pytest.raises(KrError, match="--upstream"):
        ship.detect("/repo", None)


def test_ship_happy_path_order(monkeypatch):
    calls: list = []
    merge = patch_common(monkeypatch, calls, result={"merged": ["agent/x"], "head": "abc123", "test_exit": 0})
    code = ship.cmd_ship(None, ["agent/*"], "integration/x", "make test", "T", None)
    assert code == 0
    merge.assert_called_once_with(None, ["agent/*"], "main", "integration/x", "make test", False, "me/r", False, {
        "merged": ["agent/x"], "head": "abc123", "test_exit": 0})
    flat = [" ".join(c) for c in calls]
    create = next(i for i, c in enumerate(flat) if c.startswith("gh pr create"))
    assert "--head me:integration/x" in flat[create] and "--repo o/r" in flat[create] and "--title T" in flat[create]
    order = [next(i for i, c in enumerate(flat) if c.startswith(p)) for p in
             ("gh pr create", "gh pr merge", "git push --atomic --porcelain origin main:main")]
    assert order == sorted(order)
    assert any(c.startswith("git merge --ff-only") for c in flat)
    assert all("--force" not in c and " -f" not in c for c in flat)
    assert any(" --squash --match-head-commit abc123 --subject T --body " in c for c in flat)
    assert not any("--merge " in c for c in flat if c.startswith("gh pr merge"))


def test_ship_deletes_only_merged_branches_and_into(monkeypatch):
    calls: list = []
    patch_common(monkeypatch, calls, result={"merged": ["agent/x"], "head": "abc"}, pr_head="abc")
    seen = []
    monkeypatch.setattr(ship, "delete_merged", lambda root, remote, br, into="", **kw: seen.append(br) or (br, []))
    monkeypatch.setattr(ship, "fast_forward_main", lambda root, det, push=True: None)
    ship.cmd_ship(None, ["agent/*"], "integration/x", None, None, None, no_test=True)
    assert seen == [["agent/x", "integration/x"]]


def test_ship_reuses_open_pr(monkeypatch):
    calls: list = []
    patch_common(monkeypatch, calls, prs=reused("main"))
    assert ship.cmd_ship(None, ["agent/*"], "integration/x", None, None, None, no_test=True) == 0
    flat = [" ".join(c) for c in calls]
    assert not any(c.startswith("gh pr create") for c in flat)
    assert any(c.startswith("gh pr merge https://github.com/o/r/pull/3") for c in flat)


def test_ship_ignores_open_pr_from_other_owner(monkeypatch):
    calls: list = []
    patch_common(monkeypatch, calls, prs=json.dumps(
        [{"url": "https://github.com/o/r/pull/3", "headRepositoryOwner": {"login": "someone"}}]))
    ship.cmd_ship(None, ["agent/*"], "integration/x", None, None, None, no_test=True)
    assert any(c[:3] == ["gh", "pr", "create"] for c in calls)


def test_ship_prints_pr_url_when_pr_merge_fails(monkeypatch, capsys):
    patch_common(monkeypatch, [], fail="gh pr merge")
    with pytest.raises(KrError):
        ship.cmd_ship(None, ["agent/*"], "integration/x", None, None, None, no_test=True)
    assert "PR open: https://github.com/o/r/pull/7" in capsys.readouterr().err


def test_ship_prints_recovery_when_step_after_merge_fails(monkeypatch, capsys):
    patch_common(monkeypatch, [], fail="git push --atomic --porcelain origin main:main")
    with pytest.raises(KrError):
        ship.cmd_ship(None, ["agent/*"], "integration/x", None, None, None, no_test=True)
    err = capsys.readouterr().err
    assert "already merged" in err and "git push origin main:main" in err


def test_ship_head_falls_back_to_ls_remote(monkeypatch):
    calls: list = []
    patch_common(monkeypatch, calls, result={}, pr_head="abc")
    ship.cmd_ship(None, ["agent/*"], "integration/x", None, None, None, no_test=True)
    assert any("--match-head-commit" in c and c[c.index("--match-head-commit") + 1] == "abc" for c in calls)


def test_detect_names_origin_slug_in_gh_repo_view(monkeypatch):
    calls: list = []
    patch_common(monkeypatch, calls)
    ship.detect("/repo", None)
    assert calls[0][:4] == ["gh", "repo", "view", "me/r"]


def test_ship_does_nothing_when_merge_fails(monkeypatch):
    calls: list = []
    patch_common(monkeypatch, calls, merge_code=9)
    assert ship.cmd_ship(None, ["agent/*"], "integration/x", None, None, None, no_test=True) == 9
    assert not any(c[0] == "gh" and c[1] == "pr" for c in calls)
    assert not any(c[:2] == ["git", "push"] for c in calls)


def test_ship_refuses_dirty_worktree(monkeypatch):
    calls: list = []
    merge = patch_common(monkeypatch, calls)
    base = ship.run

    def run(args, cwd=None, check=True):
        if args[:3] == ["git", "status", "--porcelain"]:
            return subprocess.CompletedProcess(args, 0, " M f\n", "")
        return base(args, cwd, check)
    monkeypatch.setattr(ship, "run", run)
    with pytest.raises(KrError, match="dirty"):
        ship.cmd_ship(None, ["agent/*"], "integration/x", None, None, None, no_test=True)
    merge.assert_not_called()


def test_ship_dry_run_changes_nothing(monkeypatch, capsys):
    calls: list = []
    merge = patch_common(monkeypatch, calls)
    assert ship.cmd_ship(None, ["agent/*"], "integration/x", "t", None, None, dry_run=True) == 0
    merge.assert_not_called()
    assert names(calls) == ["gh repo view"]
    assert "gh pr create" in capsys.readouterr().err


def test_ship_rejects_bad_into_and_upstream():
    with pytest.raises(KrError):
        ship.cmd_ship(None, ["agent/*"], "main", None, None, None, no_test=True)
    with pytest.raises(KrError):
        ship.check_slug("not a slug")


def test_cli_requires_into(capsys):
    with pytest.raises(SystemExit):
        main(["ship", "agent/x"])


def test_detect_finds_the_fork_when_origin_is_the_upstream(monkeypatch):
    patch_common(monkeypatch, [])
    monkeypatch.setattr(ship, "remotes", lambda root: {"origin": "https://github.com/o/r.git",
                                                       "fork": "https://github.com/me/r.git"})
    views = {"o/r": {"nameWithOwner": "o/r", "parent": None},
             "me/r": {"nameWithOwner": "me/r", "parent": {"name": "r", "owner": {"login": "o"}}}}

    def run(args, cwd=None, check=True):
        return subprocess.CompletedProcess(args, 0, json.dumps(views[args[3]]), "")
    monkeypatch.setattr(ship, "run", run)
    det = ship.detect("/repo", None)
    assert (det["fork"], det["upstream"], det["fork_remote"], det["upstream_remote"]) == ("me/r", "o/r", "fork", "origin")

def reused(base):
    return json.dumps([{"url": "https://github.com/o/r/pull/3", "headRepositoryOwner": {"login": "me"},
                        "baseRefName": base}])


def test_ship_refuses_open_pr_with_another_base(monkeypatch):
    calls: list = []
    patch_common(monkeypatch, calls, prs=reused("develop"))
    with pytest.raises(KrError, match="already targets develop, not main"):
        ship.cmd_ship(None, ["agent/*"], "integration/x", None, None, None, no_test=True)
    assert not any(c[:3] in (["gh", "pr", "create"], ["gh", "pr", "merge"]) for c in calls)


def test_ship_refuses_created_pr_with_wrong_base(monkeypatch):
    calls: list = []
    patch_common(monkeypatch, calls, pr_base="develop", prs=reused("main"))
    with pytest.raises(KrError, match="targets develop, not main"):
        ship.cmd_ship(None, ["agent/*"], "integration/x", None, None, None, no_test=True)
    assert not any(c[:3] == ["gh", "pr", "merge"] for c in calls)


def test_ship_refuses_when_upstream_default_is_not_main(monkeypatch):
    calls: list = []
    merge = patch_common(monkeypatch, calls, default="develop")
    with pytest.raises(KrError, match="default branch of o/r is develop"):
        ship.cmd_ship(None, ["agent/*"], "integration/x", None, None, None, no_test=True)
    merge.assert_not_called()


def test_ship_refuses_pr_whose_head_is_not_the_tested_sha(monkeypatch):
    calls: list = []
    patch_common(monkeypatch, calls, pr_head="zzz", prs=reused("main"), result={"merged": ["agent/x"], "head": "abc123", "test_exit": 0})
    with pytest.raises(KrError, match="tested head is abc123"):
        ship.cmd_ship(None, ["agent/*"], "integration/x", "t", None, None)
    assert not any(c[:3] == ["gh", "pr", "merge"] for c in calls)


def test_ship_summary_reports_tests_passed_with_tested_sha(monkeypatch, capsys):
    patch_common(monkeypatch, [], result={"merged": ["agent/x"], "head": "abc123", "test_exit": 0})
    ship.cmd_ship(None, ["agent/*"], "integration/x", "t", None, None)
    err = capsys.readouterr().err
    assert "Tests: passed" in err and "tested sha: abc123" in err


def test_ship_summary_does_not_claim_tests_without_a_test_command(monkeypatch, capsys):
    patch_common(monkeypatch, [], result={"merged": ["agent/x"], "head": "abc123", "test_exit": None})
    ship.cmd_ship(None, ["agent/*"], "integration/x", None, None, None, no_test=True)
    err = capsys.readouterr().err
    assert "Tests: not run" in err and "tested sha: (none)" in err


def test_ship_summary_does_not_claim_tests_when_sha_unknown(monkeypatch, capsys):
    patch_common(monkeypatch, [], result={"merged": ["agent/x"], "test_exit": 0}, pr_head="abc")
    ship.cmd_ship(None, ["agent/*"], "integration/x", "t", None, None)
    err = capsys.readouterr().err
    assert "Tests: passed" not in err and "not verified" in err


def test_ship_requires_test_or_no_test():
    with pytest.raises(KrError, match="--no-test"):
        ship.cmd_ship(None, ["agent/*"], "integration/x", None, None, None)
    with pytest.raises(KrError, match="not both"):
        ship.cmd_ship(None, ["agent/*"], "integration/x", "t", None, None, no_test=True)


def test_cli_no_test_excludes_nothing_but_parses():
    from kiro_remote.cli import _parser
    args = _parser().parse_args(["ship", "agent/x", "--into", "integration/x", "--no-test"])
    assert args.no_test is True and args.test is None


def test_ship_refuses_pr_when_tests_failed(monkeypatch):
    calls: list = []
    patch_common(monkeypatch, calls, result={"merged": ["agent/x"], "head": "abc123", "test_exit": 1})
    with pytest.raises(KrError, match="tests did not pass"):
        ship.cmd_ship(None, ["agent/*"], "integration/x", "t", None, None)
    assert not any(c[:3] == ["gh", "pr", "create"] for c in calls)


def test_ship_no_test_writes_warning_in_pr_body(monkeypatch):
    calls: list = []
    patch_common(monkeypatch, calls, result={"merged": ["agent/x"], "head": "abc123", "test_exit": None})
    ship.cmd_ship(None, ["agent/*"], "integration/x", None, None, None, no_test=True)
    create = next(c for c in calls if c[:3] == ["gh", "pr", "create"])
    assert "NOT run" in create[create.index("--body") + 1]


def test_delete_merged_only_agent_branches_and_into(repos):
    names = ["staging", "agent/a", "integration/x"]
    for name in names:
        g(repos.clone, "checkout", "-b", name, "main")
        commit(repos.clone, name.replace("/", "-"))
        g(repos.clone, "push", "origin", name)
        g(repos.clone, "checkout", "main")
        g(repos.clone, "merge", "--no-ff", "-m", "m", name)
    deleted, _ = ship.delete_merged(repos.clone, "origin", [*names, "main"], "integration/x")
    assert deleted == ["agent/a", "integration/x"]
    assert "staging" in ship.fork_heads(repos.clone, "origin")


def test_ship_does_not_view_a_pr_it_just_created(monkeypatch):
    calls: list = []
    patch_common(monkeypatch, calls, pr_head="zzz", result={"merged": ["agent/x"], "head": "abc123", "test_exit": 0})
    assert ship.cmd_ship(None, ["agent/*"], "integration/x", "t", None, None) == 0
    assert not any(c[:3] == ["gh", "pr", "view"] and c[-1] != "mergeCommit" for c in calls)
    assert any("--match-head-commit" in c and c[c.index("--match-head-commit") + 1] == "abc123" for c in calls)


def test_ship_pushes_main_and_the_deletes_in_one_push(monkeypatch):
    calls: list = []
    patch_common(monkeypatch, calls, result={"merged": ["agent/x"], "head": "abc123", "test_exit": 0})
    monkeypatch.setattr(ship, "fork_default", lambda root, remote: "main")
    ship.cmd_ship(None, ["agent/*"], "integration/x", "t", None, None)
    pushes = [c for c in calls if c[:2] == ["git", "push"]]
    assert len(pushes) == 1
    assert pushes[0] == ["git", "push", "--atomic", "--porcelain", "origin", "main:main", ":refs/heads/agent/x",
                         ":refs/heads/integration/x"]


def test_push_main_failure_raises_the_main_push_error(monkeypatch):
    out = "To x\n!\trefs/heads/main:refs/heads/main\t[rejected] (fetch first)\nDone\n"
    monkeypatch.setattr(ship, "run", lambda args, cwd=None, check=True: subprocess.CompletedProcess(args, 1, out, "denied"))
    with pytest.raises(KrError, match="git push origin main:main failed"):
        ship._push_main("/repo", "origin", ["agent/x"])


def test_push_main_reports_only_the_deleted_branches(monkeypatch):
    out = ("To x\n \trefs/heads/main:refs/heads/main\t1..2\n-\t:refs/heads/agent/a\t[deleted] (ref)\n"
           "!\t:refs/heads/agent/b\t[remote rejected]\nDone\n")
    monkeypatch.setattr(ship, "run", lambda args, cwd=None, check=True: subprocess.CompletedProcess(args, 1, out, ""))
    assert ship._push_main("/repo", "origin", ["agent/a", "agent/b"]) == {"agent/a"}


def test_delete_merged_with_push_main_sends_main_and_deletes_in_one_push(repos):
    g(repos.clone, "checkout", "-b", "agent/in-main", "main")
    commit(repos.clone, "in-main")
    g(repos.clone, "push", "origin", "agent/in-main")
    g(repos.clone, "checkout", "main")
    g(repos.clone, "merge", "--no-ff", "-m", "m", "agent/in-main")
    deleted, kept = ship.delete_merged(repos.clone, "origin", ["agent/in-main"], push_main=True)
    assert (deleted, kept) == (["agent/in-main"], [])
    assert g(repos.fork, "rev-parse", "main") == g(repos.clone, "rev-parse", "main")
    assert ship.fork_heads(repos.clone, "origin") == ["main"]


def test_delete_merged_with_push_main_pushes_main_when_nothing_is_deleted(repos):
    commit(repos.clone, "ahead")
    assert ship.delete_merged(repos.clone, "origin", ["agent/gone"], push_main=True) == ([], [])
    assert g(repos.fork, "rev-parse", "main") == g(repos.clone, "rev-parse", "main")


def merge_call(calls):
    return next(c for c in calls if c[:3] == ["gh", "pr", "merge"])


def test_squash_body_lists_unique_subjects_and_pr_number(monkeypatch):
    calls: list = []
    patch_common(monkeypatch, calls, subjects="Add a\nFix b\nAdd a\n\nCo-Authored-By: X\n")
    ship.cmd_ship(None, ["agent/*"], "integration/x", None, "My title", None, no_test=True)
    merge = merge_call(calls)
    assert merge[merge.index("--subject") + 1] == "My title"
    body = merge[merge.index("--body") + 1]
    assert body == "PR #7\n\n- Add a\n- Fix b"
    assert "co-authored" not in " ".join(merge).lower() and "claude" not in " ".join(merge).lower()
    log = next(c for c in calls if c[:2] == ["git", "log"])
    assert "--no-merges" in log and log[-2:] == ["--not", "refs/remotes/upstream/main"]


def test_squash_body_caps_bullets_at_25(monkeypatch):
    calls: list = []
    patch_common(monkeypatch, calls, subjects="\n".join(f"s{i}" for i in range(30)))
    ship.cmd_ship(None, ["agent/*"], "integration/x", None, None, None, no_test=True)
    lines = merge_call(calls)[merge_call(calls).index("--body") + 1].splitlines()
    assert lines[2:] == [f"- s{i}" for i in range(25)] + ["- and 5 more"]


def test_ship_passed_needs_equal_trees(monkeypatch, capsys):
    patch_common(monkeypatch, [], result={"merged": ["agent/x"], "head": "abc123", "test_exit": 0},
                 trees={"abc123": "T1", "sq1": "T2"})
    ship.cmd_ship(None, ["agent/*"], "integration/x", "t", None, None)
    err = capsys.readouterr().err
    assert "Tests: passed" not in err and "not verified on the merged sha" in err


def test_ship_not_verified_when_squash_commit_unknown(monkeypatch, capsys):
    patch_common(monkeypatch, [], result={"merged": ["agent/x"], "head": "abc123", "test_exit": 0}, merge_commit="")
    ship.cmd_ship(None, ["agent/*"], "integration/x", "t", None, None)
    err = capsys.readouterr().err
    assert "Tests: passed" not in err and "not verified" in err


def test_ship_passed_when_trees_equal(monkeypatch, capsys):
    patch_common(monkeypatch, [], result={"merged": ["agent/x"], "head": "abc123", "test_exit": 0})
    ship.cmd_ship(None, ["agent/*"], "integration/x", "t", None, None)
    err = capsys.readouterr().err
    assert "Tests: passed" in err and "squash sha: sq1" in err


def test_delete_merged_counts_ancestors_of_the_squashed_head(repos):
    g(repos.clone, "checkout", "-b", "integration/x", "main")
    commit(repos.clone, "file-a")
    g(repos.clone, "checkout", "-b", "agent/a", "integration/x")  # a source branch inside the integration head
    g(repos.clone, "checkout", "-b", "agent/later", "integration/x")
    commit(repos.clone, "file-later")  # pushed after the tested head
    g(repos.clone, "checkout", "integration/x")
    head = g(repos.clone, "rev-parse", "HEAD")
    for name in ("integration/x", "agent/a", "agent/later"):
        g(repos.clone, "push", "origin", name)
    g(repos.clone, "checkout", "main")
    g(repos.clone, "merge", "--squash", "integration/x")  # squash: the branches are not ancestors of main
    g(repos.clone, "commit", "-m", "squashed")
    deleted, kept = ship.delete_merged(repos.clone, "origin", ["agent/a", "agent/later"], "integration/x", head=head)
    assert (sorted(deleted), kept) == (["agent/a"], ["agent/later"])
    assert "agent/later" in ship.fork_heads(repos.clone, "origin")
    assert "main" in ship.fork_heads(repos.clone, "origin")


def test_delete_merged_without_head_keeps_squashed_branches(repos):
    g(repos.clone, "checkout", "-b", "agent/a", "main")
    commit(repos.clone, "file-a")
    g(repos.clone, "push", "origin", "agent/a")
    g(repos.clone, "checkout", "main")
    g(repos.clone, "merge", "--squash", "agent/a")
    g(repos.clone, "commit", "-m", "squashed")
    assert ship.delete_merged(repos.clone, "origin", ["agent/a"]) == ([], ["agent/a"])
