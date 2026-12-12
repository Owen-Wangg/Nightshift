"""Live scenarios for kiro/kr-remote: real `start`, `_run`, `status`, `logs`, cancel, timeout, resume, prune,
import-bundle and the push check, against throwaway local bare git repositories and a temporary jobs folder.

kr-remote runs as separate processes through a small driver that loads the repo copy of kiro/kr-remote and
swaps only the environment-specific parts: the folders, the https://github.com URL check (the repositories
are local), tmux (the runner is started as a detached process), S3 (a bundle is copied from disk) and
/app/run.sh (a fake agent). Everything else, including signals and process groups, is the real code.
"""

from __future__ import annotations

import json
import os
import secrets
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="kr-remote runs on the Linux VM")

SCRIPT = Path(__file__).resolve().parents[2] / "kiro" / "kr-remote"

DRIVER = '''
import importlib.machinery, importlib.util, os, re, shutil, subprocess, sys
from pathlib import Path

loader = importlib.machinery.SourceFileLoader("kr_remote_live", os.environ["LIVE_SCRIPT"])
spec = importlib.util.spec_from_loader("kr_remote_live", loader)
mod = importlib.util.module_from_spec(spec)
loader.exec_module(mod)
mod.MARKER_DIR = Path(os.environ["LIVE_MARKER"])
mod.SELF = os.environ["LIVE_DRIVER"]
mod.GITHUB_HTTPS_URL = re.compile(r"^/[^ ]+$")  # local bare repositories instead of github.com
mod.load_runtime_env = lambda: None
mod.FETCH_BACKOFF_SECONDS = ()
mod.KILL_GRACE_SECONDS = int(os.environ.get("LIVE_GRACE", "5"))
real_run, real_popen = subprocess.run, subprocess.Popen


class FakeS3:
    def download_file(self, bucket, key, dest):
        shutil.copy(os.path.join(os.environ["LIVE_BUCKET"], key), dest)


mod.s3_client = lambda: FakeS3()


def fake_run(cmd, *a, **k):
    if cmd and cmd[0] == "tmux" and not os.environ.get("LIVE_REAL_TMUX"):  # the last element is "<python> -s -E <driver> _run <job>"
        job = cmd[-1].split()[-1]
        real_popen([sys.executable, mod.SELF, "_run", job], start_new_session=True, stdin=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd="/")
        return subprocess.CompletedProcess(cmd, 0, "", "")
    return real_run(cmd, *a, **k)


def fake_popen(cmd, *a, **k):
    if cmd and cmd[0] == "/app/run.sh":
        cmd = ["bash", os.environ["LIVE_AGENT"], *cmd[1:]]
    return real_popen(cmd, *a, **k)


subprocess.run, subprocess.Popen = fake_run, fake_popen
sys.argv[0] = "kr-remote"
sys.exit(mod.main())
'''

# The fake agent. The words in its prompt pick what it does.
AGENT = r"""#!/usr/bin/env bash
prompt="$*"
echo "agent started: $1"
case "$prompt" in *SERVER*)
  python3 -c 'import http.server,socketserver;socketserver.TCPServer(("127.0.0.1",0),http.server.SimpleHTTPRequestHandler).serve_forever()' &
  echo $! > "$PWD/.server.pid" ;; esac
case "$prompt" in *COMMIT*)
  echo work > agent-file.txt && git add agent-file.txt && git -c user.name=a -c user.email=a@x commit -qm "agent work" ;; esac
branch=$(echo "$prompt" | grep -o 'BRANCH=[a-z0-9]*' | cut -d= -f2)
case "$prompt" in *BRANCH=*) git checkout -q -b "agent/$branch" ;; esac
case "$prompt" in *PUSH*) git push -q origin "HEAD:refs/heads/agent/$branch" ;; esac
case "$prompt" in *MORE*)
  echo more > more.txt && git add more.txt && git -c user.name=a -c user.email=a@x commit -qm "more work" ;; esac
case "$prompt" in *SWITCH*)
  git checkout -q -b agent/side && echo s > side.txt && git add side.txt \
    && git -c user.name=a -c user.email=a@x commit -qm side && git checkout -q --detach "$(git rev-parse HEAD~1)" ;; esac
case "$prompt" in *DIRTY*) echo wip > dirty.txt ;; esac
case "$prompt" in *SLEEP*) exec sleep 600 ;; esac
case "$prompt" in *TRAP*) trap '' TERM; sleep 600 & wait ;; esac
echo agent done
"""


