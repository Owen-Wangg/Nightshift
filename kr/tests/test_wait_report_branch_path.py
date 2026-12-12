"""kr wait --report: the branch fallback must not read the VM workspace path as a branch."""

from kiro_remote.wait import log_branch


def test_workspace_path_is_not_a_branch():
    lines = ["[kr] workspace /home/agent/work/exec-UBC-CIC__Kiro-AgentCore at your local changes (abc)", "ok1"]
    assert log_branch(lines) == "-"


def test_agent_branch_named_in_text_is_still_found():
    lines = ["[kr] workspace /home/agent/work/j1 at upstream/main", "Pushed agent/r5-fix, verified with ls-remote."]
    assert log_branch(lines) == "agent/r5-fix"