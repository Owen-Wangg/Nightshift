"""Round 5 doc claims that must keep matching the code (and phrases that were stale)."""

from pathlib import Path

from kiro_remote import commands, pool, wait

ROOT = Path(__file__).resolve().parents[2]


def _read(*parts: str) -> str:
    return ROOT.joinpath(*parts).read_text(encoding="utf-8")


USER = _read("docs", "user-guide.md")
DEPLOY = _read("docs", "deployment-guide.md")


def test_wait_pace_in_the_guide_is_the_code_pace():
    assert wait.FIRST_POLL_SECONDS == 0.25 and wait.FAST_POLL_WINDOW == 10 and wait.POLL_SECONDS == 1
    assert wait.SESSION_ASK_SECONDS == 20
    assert "every 0.25 seconds for the first 10 seconds and then every 1 second" in USER
    assert "at most every 20 seconds" in USER
    assert "after 0.5, 0.5, 1, 2" not in USER


def test_fan_stop_when_done_poll_and_default_timeout():
    assert commands.FAN_POLL_SECONDS == 3 and commands.FAN_TIMEOUT_MINUTES == 450
    assert "checked every 1 second at first, then up to every 3 seconds" in USER
    assert "then up to every 15 seconds" not in USER
    assert "default 450" in USER


def test_logs_row_names_the_final_log():
    row = next(line for line in USER.splitlines() if line.startswith("| `kr logs [job]`"))
    assert "output-final.log" in row and "re-reads it every 0.5 seconds" in row


def test_pool_rules_match_code():
    assert pool.TOPUP_WINDOW == 300 and pool.TOPUP_LOG_MAX == 1_000_000
    assert "pool-topup.log" in USER and "last 5 minutes" in USER
    assert "only when that shard passed" in USER
    assert "the healthy sessions it had to start cold" not in USER


def test_build_project_size_matches_template():
    template = _read("kr", "src", "kiro_remote", "templates", "base.yaml")
    assert "ComputeType: BUILD_GENERAL1_LARGE" in template
    assert "LOCAL_DOCKER_LAYER_CACHE" in template
    assert "BUILD_GENERAL1_LARGE" in DEPLOY and "BUILD_GENERAL1_SMALL" not in DEPLOY
    assert "kr admin deploy-base" in DEPLOY.split("BUILD_GENERAL1_LARGE", 1)[1][:600]


def test_contributing_split_matches_check_script():
    script = _read("tools", "check.sh")
    contributing = _read("CONTRIBUTING.md")
    assert "CORES * 5 / 8" in script  # each of two or more parallel test steps, all cores for a lone one
    assert "5 / 5 / 5 on 8 cores" in contributing and "3 / 3 / 2" not in contributing
    for name in ("KR_CHECK_NDEFAULT", "KR_CHECK_N310", "KR_GUARD_TEST_JOBS", "KR_CHECK_ALL"):
        assert name in script and name in contributing and name in _read("docs", "modification-guide.md"), name


def test_venv_lock_wait_documented_with_code_default():
    code = _read("kr", "src", "kiro_remote", "merge_remote.py")
    assert 'os.environ.get("KR_VENV_LOCK_WAIT", "120")' in code
    merge = _read("docs", "merge.md")
    assert "KR_VENV_LOCK_WAIT" in merge and "(default 120)" in merge


def test_ship_note_matches_the_atomic_push():
    code = _read("kr", "src", "kiro_remote", "ship.py")
    assert '"--atomic"' in code
    merge = _read("docs", "merge.md")
    assert "`git push --atomic`: if the fork refuses `main`" in merge and "**not** `--atomic`" not in merge
    assert "round 5 restored it" in _read("docs", "changes", "r3-laptop.md")


def test_flow_and_merge_new_behaviour_is_documented():
    flow = _read("docs", "flow.md")
    assert "set -o pipefail" in flow and "YAML comment" in flow and "skipped a task branch" in flow
    assert "test_head" in _read("docs", "merge.md")
    assert "`.git` path component" in USER


def test_readme_mentions_wait_and_pool_topup():
    readme = _read("README.md")
    assert "kr wait" in readme and "--report" in readme and "KR_POOL_TOPUP=0" in readme