def uid(tag):
    """A job id unique to this run: kr-remote sweeps processes by KR_JOB_ID, so a fixed id in two
    concurrent test runs (the default and 3.10 gate runs share a VM) would kill each other's jobs."""
    return f"j20260101-000000-{tag}{secrets.token_hex(3)}"


def sh(*args, cwd=None, check=True, env=None):
    return subprocess.run(args, cwd=cwd, check=check, capture_output=True, text=True, env=env)


@pytest.fixture()
def live(tmp_path):
    if not shutil.which("git"):
        pytest.skip("git is needed")
    base = tmp_path
    for name in ("jobs", "work", "repos", "bucket", "marker"):
        (base / name).mkdir()
    (base / "driver.py").write_text(DRIVER)
    (base / "agent.sh").write_text(AGENT)
    # An upstream repository with one commit on main, and a seed clone to make that commit.
    origin = base / "origin.git"
    sh("git", "init", "-q", "--bare", "-b", "main", str(origin))
    seed = base / "seed"
    sh("git", "clone", "-q", str(origin), str(seed))
    (seed / "README").write_text("hello\n")
    sh("git", "add", "README", cwd=seed)
    sh("git", "-c", "user.name=s", "-c", "user.email=s@x", "commit", "-qm", "init", cwd=seed)
    sh("git", "push", "-q", "origin", "HEAD:main", cwd=seed)

    env = dict(os.environ, LIVE_SCRIPT=str(SCRIPT), LIVE_DRIVER=str(base / "driver.py"),
               LIVE_MARKER=str(base / "marker" / "agent-jobs"), LIVE_AGENT=str(base / "agent.sh"),
               LIVE_BUCKET=str(base / "bucket"), KR_JOBS_DIR=str(base / "jobs"), KR_WORK_ROOT=str(base / "work"),
               KR_REPO_CACHE=str(base / "repos"), KR_KIRO_DIR=str(base / "kirohome"), KR_DEVELOPER="dev",
               KR_BUCKET="b", GIT_AUTHOR_NAME="k", GIT_AUTHOR_EMAIL="k@x", GIT_COMMITTER_NAME="k",
               GIT_COMMITTER_EMAIL="k@x", GIT_TERMINAL_PROMPT="0")
    env.pop("KR_JOB_TIMEOUT", None)

    class Live:
        pass

    lv = Live()
    lv.base, lv.env, lv.origin, lv.jobs, lv.work, lv.repos = base, env, origin, base / "jobs", base / "work", base / "repos"
    lv.started = []
    lv.n = 0

    def cli(*args, stdin=None, extra_env=None, timeout=100):
        return subprocess.run([sys.executable, str(base / "driver.py"), *args], input=stdin, capture_output=True,
                              text=True, env=dict(env, **(extra_env or {})), timeout=timeout, check=False)

    def job_id():
        # Unique per run: kr-remote sweeps processes by KR_JOB_ID=<job> when a job ends, so two test runs
        # on one VM with the same fixed ids would kill each other's jobs (seen as exit 143 instead of 124).
        lv.n += 1
        return f"j2026010{lv.n % 10}-000000-{secrets.token_hex(3)}"

    def start(spec, jid=None, extra_env=None):
        jid = jid or job_id()
        result = cli("start", jid, stdin=json.dumps(spec), extra_env=extra_env)
        assert result.returncode == 0, result.stdout + result.stderr
        lv.started.append(jid)
        return jid

    def code_of(jid):
        path = lv.jobs / jid / "exit_code"
        return path.read_text() if path.exists() else ""

    def wait_for(predicate, seconds=30):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            value = predicate()
            if value:
                return value
            time.sleep(0.1)
        return None

    def wait_finished(jid, seconds=40):
        got = wait_for(lambda: code_of(jid), seconds)
        assert got, f"job {jid} did not finish; log:\n{(lv.jobs / jid / 'output.log').read_text()}"
        return int(got)

    def log_of(jid):
        return (lv.jobs / jid / "output.log").read_text()

    def run_spec(prompt, **extra):
        return dict({"mode": "run", "prompt": prompt, "repo": {"slug": "o/r", "upstream": str(origin)}}, **extra)

    lv.cli, lv.start, lv.code_of, lv.wait_for, lv.wait_finished, lv.log_of, lv.run_spec = (
        cli, start, code_of, wait_for, wait_finished, log_of, run_spec)
    yield lv
    for jid in lv.started:  # leave no runner or agent behind
        pidfile = lv.jobs / jid / "pid"
        if pidfile.exists() and not (lv.jobs / jid / "exit_code").exists():
            try:
                os.kill(int(pidfile.read_text().split()[0]), 9)
            except (OSError, ValueError, IndexError):
                pass
    if env.get("TMUX_TMPDIR"):
        sh("tmux", "kill-server", check=False, env=env)
    for entry in os.listdir("/proc"):  # whatever still mentions this test's folder
        try:
            if entry.isdigit() and str(base).encode() in Path(f"/proc/{entry}/cmdline").read_bytes():
                os.kill(int(entry), 9)
        except OSError:
            pass


def alive(pid):
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    try:  # a zombie is dead for our purposes
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


def cancel(lv, jid):
    from kiro_remote.extras import cancel_script

    return subprocess.run(["bash", "-c", cancel_script(jid, str(lv.jobs))], capture_output=True, text=True, check=False).stdout


def test_two_concurrent_jobs_status_logs_and_cancel(live):
    a = live.start(live.run_spec("SLEEP one"))
    b = live.start(live.run_spec("SLEEP two"))
    assert live.wait_for(lambda: all("agent started" in live.log_of(j) for j in (a, b)))
    assert {j["id"]: j["state"] for j in json.loads(live.cli("status").stdout)} == {a: "running", b: "running"}
    assert (live.work / a).is_dir() and (live.work / b).is_dir()
    assert "agent started: chat" in live.cli("logs", a).stdout

    began = time.monotonic()
    assert "KR_CANCELLED" in cancel(live, a)
    assert live.wait_finished(a, 15) == 143
    assert time.monotonic() - began < 4.5, "cancel took as long as the SIGKILL fallback"
    log = live.log_of(a)
    assert "terminated by signal 15" in log and "finished with exit code 143" in log
    assert live.code_of(b) == ""  # the other job is untouched
    states = {j["id"]: j["state"] for j in json.loads(live.cli("status").stdout)}
    assert states == {a: "finished:143", b: "running"}
    assert "KR_FINISHED" in cancel(live, a)
    framed = live.cli("logs", "--framed", a).stdout.splitlines()[-1]
    assert framed.startswith("__KR_END__") and framed.endswith(" 143")
    assert "KR_CANCELLED" in cancel(live, b)
    assert live.wait_finished(b, 15) == 143


def test_timeout_is_recorded(live):
    live.env["KR_JOB_TIMEOUT"] = "3"
    jid = live.start(live.run_spec("SLEEP"))
    began = time.monotonic()
    assert live.wait_finished(jid, 20) == 124
    assert time.monotonic() - began < 12
    log = live.log_of(jid)
    assert "ran longer than 3 seconds and was stopped" in log
    assert "finished with exit code 124" in log


def test_timeout_kills_a_job_that_ignores_sigterm_with_sigkill(live):
    live.env["KR_JOB_TIMEOUT"] = "2"
    live.env["LIVE_GRACE"] = "1"
    jid = live.start(live.run_spec("TRAP"))
    assert live.wait_finished(jid, 20) == 124


def test_a_background_server_is_cleaned_up(live):
    jid = live.start(live.run_spec("SERVER"))
    assert live.wait_finished(jid) == 0
    pid = int((live.work / jid / ".server.pid").read_text())
    assert live.wait_for(lambda: not alive(pid), 10), "the agent's background server survived the job"


def test_unpushed_commit_gets_a_safety_branch(live):
    jid = live.start(live.run_spec("COMMIT DIRTY"))
    assert live.wait_finished(jid) == 5  # EXIT_NOT_PUSHED
    result = json.loads((live.jobs / jid / "result.json").read_text())
    assert result["status"] == "preserved", result
    assert result["branch"] == f"agent/safety-{jid}"
    heads = sh("git", "ls-remote", "--heads", str(live.origin)).stdout
    assert f"refs/heads/agent/safety-{jid}" in heads
    shown = sh("git", "--git-dir", str(live.origin), "show", f"agent/safety-{jid}:agent-file.txt").stdout
    assert shown.strip() == "work"
    assert sh("git", "--git-dir", str(live.origin), "show", f"agent/safety-{jid}:dirty.txt").stdout.strip() == "wip"


def test_resume_of_a_finished_job_and_prune_with_a_shared_workdir(live):
    first = live.start(live.run_spec("COMMIT"))
    assert live.wait_finished(first) == 5
    second = live.start({"mode": "resume", "prompt": "SLEEP again", "resume_job": first,
                         "repo": {"slug": "o/r"}})
    assert live.wait_for(lambda: "agent started: resume" in live.log_of(second))
    assert (live.jobs / second / "workdir").read_text() == str(live.work / first)
    # Age the first job past the retention time while the resumed job still uses its worktree.
    old = time.time() - 40 * 86400
    os.utime(live.jobs / first, (old, old))
    assert live.cli("status").returncode == 0
    third_spec = live.run_spec("x")
    # `start` prunes in a detached process, at most once per interval: clear the marker the earlier starts left.
    (live.work / ".kr-housekeeping").unlink()
    third = live.start(third_spec)
    live.wait_finished(third)
    assert live.wait_for(lambda: not (live.jobs / first).exists(), 15), "the old job folder was not pruned"
    assert (live.work / first).is_dir(), "prune removed a worktree that a running resume job uses"
    assert "KR_CANCELLED" in cancel(live, second)
    assert live.wait_finished(second, 15) == 143
    assert (live.work / first).is_dir()


def make_bundle(lv, name, ref, content="x"):
    clone = lv.base / f"clone-{name}"
    sh("git", "clone", "-q", str(lv.origin), str(clone))
    (clone / "local.txt").write_text(content)
    sh("git", "add", "local.txt", cwd=clone)
    sh("git", "-c", "user.name=s", "-c", "user.email=s@x", "commit", "-qm", "local", cwd=clone)
    sh("git", "update-ref", ref, "HEAD", cwd=clone)
    key = f"exchange/dev/{name}.bundle"
    sh("git", "bundle", "create", str(lv.base / "bucket" / key.split("/")[-1]), "HEAD", ref, "^origin/main", cwd=clone)
    (lv.base / "bucket" / "exchange" / "dev").mkdir(parents=True, exist_ok=True)
    shutil.move(str(lv.base / "bucket" / f"{name}.bundle"), str(lv.base / "bucket" / key))
    return key


def test_import_bundle_good_and_bad_refs_then_exec(live):
    jid = uid("bundle1")
    key = make_bundle(live, "one", "refs/kr/one")
    spec = {"bundle": {"key": key, "ref": "refs/kr/one"}, "repo": {"slug": "o/r", "remotes": [str(live.origin)]}}
    good = live.cli("import-bundle", jid, stdin=json.dumps(spec))
    out = json.loads(good.stdout)
    assert out["ok"] is True and len(out["commit"]) == 40, good.stdout + good.stderr

    for bad in ("refs/heads/main", "refs/kr/../x", "refs/kr/a.lock", "refs/kr/missing"):
        spec["bundle"]["ref"] = bad
        result = live.cli("import-bundle", uid("bad"), stdin=json.dumps(spec))
        out = json.loads(result.stdout)
        assert out["ok"] is False, (bad, result.stdout)
    spec["bundle"].update(ref="refs/kr/one", key="exchange/someone-else/one.bundle")
    out = json.loads(live.cli("import-bundle", uid("bundle2"), stdin=json.dumps(spec)).stdout)
    assert out["ok"] is False and "exchange prefix" in out["error"]

    # An exec job on the imported commit, in a shared workspace, with a background process.
    command = "cat local.txt; sleep 600 & echo $! > bg.pid"
    started = live.start({"mode": "exec", "command": command, "repo": {"slug": "o/r"}}, jid=jid)
    assert live.wait_finished(started) == 0
    assert "x" in live.log_of(jid)
    bg = int((live.work / "exec-o__r" / "bg.pid").read_text())
    assert live.wait_for(lambda: not alive(bg), 10), "the exec job's background process survived"


def test_timed_out_job_still_saves_its_unpushed_commit(live):
    live.env["KR_JOB_TIMEOUT"] = "3"
    jid = live.start(live.run_spec("COMMIT DIRTY SLEEP"))
    assert live.wait_finished(jid, 25) == 124
    result = json.loads((live.jobs / jid / "result.json").read_text())
    assert result["status"] == "preserved", result
    assert f"refs/heads/{result['branch']}" in sh("git", "ls-remote", "--heads", str(live.origin)).stdout


def test_pushed_branch_is_clean_and_a_later_unpushed_commit_gets_a_wip_branch(live):
    clean = live.start(live.run_spec("BRANCH=one COMMIT PUSH"))
    assert live.wait_finished(clean) == 0
    assert json.loads((live.jobs / clean / "result.json").read_text())["status"] == "clean"
    behind = live.start(live.run_spec("BRANCH=two COMMIT PUSH MORE"), jid=f"j20260109-000000-{secrets.token_hex(3)}")
    # the second commit comes after the push in the fake agent, so origin is one commit behind
    assert live.wait_finished(behind) == 5
    result = json.loads((live.jobs / behind / "result.json").read_text())
    assert result["status"] == "preserved" and result["branch"] == "agent/two-wip", result


def test_resume_rebuilds_a_workspace_that_is_gone(live):
    first = live.start(live.run_spec("COMMIT DIRTY"))
    assert live.wait_finished(first) == 5
    sha = json.loads((live.jobs / first / "result.json").read_text())["sha"]
    sh("git", "worktree", "remove", "--force", str(live.work / first), cwd=live.repos / "o__r.git")
    assert not (live.work / first).exists()
    second = live.start({"mode": "resume", "prompt": "again", "resume_job": first, "repo": {"slug": "o/r"}})
    assert live.wait_finished(second) in (0, 5), live.log_of(second)
    assert f"rebuilt at the work saved on agent/safety-{first}" in live.log_of(second)
    assert sh("git", "rev-parse", "HEAD", cwd=live.work / first).stdout.strip() == sha


def test_resume_of_a_running_job_is_refused_and_recorded(live):
    first = live.start(live.run_spec("SLEEP"))
    assert live.wait_for(lambda: "agent started" in live.log_of(first))
    second = live.start({"mode": "resume", "prompt": "again", "resume_job": first, "repo": {"slug": "o/r"}})
    assert live.wait_finished(second) == 2
    assert "still running" in live.log_of(second)
    assert live.code_of(first) == ""


def test_unpushed_commit_on_a_branch_the_agent_left_is_still_found(live):
    jid = live.start(live.run_spec("SWITCH"))
    assert live.wait_finished(jid) == 5, live.log_of(jid)
    result = json.loads((live.jobs / jid / "result.json").read_text())
    assert result["status"] == "preserved", result
    assert "agent/side" in result["unpushed"]


def test_two_resumes_in_one_chain_do_not_share_a_worktree(live):
    first = live.start(live.run_spec("x"))
    assert live.wait_finished(first) == 0
    second = live.start({"mode": "resume", "prompt": "x", "resume_job": first, "repo": {"slug": "o/r"}})
    assert live.wait_finished(second) == 0
    third = live.start({"mode": "resume", "prompt": "SLEEP", "resume_job": second, "repo": {"slug": "o/r"}})
    assert live.wait_for(lambda: "agent started" in live.log_of(third))
    # third works in first's worktree; a resume of first would put a second agent into it
    fourth = live.start({"mode": "resume", "prompt": "x", "resume_job": first, "repo": {"slug": "o/r"}})
    assert live.wait_finished(fourth) == 2
    assert "agent started" not in live.log_of(fourth)
    assert "already resuming" in live.log_of(fourth)


def test_import_bundle_reports_missing_prerequisites_and_corrupt_bundles(live):
    clone = live.base / "clone-pre"
    sh("git", "clone", "-q", str(live.origin), str(clone))
    for name in ("c1", "c2"):
        (clone / name).write_text(name)
        sh("git", "add", name, cwd=clone)
        sh("git", "-c", "user.name=s", "-c", "user.email=s@x", "commit", "-qm", name, cwd=clone)
    sh("git", "update-ref", "refs/kr/pre", "HEAD", cwd=clone)
    (live.base / "bucket" / "exchange" / "dev").mkdir(parents=True)
    sh("git", "bundle", "create", str(live.base / "bucket" / "exchange" / "dev" / "pre.bundle"), "refs/kr/pre",
       "^HEAD~1", cwd=clone)
    (live.base / "bucket" / "exchange" / "dev" / "bad.bundle").write_text("not a bundle")
    spec = {"bundle": {"key": "exchange/dev/pre.bundle", "ref": "refs/kr/pre"},
            "repo": {"slug": "o/r", "remotes": [str(live.origin)]}}
    out = json.loads(live.cli("import-bundle", uid("pre"), stdin=json.dumps(spec)).stdout)
    assert out["ok"] is False and out["reason"] == "missing-prerequisites"
    spec["bundle"]["key"] = "exchange/dev/bad.bundle"
    out = json.loads(live.cli("import-bundle", uid("pre"), stdin=json.dumps(spec)).stdout)
    assert out["ok"] is False and out["reason"] == "invalid-bundle"


def test_start_many_starts_valid_jobs_and_reports_the_bad_one(live):
    good = live.run_spec("SLEEP")
    ids = [uid("many"), uid("many"), uid("many")]
    items = [{"job": ids[0], "spec": good}, {"job": ids[1], "spec": {"mode": "x"}}, {"job": ids[2], "spec": good}]
    live.started += [i["job"] for i in items]
    out = json.loads(live.cli("start-many", stdin=json.dumps(items)).stdout)
    assert [r["ok"] for r in out["results"]] == [True, False, True]
    assert not (live.jobs / ids[1]).exists()
    for jid in (ids[0], ids[2]):
        assert live.wait_for(lambda jid=jid: "agent started" in live.log_of(jid))
        assert "KR_CANCELLED" in cancel(live, jid)
        assert live.wait_finished(jid, 15) == 143


def test_cancel_and_follow_logs_end_with_the_exit_code(live):
    jid = live.start(live.run_spec("COMMIT SLEEP"))
    assert live.wait_for(lambda jid=jid: "agent started" in live.log_of(jid))
    follower = subprocess.Popen([sys.executable, str(live.base / "driver.py"), "logs", "--follow", jid],
                                stdout=subprocess.PIPE, text=True, env=live.env)
    time.sleep(1)
    assert "KR_CANCELLED" in cancel(live, jid)
    out, _ = follower.communicate(timeout=30)
    assert out.rstrip().endswith("__KR_EXIT__ 143")
    result = json.loads((live.jobs / jid / "result.json").read_text())
    assert result["exit_code"] == 143 and result["status"] == "preserved"


@pytest.mark.skipif(not (shutil.which("tmux") and os.path.exists("/opt/kr/bin/python")),
                    reason="needs tmux and the kr virtual environment")
def test_real_tmux_start_cancel_and_timeout(live):
    """The same start path as production: the runner lives in a tmux session (a private tmux server here)."""
    tmpdir = live.base / "tmux"
    tmpdir.mkdir()
    live.env.update(TMUX_TMPDIR=str(tmpdir), LIVE_REAL_TMUX="1", KR_JOB_TIMEOUT="6")
    live.env.pop("TMUX", None)
    a = live.start(live.run_spec("SLEEP a"))
    assert live.wait_for(lambda: "agent started" in live.log_of(a), 20)
    assert a in sh("tmux", "ls", env=live.env).stdout
    began = time.monotonic()
    assert "KR_CANCELLED" in cancel(live, a)
    assert live.wait_finished(a, 15) == 143
    assert time.monotonic() - began < 4.5
    b = live.start(live.run_spec("SLEEP b"))
    assert live.wait_finished(b, 30) == 124
