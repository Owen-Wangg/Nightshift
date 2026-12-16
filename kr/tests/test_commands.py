"""Tests for the everyday commands (commands.py) with the runtime, S3 and git faked."""

from __future__ import annotations

import base64
import datetime
import io
import json
import re
import tarfile
import time
import types
import zlib
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from botocore.exceptions import ClientError, EndpointConnectionError

from nightshift import commands as c
from nightshift.config import Config, JobRecord, KrError, State

JOB = "j20260101-000000-abcd"


class FakeRemote:
    """Stands in for Remote: records commands and answers from canned replies."""

    def __init__(self, session_id="sess-0123456789", json_replies=None, run_replies=None):
        self.session_id = session_id
        self.json_replies = list(json_replies or [])
        self.run_replies = list(run_replies or [])
        self.commands: list[str] = []
        self.stdin: list[bytes | None] = []
        self.stopped = False
        self._woken = True  # a session that was started; Remote sets it in wake()
        self.stop_result = True
        self.interactive_command = None
        self.woken = 0
        self.old_image = False  # True: `start-many` is an unknown subcommand, as on an older image
        self.start_many_errors: dict[str, str] = {}  # job index -> reason, for start-many results
        self.start_many_calls: list[list[dict]] = []

    def wake(self):
        self.woken += 1

    def run_json(self, command, stdin=None):
        self.commands.append(command)
        self.stdin.append(stdin)
        reply = self.json_replies.pop(0) if self.json_replies else {}
        if isinstance(reply, Exception):
            raise reply
        return reply

    def run(self, command, on_text=None, stdin=None, **_):
        self.commands.append(command)
        if command.endswith("start-many") and not self.run_replies:
            if self.old_image:
                return 2, "kr-remote: error: argument command: invalid choice: 'start-many' (choose from 'start')"
            items = json.loads(stdin)
            self.start_many_calls.append(items)
            results = [{"job": it["job"], "ok": True} if str(n) not in self.start_many_errors else
                       {"job": it["job"], "ok": False, "reason": "x", "error": self.start_many_errors[str(n)]}
                       for n, it in enumerate(items)]
            return 0, json.dumps({"ok": True, "results": results})
        reply = self.run_replies.pop(0) if self.run_replies else (0, "")
        if isinstance(reply, Exception):
            raise reply
        return reply

    def stop(self):
        self.stopped = True
        return self.stop_result

    def interactive(self, command):
        self.interactive_command = command


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path))
    Config(profile=None, region="ca-central-1", prefix="kr", developer="jane-doe", github_user="jane",
           bucket="bkt", runtime_arn="arn:x:runtime/rt-1", stack="kr-dev-jane-doe").save()
    boto = MagicMock()
    monkeypatch.setattr(c, "make_session", lambda *a: boto)
    context = c.Context()
    context.boto_mock = boto
    return context


def use_remote(ctx, monkeypatch, remote):
    monkeypatch.setattr(ctx, "remote", lambda session_id: remote)
    return remote


def add_job(ctx, job_id=JOB, mode="run", session="sess-0123456789"):
    ctx.state.add_job(JobRecord(id=job_id, session=session, mode=mode, repo="o/r", summary="s", started=time.time()))


# ------------------------------------------------------------------ small helpers


def test_new_job_ids_are_unique_and_sortable():
    first, second = c.new_job_id(), c.new_job_id()
    assert first.startswith("j") and first != second


def test_say_writes_to_stderr(capsys):
    c.say("hello")
    assert capsys.readouterr().err == "hello\n"


def test_watch_hint_uses_the_short_id():
    assert c.watch_hint(JOB) == "kr logs abcd"


def test_age_formats_minutes_hours_and_days():
    def stamp(seconds_ago):
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - seconds_ago))

    assert c._age(stamp(5 * 60)) == "5m"
    assert c._age(stamp(5 * 3600)) == "5h"
    assert c._age(stamp(3 * 86400)) == "3d"
    assert c._age("not a time") == "?"


def test_exit_status_for_odd_values():
    assert c.exit_status("running") == 1
    assert c.exit_status("-9") == 137


# ------------------------------------------------------------------ Context


def test_context_needs_a_config(tmp_path, monkeypatch):
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path / "empty"))
    with pytest.raises(KrError, match="ns onboard"):
        c.Context()


def test_work_session_reuses_the_current_session_unless_a_new_one_is_asked_for(ctx):
    first = ctx.work_session()
    assert ctx.work_session().session_id == first.session_id
    assert ctx.work_session(new=True).session_id != first.session_id
    assert State.load().session == ctx.state.session  # saved


def test_remote_is_bound_to_the_developers_runtime(ctx):
    remote = ctx.remote("sess-1")
    assert remote.session_id == "sess-1" and remote.runtime_arn == "arn:x:runtime/rt-1"


def test_tool_session_reuses_a_live_session_without_stopping_it(ctx, monkeypatch):
    ctx.state.touch_session("sess-live")
    live = use_remote(ctx, monkeypatch, FakeRemote("sess-live"))
    with ctx.tool_session() as remote:
        assert remote is live
    assert not live.stopped


def test_tool_session_starts_and_stops_a_short_lived_one_when_nothing_is_live(ctx, monkeypatch):
    temporary = use_remote(ctx, monkeypatch, FakeRemote("sess-temp"))
    temporary.stop = MagicMock(side_effect=RuntimeError("already gone"))
    with ctx.tool_session() as remote:
        assert remote is temporary
    temporary.stop.assert_called_once()


def test_tool_session_warns_when_the_short_lived_one_cannot_be_stopped(ctx, monkeypatch, capsys):
    temporary = use_remote(ctx, monkeypatch, FakeRemote("sess-temp-123456"))
    temporary.stop = MagicMock(side_effect=RuntimeError("denied"))
    with ctx.tool_session():
        pass
    err = capsys.readouterr().err
    assert "denied" in err and "kr stop --session sess-temp-123456" in err


def test_tool_session_skips_stop_and_says_nothing_when_the_session_never_started(ctx, monkeypatch, capsys):
    temporary = use_remote(ctx, monkeypatch, FakeRemote("sess-temp-123456"))
    temporary._woken = False  # the wake failed, for example offline
    temporary.stop = MagicMock(side_effect=RuntimeError("offline"))
    with pytest.raises(c.KrError), ctx.tool_session():
        raise c.KrError("no network")
    temporary.stop.assert_not_called()
    assert "short-lived" not in capsys.readouterr().err


def test_tool_session_stops_the_short_lived_one_when_the_lookup_fails(ctx, monkeypatch):
    temporary = use_remote(ctx, monkeypatch, FakeRemote("sess-temp"))
    with pytest.raises(c.KrError), ctx.tool_session():
        raise c.KrError("boom")
    assert temporary.stopped


def test_job_session_stops_a_stale_session_when_the_lookup_fails(ctx, monkeypatch):
    stale = use_remote(ctx, monkeypatch, FakeRemote("sess-old"))
    with pytest.raises(KrError), ctx.job_session("sess-old"):
        raise KrError("gone")
    assert stale.stopped


def test_job_session_never_stops_a_session_that_may_still_run_other_jobs(ctx, monkeypatch):
    # Job started 3 hours ago, kr unused for hours: the session stays alive through the health check.
    add_job(ctx, session="sess-busy")
    ctx.state.jobs[-1].started = time.time() - 3 * 3600
    ctx.state.track_session("sess-busy", "run", time.time() - 3 * 3600)
    ctx.state.sessions[-1].last_used = time.time() - 2 * 3600
    ctx.state.save()
    busy = use_remote(ctx, monkeypatch, FakeRemote("sess-busy"))
    with pytest.raises(KrError), ctx.job_session("sess-busy"):
        raise KrError("job_workdir timed out")
    assert not busy.stopped


def test_job_session_stops_a_session_past_the_eight_hour_cap(ctx, monkeypatch):
    add_job(ctx, session="sess-dead")
    ctx.state.jobs[-1].started = time.time() - 9 * 3600
    dead = use_remote(ctx, monkeypatch, FakeRemote("sess-dead"))
    with pytest.raises(KrError), ctx.job_session("sess-dead"):
        raise KrError("gone")
    assert dead.stopped


def test_tool_session_reuses_a_preferred_session_that_may_still_be_up(ctx, monkeypatch):
    # Not fresh in local state (idle for 2 h) but a job started 3 h ago may still run there.
    add_job(ctx, session="sess-busy")
    ctx.state.jobs[-1].started = time.time() - 3 * 3600
    ctx.state.track_session("sess-busy", "run", time.time() - 3 * 3600)
    ctx.state.sessions[-1].last_used = time.time() - 2 * 3600
    ctx.state.save()
    made = []
    monkeypatch.setattr(ctx, "remote", lambda sid: made.append(sid) or FakeRemote(sid))
    with ctx.tool_session("sess-busy") as remote:
        assert remote.session_id == "sess-busy"
    assert made == ["sess-busy"] and not remote.stopped


def test_tool_session_starts_a_short_lived_one_for_a_preferred_session_past_the_cap(ctx, monkeypatch):
    add_job(ctx, session="sess-dead")
    ctx.state.jobs[-1].started = time.time() - 9 * 3600
    made = {}
    monkeypatch.setattr(ctx, "remote", lambda sid: made.setdefault(sid, FakeRemote(sid)))
    with ctx.tool_session("sess-dead") as remote:
        assert remote.session_id != "sess-dead"
    assert remote.stopped


def test_job_session_leaves_the_live_session_running_when_the_lookup_fails(ctx, monkeypatch):
    ctx.state.touch_session("sess-live")
    live = use_remote(ctx, monkeypatch, FakeRemote("sess-live"))
    with pytest.raises(KrError), ctx.job_session("sess-live"):
        raise KrError("gone")
    assert not live.stopped


def test_record_saves_the_job_and_truncates_the_summary(ctx):
    ctx.record(JOB, "sess", "run", "o/r", "x" * 500)
    assert [len(j.summary) for j in State.load().jobs] == [120]


def test_s3_client_comes_from_the_session(ctx):
    assert ctx.s3() is ctx.boto_mock.client.return_value
    ctx.boto_mock.client.assert_called_with("s3")


# ------------------------------------------------------------------ legacy output


def test_follow_legacy_gives_up_when_the_connection_keeps_failing(monkeypatch):
    class Dead:
        def run(self, command, on_text=None, **_):
            raise KrError("closed")

    monkeypatch.setattr(c, "_MAX_RECONNECTS", 2)
    with pytest.raises(KrError, match="closed"):
        c.follow_legacy(Dead(), "job-1", True, 0)


def test_follow_legacy_does_not_retry_when_not_following():
    class Dead:
        def run(self, command, on_text=None, **_):
            raise KrError("closed")

    with pytest.raises(KrError, match="closed"):
        c.follow_legacy(Dead(), "job-1", False, 0)


def test_follow_legacy_reports_output_that_never_got_an_exit_line():
    class NoExit:
        def run(self, command, on_text=None, **_):
            on_text("partial\n")
            return 0, ""

    with pytest.raises(KrError, match="Lost the output"):
        c.follow_legacy(NoExit(), "job-1", False, 0)


def test_follow_gives_up_after_too_many_attempts_without_progress(monkeypatch):
    class Silent:
        def run(self, command, on_text=None, **_):
            raise KrError("closed")

    monkeypatch.setattr(c, "_MAX_RECONNECTS", 1)
    with pytest.raises(KrError, match="closed"):
        c.follow(Silent(), "job-1")


def test_follow_without_a_remote_error_says_where_to_look(monkeypatch):
    class Silent:
        def run(self, command, on_text=None, **_):
            return 0, ""

    monkeypatch.setattr(c, "_MAX_RECONNECTS", 1)
    with pytest.raises(KrError, match="kr logs job-1"):
        c.follow(Silent(), "job-1", keep_following=False)


def test_exit_filter_finish_flushes_a_partial_line(capsys):
    flt = c.ExitFilter()
    flt.feed("no newline")
    flt.finish()
    assert capsys.readouterr().out == "no newline" and flt.exit is None


# ------------------------------------------------------------------ run / resume


def test_resolve_repo_rejects_a_bad_argument(ctx):
    with pytest.raises(KrError, match="owner/name"):
        c.resolve_repo(ctx, "https://example.com/x/y")


def test_resolve_repo_uses_the_argument_and_the_configured_github_user(ctx):
    spec = c.resolve_repo(ctx, "upstream-owner/app")
    assert spec.slug == "jane/app" or spec.slug.endswith("/app")


def test_run_in_the_background_starts_the_job_and_records_it(ctx, monkeypatch, capsys):
    remote = use_remote(ctx, monkeypatch, FakeRemote())
    assert c.cmd_run(ctx, "Fix it", "o/r", "main", "model-x", True, False, engine="kiro") == 0
    spec = json.loads(remote.stdin[0])
    assert spec["mode"] == "run" and spec["prompt"] == "Fix it" and spec["base"] == "main"
    assert spec["model"] == "model-x" and remote.commands[0].startswith("/app/kr-remote start j")
    assert State.load().jobs[-1].mode == "run"
    assert "Running in the background" in capsys.readouterr().err


def test_run_records_protect_tests_in_the_spec_only_when_asked(ctx, monkeypatch):
    remote = use_remote(ctx, monkeypatch, FakeRemote())
    assert c.cmd_run(ctx, "Fix it", "o/r", None, None, True, False) == 0
    assert c.cmd_run(ctx, "Fix it", "o/r", None, None, True, False, True) == 0
    assert [json.loads(raw)["protect_tests"] for raw in remote.stdin] == [False, True]


def test_run_rejects_an_empty_prompt_before_touching_aws(ctx):
    with pytest.raises(KrError, match="prompt is empty"):
        c.cmd_run(ctx, "  ", None, None, None, False, False)


def test_run_follows_the_job_and_returns_its_exit_code(ctx, monkeypatch, capsys):
    use_remote(ctx, monkeypatch, FakeRemote())
    monkeypatch.setattr(c, "follow", lambda remote, job_id: "0")
    assert c.cmd_run(ctx, "Fix it", "o/r", None, None, False, False) == 0
    assert "kr resume" in capsys.readouterr().err


def test_a_failed_job_does_not_suggest_a_follow_up(ctx, monkeypatch, capsys):
    use_remote(ctx, monkeypatch, FakeRemote())
    monkeypatch.setattr(c, "follow", lambda remote, job_id: "2")
    assert c.cmd_run(ctx, "Fix it", "o/r", None, None, False, False) == 2
    assert "kr resume" not in capsys.readouterr().err


def test_ctrl_c_while_watching_leaves_the_job_running(ctx, monkeypatch, capsys):
    use_remote(ctx, monkeypatch, FakeRemote())

    def interrupted(remote, job_id):
        raise KeyboardInterrupt

    monkeypatch.setattr(c, "follow", interrupted)
    assert c.cmd_run(ctx, "Fix it", "o/r", None, None, False, False) == 130
    assert "still running" in capsys.readouterr().err


def test_job_workdir_returns_the_last_line():
    assert c.job_workdir(FakeRemote(run_replies=[(0, "noise\n/work/j1\n")]), "j1") == "/work/j1"


def test_job_workdir_reports_the_runtimes_error_message():
    remote = FakeRemote(run_replies=[(1, 'oops {"error": "workspace removed"}')])
    with pytest.raises(KrError, match="workspace removed"):
        c.job_workdir(remote, "j1")


def test_job_workdir_has_a_fallback_when_the_error_is_not_json():
    with pytest.raises(KrError, match="session has probably ended"):
        c.job_workdir(FakeRemote(run_replies=[(1, "{broken")]), "j1")


def test_resume_continues_the_previous_job_in_its_session(ctx, monkeypatch):
    add_job(ctx)
    remote = use_remote(ctx, monkeypatch, FakeRemote(run_replies=[(0, "/work/j1\n")]))
    assert c.cmd_resume(ctx, "abcd", "Also add tests", None, True) == 0
    spec = json.loads(remote.stdin[0])
    assert spec["mode"] == "resume" and spec["resume_job"] == JOB and spec["repo"] == {"slug": "o/r"}
    assert State.load().jobs[-1].mode == "resume"


def test_resume_records_protect_tests_in_the_spec(ctx, monkeypatch):
    add_job(ctx)
    remote = use_remote(ctx, monkeypatch, FakeRemote(run_replies=[(0, "/work/j1\n"), (0, "/work/j1\n")]))
    assert c.cmd_resume(ctx, "abcd", "more", None, True) == 0
    assert c.cmd_resume(ctx, "abcd", "more", None, True, True) == 0
    assert [json.loads(raw)["protect_tests"] for raw in remote.stdin] == [False, True]


def test_resume_refuses_exec_jobs_and_empty_prompts(ctx):
    add_job(ctx, mode="exec")
    with pytest.raises(KrError, match="can't be resumed"):
        c.cmd_resume(ctx, "abcd", "more", None, True)
    with pytest.raises(KrError, match="prompt is empty"):
        c.cmd_resume(ctx, "abcd", "", None, True)


def test_resume_starts_in_a_new_session_when_the_old_one_is_gone(ctx, monkeypatch, capsys):
    add_job(ctx, session="sess-old")
    ctx.state.jobs[-1].started = 0.0  # no evidence the session is up (kr does not know it is gone either): probe it
    old = FakeRemote("sess-old", run_replies=[(1, 'x {"error": "job j has no workspace on this session"}')])
    new = FakeRemote("sess-new")
    remotes = {"sess-old": old}
    monkeypatch.setattr(ctx, "remote", lambda session_id: remotes.get(session_id, new))
    assert c.cmd_resume(ctx, "abcd", "more", None, True) == 0
    assert old.stopped  # the lookup session is not left running
    assert old.stdin == [] and len(new.stdin) == 1
    spec = json.loads(new.stdin[0])
    assert spec["mode"] == "resume" and spec["resume_job"] == JOB
    err = capsys.readouterr().err
    assert "has no workspace on this session" in err and "Starting in a new session" in err
    assert State.load().jobs[-1].mode == "resume" and State.load().jobs[-1].session != "sess-old"


def test_resume_still_fails_on_errors_other_than_a_missing_workspace(ctx, monkeypatch):
    add_job(ctx, session="sess-old")

    class Broken(FakeRemote):
        def run(self, *a, **k):
            raise KrError("connection lost")

    use_remote(ctx, monkeypatch, Broken("sess-old"))
    with pytest.raises(KrError, match="connection lost"):
        c.cmd_resume(ctx, "abcd", "more", None, True)


def test_job_workdir_raises_workspace_gone_for_a_missing_workspace():
    with pytest.raises(c.WorkspaceGone):
        c.job_workdir(FakeRemote(run_replies=[(1, "")]), "j1")


# ------------------------------------------------------------------ exec


class FakeSnapshot:
    def __init__(self, tmp_path, kind):
        self.path = tmp_path / f"{kind}.bundle"
        self.path.write_bytes(b"data")
        self.kind, self.size, self.ref = kind, 4, "HEAD"


@pytest.fixture
def snapshots(tmp_path, monkeypatch):
    kinds: list[str] = []

    def fake(root, kind="changes"):
        kinds.append(kind)
        return FakeSnapshot(tmp_path, kind)

    monkeypatch.setattr(c, "snapshot_bundle", fake)
    return kinds


def ok_reply():
    return 0, json.dumps({"ok": True})


def refused(reason, detail=None):
    return 1, "noise\n" + json.dumps({"ok": False, "reason": reason, "detail": detail})


def test_import_changes_does_not_upload_bigger_bundles_for_an_unrelated_failure(ctx, snapshots):
    remote = FakeRemote(run_replies=[refused("internal", "boom")])
    with pytest.raises(KrError, match="boom"):
        c._import_changes(ctx, remote, Path("."), JOB, {"slug": "o/r"}, history=False)
    assert snapshots == ["changes"]


def test_import_changes_rejects_output_without_json(ctx, snapshots):
    with pytest.raises(KrError, match="Unexpected output"):
        c._import_changes(ctx, FakeRemote(run_replies=[(1, "Traceback")]), Path("."), JOB, {"slug": "o/r"}, history=False)


def test_import_changes_stops_at_the_first_bundle_the_runtime_accepts(ctx, snapshots):
    remote = FakeRemote(run_replies=[ok_reply()])
    c._import_changes(ctx, remote, Path("."), JOB, {"slug": "o/r"}, history=False)
    assert snapshots == ["changes"]
    ctx.boto_mock.client.return_value.upload_file.assert_called_once()


def test_import_changes_falls_back_to_bigger_bundles(ctx, snapshots, capsys):
    remote = FakeRemote(run_replies=[refused("missing-prerequisites"), refused("invalid-bundle"), ok_reply()])
    c._import_changes(ctx, remote, Path("."), JOB, {"slug": "o/r"}, history=False)
    assert snapshots == ["changes", "history", "files"]
    err = capsys.readouterr().err
    assert "couldn't fetch the commits" in err and "couldn't use that bundle" in err


def test_import_changes_with_history_skips_the_small_bundle(ctx, snapshots):
    remote = FakeRemote(run_replies=[ok_reply()])
    c._import_changes(ctx, remote, Path("."), JOB, {"slug": "o/r"}, history=True)
    assert snapshots == ["history"]


def test_import_changes_fails_when_even_the_files_are_refused(ctx, snapshots):
    remote = FakeRemote(run_replies=[refused("invalid-bundle", "disk full")] * 3)
    with pytest.raises(KrError, match="disk full"):
        c._import_changes(ctx, remote, Path("."), JOB, {"slug": "o/r"}, history=False)


def test_import_changes_skips_a_kind_the_snapshot_already_upgraded_to(ctx, tmp_path, monkeypatch):
    kinds = []

    def upgrading(root, kind="changes"):
        kinds.append(kind)
        return FakeSnapshot(tmp_path, "history")  # always returns history, even when "changes" was asked for

    monkeypatch.setattr(c, "snapshot_bundle", upgrading)
    remote = FakeRemote(run_replies=[refused("invalid-bundle"), refused("invalid-bundle")])
    with pytest.raises(KrError):
        c._import_changes(ctx, remote, Path("."), JOB, {"slug": "o/r"}, history=False)
    assert kinds == ["changes", "files"]


def test_exec_repo_falls_back_to_a_local_name_outside_github(ctx, tmp_path, monkeypatch):
    def not_github(user, root=None):
        raise KrError("no remote")

    monkeypatch.setattr(c, "detect_repo", not_github)
    monkeypatch.setattr(c, "github_remote_urls", lambda root: [])
    folder = tmp_path / "my repo"
    folder.mkdir()
    assert c._exec_repo(ctx, folder) == {"slug": "local/my-repo", "upstream": None, "remotes": []}


def test_exec_repo_uses_the_detected_repository(ctx, monkeypatch):
    monkeypatch.setattr(c, "detect_repo", lambda user, root=None: types.SimpleNamespace(slug="jane/app",
                                                                                    upstream="o/app"))
    monkeypatch.setattr(c, "github_remote_urls", lambda root: ["https://github.com/o/app.git"])
    assert c._exec_repo(ctx, Path("."))["slug"] == "jane/app"


@pytest.fixture
def exec_setup(ctx, monkeypatch):
    monkeypatch.setattr(c, "repo_root", lambda: Path("."))
    monkeypatch.setattr(c, "_exec_repo", lambda ctx_, root: {"slug": "o/r", "upstream": None, "remotes": []})
    monkeypatch.setattr(c, "_import_changes", lambda *a: None)
    return use_remote(ctx, monkeypatch, FakeRemote())


def test_exec_rejects_an_empty_command(ctx):
    with pytest.raises(KrError, match="command is empty"):
        c.cmd_exec(ctx, " ", False, False, [], False)


def test_exec_in_the_background_prints_how_to_fetch_files(ctx, exec_setup, capsys):
    assert c.cmd_exec(ctx, "make", True, False, ["out/a.txt"], False) == 0
    err = capsys.readouterr().err
    assert "kr logs" in err and "kr fetch out/a.txt" in err
    assert json.loads(exec_setup.stdin[-1])["mode"] == "exec"


def test_exec_returns_the_command_exit_code_and_fetches_files(ctx, exec_setup, monkeypatch):
    fetched = []
    monkeypatch.setattr(c, "follow", lambda remote, job_id: "4")
    monkeypatch.setattr(c, "_fetch", lambda *a: fetched.append(a[3]))
    assert c.cmd_exec(ctx, "make", False, False, ["out"], False) == 4
    assert fetched == [["out"]]


def test_exec_reports_a_failed_download_without_hiding_success(ctx, exec_setup, monkeypatch, capsys):
    monkeypatch.setattr(c, "follow", lambda remote, job_id: "0")

    def broken(*a):
        raise KrError("no such file")

    monkeypatch.setattr(c, "_fetch", broken)
    assert c.cmd_exec(ctx, "make", False, False, ["out"], False) == 3
    assert "Couldn't download out" in capsys.readouterr().err


def test_ctrl_c_while_exec_is_watching_leaves_the_command_running(ctx, exec_setup, monkeypatch):
    def interrupted(remote, job_id):
        raise KeyboardInterrupt

    monkeypatch.setattr(c, "follow", interrupted)
    assert c.cmd_exec(ctx, "make", False, False, [], False) == 130


# ------------------------------------------------------------------ logs / status


class FakeS3:
    """Stands in for the boto3 S3 client: a dict of key -> text, or an error code for every call."""

    def __init__(self, objects=None, error_code=None):
        self.objects = objects or {}
        self.error_code = error_code
        self.gets: list[str] = []
        self.sizes: dict[str, int] = {}  # key -> ContentLength for head_object
        self.modified = None  # epoch seconds reported as LastModified of every object

    def _fail(self, op):
        raise ClientError({"Error": {"Code": self.error_code, "Message": "x"}}, op)

    def get_object(self, Bucket, Key, Range=None):
        self.gets.append(Key)
        if self.error_code:
            self._fail("GetObject")
        if Key not in self.objects:
            raise ClientError({"Error": {"Code": "NoSuchKey", "Message": "x"}}, "GetObject")
        data = self.objects[Key].encode()
        if Range is not None:  # "bytes=start-" or "bytes=start-end"
            start, _, end = Range.removeprefix("bytes=").partition("-")
            data = data[int(start):int(end) + 1 if end else None]
        reply = {"Body": io.BytesIO(data)}
        if self.modified is not None:
            reply["LastModified"] = datetime.datetime.fromtimestamp(self.modified, datetime.timezone.utc)
        return reply

    def head_object(self, Bucket, Key):
        if self.error_code:
            self._fail("HeadObject")
        if self.objects and Key not in self.objects and Key not in self.sizes:  # like S3: a missing key is a 404
            raise ClientError({"Error": {"Code": "404", "Message": "x"}}, "HeadObject")
        return {"ContentLength": self.sizes.get(Key, 1)}

    def get_paginator(self, name):
        fake = self

        class Paginator:
            def paginate(self, Bucket, Prefix, Delimiter):
                if fake.error_code:
                    fake._fail("ListObjectsV2")
                names = sorted({k[len(Prefix):].split("/")[0] for k in fake.objects if k.startswith(Prefix)})
                yield {"CommonPrefixes": [{"Prefix": f"{Prefix}{n}/"} for n in names]}

        return Paginator()


BASE = "agents/users/jane-doe/jobs/"


def s3_job(job_id, code=None, beat=None, started=None, mode="run", summary="do it"):
    stamp = started or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 600))
    files = {"spec.json": json.dumps({"mode": mode, "repo": {"slug": "o/r"}, "prompt": summary}),
             "started_at": stamp, "output.log": f"log of {job_id}\n"}
    if code is not None:
        files["exit_code"] = str(code)
    if beat is not None:
        files["heartbeat"] = str(int(beat))
    return {f"{BASE}{job_id}/{name}": text for name, text in files.items()}


def use_s3(ctx, monkeypatch, fake):
    monkeypatch.setattr(ctx, "s3", lambda: fake)
    return fake


def no_session(*a, **k):
    raise AssertionError("must not start a session")


def test_logs_of_a_finished_job_come_from_s3_without_a_session(ctx, monkeypatch, capsys):
    add_job(ctx)
    use_s3(ctx, monkeypatch, FakeS3(s3_job(JOB, code=3)))
    monkeypatch.setattr(ctx, "tool_session", no_session)
    assert c.cmd_logs(ctx, None, True) == 3
    assert capsys.readouterr().out == f"log of {JOB}\n"


def test_logs_of_a_running_job_use_the_session(ctx, monkeypatch, capsys):
    add_job(ctx)
    use_s3(ctx, monkeypatch, FakeS3(s3_job(JOB, beat=time.time())))
    use_remote(ctx, monkeypatch, FakeRemote())
    monkeypatch.setattr(c, "follow", lambda r, job_id, keep_following: "running")
    assert c.cmd_logs(ctx, None, True) == 0
    assert "Still running" in capsys.readouterr().err


def test_logs_just_after_the_exit_wait_for_the_rest_of_the_log(ctx, monkeypatch, capsys):
    add_job(ctx)
    fake = FakeS3(s3_job(JOB, code=0))
    fake.modified = time.time() - 2  # the exit code was written two seconds ago
    log_key = f"{BASE}{JOB}/output.log"
    fake.objects[log_key] = "first\n"
    use_s3(ctx, monkeypatch, fake)
    sleeps = []

    def sleep(seconds):
        sleeps.append(seconds)
        fake.objects[log_key] = "first\nlast\n"

    monkeypatch.setattr(c.time, "sleep", sleep)
    assert c.cmd_logs(ctx, None, True) == 0
    assert capsys.readouterr().out == "first\nlast\n" and len(sleeps) == 2


def test_logs_just_after_the_exit_warn_when_the_log_keeps_growing(ctx, monkeypatch, capsys):
    add_job(ctx)
    fake = FakeS3(s3_job(JOB, code=0))
    fake.modified = time.time() - 2
    use_s3(ctx, monkeypatch, fake)
    size = []

    def grow(seconds):
        size.append(1)
        fake.objects[f"{BASE}{JOB}/output.log"] = "x" * len(size)

    monkeypatch.setattr(c.time, "sleep", grow)
    assert c.cmd_logs(ctx, None, True) == 0
    assert "log was still being copied" in capsys.readouterr().err


def test_logs_of_a_job_that_ended_long_ago_do_not_wait(ctx, monkeypatch):
    add_job(ctx)
    fake = FakeS3(s3_job(JOB, code=0))
    fake.modified = time.time() - 3600
    use_s3(ctx, monkeypatch, fake)
    monkeypatch.setattr(c.time, "sleep", lambda s: pytest.fail("must not wait"))
    assert c.cmd_logs(ctx, None, True) == 0


def test_logs_fall_back_to_the_session_when_s3_denies_access(ctx, monkeypatch, capsys):
    add_job(ctx)
    use_s3(ctx, monkeypatch, FakeS3(error_code="AccessDenied"))
    use_remote(ctx, monkeypatch, FakeRemote())
    monkeypatch.setattr(c, "follow", lambda r, job_id, keep_following: "0")
    assert c.cmd_logs(ctx, None, True) == 0
    assert "Couldn't read the log from S3" in capsys.readouterr().err


def test_logs_fall_back_when_the_log_object_is_missing(ctx, monkeypatch, capsys):
    add_job(ctx)
    objects = {k: v for k, v in s3_job(JOB, code=0).items() if not k.endswith("output.log")}
    use_s3(ctx, monkeypatch, FakeS3(objects))
    use_remote(ctx, monkeypatch, FakeRemote())
    monkeypatch.setattr(c, "follow", lambda r, job_id, keep_following: "0")
    assert c.cmd_logs(ctx, None, True) == 0
    assert "isn't in S3 yet" in capsys.readouterr().err



def test_logs_reports_a_job_that_is_still_running(ctx, monkeypatch, capsys):
    add_job(ctx)
    use_s3(ctx, monkeypatch, FakeS3())
    use_remote(ctx, monkeypatch, FakeRemote())
    monkeypatch.setattr(c, "follow", lambda remote, job_id, keep_following: "running")
    assert c.cmd_logs(ctx, None, False) == 0
    assert "Still running" in capsys.readouterr().err


def test_logs_explains_a_job_whose_session_ended(ctx, monkeypatch, capsys):
    add_job(ctx)
    use_s3(ctx, monkeypatch, FakeS3())
    use_remote(ctx, monkeypatch, FakeRemote())
    monkeypatch.setattr(c, "follow", lambda remote, job_id, keep_following: "stopped")
    assert c.cmd_logs(ctx, "abcd", True) == 125
    assert "session ended" in capsys.readouterr().err


def test_logs_without_any_job_is_a_clear_error(ctx):
    with pytest.raises(KrError, match="No jobs"):
        c.cmd_logs(ctx, None, True)


def test_ctrl_c_in_logs_returns_130(ctx, monkeypatch):
    add_job(ctx)
    use_s3(ctx, monkeypatch, FakeS3())
    use_remote(ctx, monkeypatch, FakeRemote())

    def interrupted(*a, **k):
        raise KeyboardInterrupt

    monkeypatch.setattr(c, "follow", interrupted)
    assert c.cmd_logs(ctx, None, True) == 130


def test_status_with_no_jobs(ctx, monkeypatch, capsys):
    use_s3(ctx, monkeypatch, FakeS3())
    use_remote(ctx, monkeypatch, FakeRemote(json_replies=[[]]))
    assert c.cmd_status(ctx) == 0
    assert "No jobs yet" in capsys.readouterr().err


def test_status_prints_a_table_and_mentions_a_live_session(ctx, monkeypatch, capsys):
    ctx.state.touch_session("sess-live-123456")
    started = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 600))
    jobs = [{"id": JOB, "state": "finished:0", "mode": "run", "started_at": started, "repo": "o/r",
             "summary": "multi\nline   summary"}]
    use_remote(ctx, monkeypatch, FakeRemote("sess-live-123456", json_replies=[jobs]))
    assert c.cmd_status(ctx) == 0
    captured = capsys.readouterr()
    assert "abcd" in captured.out and "exit 0" in captured.out and "multi line summary" in captured.out
    assert "probably still running" in captured.err


def test_status_without_a_session_reads_s3_and_derives_states(ctx, monkeypatch, capsys):
    now = time.time()
    objects = {}
    objects.update(s3_job("j20260101-000000-aaaa", code=0))
    objects.update(s3_job("j20260102-000000-bbbb", beat=now - 10))
    objects.update(s3_job("j20260103-000000-cccc", beat=now - 500))
    objects.update(s3_job("j20260104-000000-dddd"))
    use_s3(ctx, monkeypatch, FakeS3(objects))
    monkeypatch.setattr(ctx, "tool_session", no_session)
    assert c.cmd_status(ctx) == 0
    out = capsys.readouterr()
    rows = {line.split()[0]: line for line in out.out.splitlines()[1:]}
    assert "exit 0" in rows["aaaa"] and "running" in rows["bbbb"]
    # S3 alone cannot tell a stopped job from a lagging copy, so an old heartbeat reads "stale".
    assert "stale" in rows["cccc"] and "stale" in rows["dddd"]
    assert "S3 copy" in out.err and "short time" in out.err and "kr logs <job>" in out.err


def test_status_from_s3_lists_the_newest_twenty_first(ctx, monkeypatch, capsys):
    objects = {}
    for day in range(1, 26):
        stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - (30 - day) * 3600))
        objects.update(s3_job(f"j202601{day:02d}-000000-{day:04d}", code=0, started=stamp))
    fake = use_s3(ctx, monkeypatch, FakeS3(objects))
    assert c.cmd_status(ctx) == 0
    lines = capsys.readouterr().out.splitlines()[1:]
    ids = [line.split()[0] for line in lines if line.split()[0] != "Today:"]   # the cost total shows only when a job ended today (UTC)
    assert ids == [f"{day:04d}" for day in range(25, 5, -1)]
    assert not any("j20260105" in key for key in fake.gets)


def test_status_reads_s3_first_even_when_a_session_is_fresh(ctx, monkeypatch, capsys):
    ctx.state.touch_session("sess-live-123456")
    fake = use_s3(ctx, monkeypatch, FakeS3(s3_job(JOB, code=0)))
    remote = use_remote(ctx, monkeypatch, FakeRemote("sess-live-123456", json_replies=[[]]))
    assert c.cmd_status(ctx) == 0
    assert fake.gets and remote.commands == []


def test_status_falls_back_to_the_session_when_s3_denies_access(ctx, monkeypatch, capsys):
    use_s3(ctx, monkeypatch, FakeS3(s3_job(JOB, code=0), error_code="AccessDenied"))
    remote = use_remote(ctx, monkeypatch, FakeRemote(json_replies=[[]]))
    assert c.cmd_status(ctx) == 0
    err = capsys.readouterr().err
    assert "Couldn't read job state from S3" in err and "No jobs yet" in err
    assert remote.commands == [f"{c.KR_REMOTE} status"]


# ------------------------------------------------------------------ fetch


def make_archive(path: Path, members: dict[str, bytes], link: str | None = None) -> None:
    with tarfile.open(path, "w:gz") as tar:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        if link:
            info = tarfile.TarInfo(link)
            info.type = tarfile.SYMTYPE
            info.linkname = "/etc/passwd"
            tar.addfile(info)


def stub_download(ctx, members, link=None):
    s3 = ctx.boto_mock.client.return_value
    s3.download_file.side_effect = lambda bucket, key, target: make_archive(Path(target), members, link)
    return s3


def test_fetch_downloads_extracts_and_removes_the_archive_from_s3(ctx, tmp_path, capsys):
    s3 = stub_download(ctx, {"out/a.txt": b"hello"})
    remote = FakeRemote(json_replies=[{"bytes": 2048, "missing": ["nope.txt"]}])
    c._fetch(ctx, remote, JOB, ["out\\a.txt", "/abs/b"], tmp_path / "dest")
    assert (tmp_path / "dest" / "out" / "a.txt").read_bytes() == b"hello"
    s3.delete_object.assert_called_once()
    assert "out/a.txt /abs/b" in remote.commands[0]  # backslashes become slashes, absolute paths stay
    err = capsys.readouterr().err
    assert "Downloaded 2 KB" in err and "not found: nope.txt" in err


def test_fetch_survives_a_failed_cleanup_in_s3(ctx, tmp_path):
    s3 = stub_download(ctx, {"a": b"1"})
    s3.delete_object.side_effect = RuntimeError("denied")
    c._fetch(ctx, FakeRemote(json_replies=[{}]), JOB, ["a"], tmp_path)
    assert (tmp_path / "a").exists()


def legacy_tarfile(monkeypatch):
    """Make commands.py see the tarfile module as on Python < 3.12: no data_filter, everything else real."""

    class OldTarfile:
        def __getattr__(self, name):
            if name == "data_filter":
                raise AttributeError(name)
            return getattr(tarfile, name)

    monkeypatch.setattr(c, "tarfile", OldTarfile())


def test_fetch_refuses_paths_that_escape_the_destination(ctx, tmp_path, monkeypatch):
    # The pre-3.12 branch does its own checks; force it here whatever Python runs the tests.
    legacy_tarfile(monkeypatch)
    stub_download(ctx, {"../evil.txt": b"x"})
    with pytest.raises(KrError, match="unsafe path"):
        c._fetch(ctx, FakeRemote(json_replies=[{}]), JOB, ["a"], tmp_path / "dest")
    assert not (tmp_path / "evil.txt").exists()


def test_fetch_refuses_links_in_the_legacy_branch(ctx, tmp_path, monkeypatch):
    legacy_tarfile(monkeypatch)
    stub_download(ctx, {"ok": b"x"}, link="sneaky")
    with pytest.raises(KrError, match="unsafe path"):
        c._fetch(ctx, FakeRemote(json_replies=[{}]), JOB, ["a"], tmp_path / "dest")


def test_fetch_extracts_safe_archives_in_the_legacy_branch(ctx, tmp_path, monkeypatch):
    legacy_tarfile(monkeypatch)
    stub_download(ctx, {"dir/ok.txt": b"x"})
    c._fetch(ctx, FakeRemote(json_replies=[{}]), JOB, ["a"], tmp_path / "dest")
    assert (tmp_path / "dest" / "dir" / "ok.txt").exists()


def test_cmd_fetch_uses_the_job_session_for_workspace_files(ctx, monkeypatch):
    add_job(ctx)
    seen = []
    monkeypatch.setattr(c, "_fetch", lambda ctx_, remote, job_id, paths, dest: seen.append((job_id, paths, dest)))
    use_remote(ctx, monkeypatch, FakeRemote())
    assert c.cmd_fetch(ctx, ["src/a.txt"], None, "out") == 0
    assert c.cmd_fetch(ctx, ["/home/agent/log"], "abcd", "out") == 0
    assert seen == [(JOB, ["src/a.txt"], Path("out")), (JOB, ["/home/agent/log"], Path("out"))]


# ------------------------------------------------------------------ attach / stop / sh


def test_attach_to_a_job_opens_tmux_in_its_workspace(ctx, monkeypatch, capsys):
    add_job(ctx)
    remote = use_remote(ctx, monkeypatch, FakeRemote(run_replies=[(0, "/work/my job\n")]))
    assert c.cmd_attach(ctx, "abcd", False) == 0
    assert "attach-abcd" in remote.interactive_command and "'/work/my job'" in remote.interactive_command
    assert "kr attach --job abcd" in capsys.readouterr().err


def test_attach_without_a_job_uses_the_work_session(ctx, monkeypatch, capsys):
    remote = use_remote(ctx, monkeypatch, FakeRemote())
    assert c.cmd_attach(ctx, None, True) == 0
    assert remote.interactive_command == "tmux new-session -A -s kiro /app/run.sh"
    assert capsys.readouterr().err.rstrip().endswith("kr attach")


def test_stop_without_a_session_says_so(ctx, capsys):
    assert c.cmd_stop(ctx, None) == 0
    assert "No current session" in capsys.readouterr().err


def test_stop_ends_the_session_and_forgets_it(ctx, monkeypatch, capsys):
    ctx.state.touch_session("sess-current-1")
    remote = use_remote(ctx, monkeypatch, FakeRemote("sess-current-1"))
    assert c.cmd_stop(ctx, None) == 0
    assert remote.stopped and State.load().session is None
    assert "Stopped session" in capsys.readouterr().err


def test_stop_reports_a_failed_stop_and_forgets_nothing(ctx, monkeypatch, capsys):
    ctx.state.touch_session("sess-current-1")
    ctx.state.save()
    remote = use_remote(ctx, monkeypatch, FakeRemote("sess-current-1"))
    for error in (ClientError({"Error": {"Code": "AccessDeniedException", "Message": "no"}}, "StopRuntimeSession"),
                  EndpointConnectionError(endpoint_url="x")):
        remote.stop = MagicMock(side_effect=error)
        assert c.cmd_stop(ctx, None) == 1
        err = capsys.readouterr().err
        assert "Couldn't stop session ...rent-1" in err and "kr stop --session sess-current-1" in err
        state = State.load()
        assert state.session == "sess-current-1" and [r.id for r in state.sessions] == ["sess-current-1"]
        assert "sess-current-1" not in state.stopped


def test_stop_lists_the_jobs_it_ended_before_they_finished(ctx, monkeypatch, capsys):
    ctx.state.touch_session("sess-current-1")
    add_job(ctx, "j20250101-000000-run1", session="sess-current-1")
    add_job(ctx, "j20250101-000000-done", session="sess-current-1")
    add_job(ctx, "j20250101-000000-else", session="sess-other-12")
    use_s3(ctx, monkeypatch, FakeS3({f"{BASE}j20250101-000000-done/exit_code": "0"}))
    use_remote(ctx, monkeypatch, FakeRemote("sess-current-1"))
    assert c.cmd_stop(ctx, None) == 0
    err = capsys.readouterr().err
    assert "1 job(s) had not finished" in err and "run1" in err and "done" not in err and "else" not in err


def test_fetch_refuses_an_archive_over_the_size_cap_without_downloading(ctx, monkeypatch, tmp_path):
    s3 = use_s3(ctx, monkeypatch, FakeS3())
    s3.sizes["k"] = c.MAX_FETCH_BYTES + 1
    s3.download_file = lambda *a: pytest.fail("must not download")
    with pytest.raises(KrError, match="over the"):
        c._download_and_extract(ctx, "k", tmp_path / "d")


def test_stop_reports_a_session_that_had_already_ended(ctx, monkeypatch, capsys):
    remote = use_remote(ctx, monkeypatch, FakeRemote("sess-other-12"))
    remote.stop_result = False
    assert c.cmd_stop(ctx, "sess-other-12") == 0
    assert "had already ended" in capsys.readouterr().err


def test_sh_returns_the_commands_exit_code_and_prints_its_output(ctx, monkeypatch, capsys):
    class Shell(FakeRemote):
        def run(self, command, on_text=None, **_):
            on_text("hi\n")
            return 7, ""

    use_remote(ctx, monkeypatch, Shell())
    assert c.cmd_sh(ctx, "echo hi") == 7
    assert capsys.readouterr().out == "hi\n"


def test_fetch_turns_s3_and_archive_errors_into_kr_errors(ctx, tmp_path):
    from botocore.exceptions import ClientError

    s3 = ctx.boto_mock.client.return_value
    s3.download_file.side_effect = ClientError({"Error": {"Code": "403", "Message": "Forbidden"}}, "GetObject")
    with pytest.raises(KrError, match="Couldn't download or unpack"):
        c._fetch(ctx, FakeRemote(json_replies=[{}]), JOB, ["a"], tmp_path)
    s3.download_file.side_effect = lambda bucket, key, target: Path(target).write_bytes(b"not a tar")
    with pytest.raises(KrError, match="Couldn't download or unpack"):
        c._fetch(ctx, FakeRemote(json_replies=[{}]), JOB, ["a"], tmp_path)


# ------------------------------------------------------------------ bug-hunt regressions (config and state)


def test_a_config_missing_required_settings_is_a_user_error_not_a_traceback(tmp_path, monkeypatch):
    from nightshift.config import Config, KrError

    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path))
    (tmp_path / "config.json").write_text('{"region": "ca-central-1"}')
    with pytest.raises(KrError, match="missing .*prefix.*ns onboard"):
        Config.load()


def test_state_with_null_or_odd_fields_loads_instead_of_crashing(tmp_path, monkeypatch):
    from nightshift.config import State

    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path))
    (tmp_path / "state.json").write_text('{"session": "s", "session_used": "x", "jobs": null, "stopped": null}')
    state = State.load()
    assert (state.session, state.session_used, state.jobs, state.stopped) == ("s", 0.0, [], [])


def fan_file(tmp_path, text):
    path = tmp_path / "prompts.txt"
    path.write_text(text, encoding="utf-8")
    return str(path)


def test_fan_starts_one_background_job_per_line_and_lists_ids(ctx, monkeypatch, capsys, tmp_path):
    remote = use_remote(ctx, monkeypatch, FakeRemote())
    assert c.cmd_fan(ctx, fan_file(tmp_path, "Fix A\nFix B\n"), "o/r", "dev", None, False) == 0
    specs = [item["spec"] for item in remote.start_many_calls[0]]
    assert [s["prompt"] for s in specs] == ["Fix A", "Fix B"]
    assert all(s["base"] == "dev" and s["mode"] == "run" for s in specs)
    assert remote.commands == [f"{c.KR_REMOTE} start-many"] and remote.woken == 1
    jobs = State.load().jobs
    err = capsys.readouterr().err
    assert len(jobs) == 2 and all(j.id in err for j in jobs) and "kr stop" in err


def test_fan_refuses_an_empty_file_and_blank_lines_before_starting_anything(ctx, monkeypatch, tmp_path):
    remote = use_remote(ctx, monkeypatch, FakeRemote())
    with pytest.raises(KrError, match="no prompts"):
        c.cmd_fan(ctx, fan_file(tmp_path, ""), "o/r", None, None, False)
    with pytest.raises(KrError, match="line 2: the prompt is empty"):
        c.cmd_fan(ctx, fan_file(tmp_path, "Fix A\n  \nFix B\n"), "o/r", None, None, False)
    assert remote.commands == []


def test_fan_caps_the_job_count_and_the_flag_raises_it(ctx, monkeypatch, tmp_path):
    remote = use_remote(ctx, monkeypatch, FakeRemote())
    nine = fan_file(tmp_path, "\n".join(f"task {i}" for i in range(9)))
    with pytest.raises(KrError, match="over the limit of 8"):
        c.cmd_fan(ctx, nine, "o/r", None, None, False)
    assert remote.commands == []
    assert c.cmd_fan(ctx, nine, "o/r", None, None, False, max_jobs=9) == 0
    assert len(remote.start_many_calls[0]) == 9


def test_fan_reports_a_missing_file_and_a_bad_limit(ctx, tmp_path):
    with pytest.raises(KrError, match="Can't read"):
        c.cmd_fan(ctx, str(tmp_path / "nope.txt"), "o/r", None, None, False)
    with pytest.raises(KrError, match="at least 1"):
        c.cmd_fan(ctx, fan_file(tmp_path, "x"), "o/r", None, None, False, max_jobs=0)


def test_fan_lists_the_jobs_started_before_a_failure(ctx, monkeypatch, capsys, tmp_path):
    remote = FakeRemote(json_replies=[{}, KrError("boom"), []])  # [] answers the "did it start?" check: no
    remote.old_image = True  # the per-job path
    use_remote(ctx, monkeypatch, remote)
    with pytest.raises(KrError, match="boom"):
        c.cmd_fan(ctx, fan_file(tmp_path, "a\nb\nc\n"), "o/r", None, None, False)
    # A failed job no longer ends the fallback loop: the third prompt is still started.
    assert "Started 2 of 3 jobs" in capsys.readouterr().err


def test_fan_passes_protect_tests_to_every_job(ctx, monkeypatch, tmp_path):
    remote = use_remote(ctx, monkeypatch, FakeRemote())
    assert c.cmd_fan(ctx, fan_file(tmp_path, "Fix A\nFix B\n"), "o/r", None, None, False, protect_tests=True) == 0
    assert [i["spec"]["protect_tests"] for i in remote.start_many_calls[0]] == [True, True]


def test_fan_reports_jobs_that_failed_to_start_and_records_only_the_started_ones(ctx, monkeypatch, capsys, tmp_path):
    remote = use_remote(ctx, monkeypatch, FakeRemote())
    remote.start_many_errors = {"1": "job already exists"}
    with pytest.raises(KrError, match=r"1 of 3 jobs did not start:\n  j\S+: job already exists"):
        c.cmd_fan(ctx, fan_file(tmp_path, "a\nb\nc\n"), "o/r", None, None, False)
    sent = [i["job"] for i in remote.start_many_calls[0]]
    assert [j.id for j in State.load().jobs] == [sent[0], sent[2]]
    err = capsys.readouterr().err
    assert "Started 2 of 3 jobs" in err and sent[1] not in err


def test_fan_falls_back_to_one_run_per_prompt_on_an_older_image(ctx, monkeypatch, capsys, tmp_path):
    remote = FakeRemote()
    remote.old_image = True
    use_remote(ctx, monkeypatch, remote)
    assert c.cmd_fan(ctx, fan_file(tmp_path, "Fix A\nFix B\n"), "o/r", "dev", None, False, protect_tests=True) == 0
    assert remote.commands[0].endswith("start-many")
    assert [cmd.split()[-2] for cmd in remote.commands[1:]] == ["start", "start"]
    assert [json.loads(raw)["prompt"] for raw in remote.stdin[:2]] == ["Fix A", "Fix B"]
    assert all(json.loads(raw)["protect_tests"] for raw in remote.stdin[:2])
    assert len(State.load().jobs) == 2 and "Started 2 of 2 jobs" in capsys.readouterr().err


def test_fan_starts_jobs_one_by_one_when_the_specs_are_too_big_for_one_call(ctx, monkeypatch, tmp_path):
    remote = use_remote(ctx, monkeypatch, FakeRemote())
    monkeypatch.setattr(c, "MAX_STDIN", 10)
    assert c.cmd_fan(ctx, fan_file(tmp_path, "a\nb\n"), "o/r", None, None, False) == 0
    assert not any(cmd.endswith("start-many") for cmd in remote.commands) and len(remote.commands) == 2


def test_fan_records_nothing_when_the_runtime_reports_a_failure(ctx, monkeypatch, capsys, tmp_path):
    remote = use_remote(ctx, monkeypatch, FakeRemote(run_replies=[(1, '{"ok": false, "error": "disk full"}')]))
    with pytest.raises(KrError, match="Nothing was started: disk full"):
        c.cmd_fan(ctx, fan_file(tmp_path, "a\nb\n"), "o/r", None, None, False)
    assert len(remote.commands) == 1  # no fallback, no status check
    assert State.load().jobs == []
    assert "Started" not in capsys.readouterr().err


class S3Listing:
    def __init__(self, present=(), fail=False):
        self.present, self.fail = present, fail

    def list_objects_v2(self, Bucket, Prefix, MaxKeys):
        if self.fail:
            raise OSError("no s3")
        return {"Contents": [{"Key": Prefix + "spec.json"}]} if any(j in Prefix for j in self.present) else {}


def test_fan_after_a_dropped_connection_records_only_the_jobs_the_session_lists(ctx, monkeypatch, capsys, tmp_path):
    remote = FakeRemote(run_replies=[KrError("The connection to the runtime closed before the command finished.")])
    use_remote(ctx, monkeypatch, remote)
    ids = iter(["j20260101-000000-000001", "j20260101-000000-000002"])
    monkeypatch.setattr(c, "new_job_id", lambda: next(ids))
    remote.json_replies = [[{"id": "j20260101-000000-000002"}]]
    with pytest.raises(KrError, match="start call failed"):
        c.cmd_fan(ctx, fan_file(tmp_path, "a\nb\n"), "o/r", None, None, False)
    assert [j.id for j in State.load().jobs] == ["j20260101-000000-000002"]
    assert "Started 1 of 2" in capsys.readouterr().err


def test_fan_marks_jobs_unconfirmed_when_the_check_also_fails(ctx, monkeypatch, capsys, tmp_path):
    remote = FakeRemote(run_replies=[KrError("closed")], json_replies=[KrError("still down")])
    use_remote(ctx, monkeypatch, remote)
    monkeypatch.setattr(ctx, "s3", lambda: S3Listing(fail=True))
    with pytest.raises(KrError, match="could not be confirmed"):
        c.cmd_fan(ctx, fan_file(tmp_path, "a\nb\n"), "o/r", None, None, False)
    jobs = State.load().jobs
    assert len(jobs) == 2 and all(j.summary.startswith("[unconfirmed] ") for j in jobs)
    assert "(unconfirmed)" in capsys.readouterr().err


def test_fan_uses_s3_when_the_session_check_fails(ctx, monkeypatch, tmp_path):
    remote = FakeRemote(run_replies=[KrError("closed")], json_replies=[KrError("still down")])
    use_remote(ctx, monkeypatch, remote)
    ids = iter(["j20260101-000000-000001", "j20260101-000000-000002"])
    monkeypatch.setattr(c, "new_job_id", lambda: next(ids))
    monkeypatch.setattr(ctx, "s3", lambda: S3Listing(present=["000001"]))
    with pytest.raises(KrError):
        c.cmd_fan(ctx, fan_file(tmp_path, "a\nb\n"), "o/r", None, None, False)
    by_id = {j.id: j.summary for j in State.load().jobs}
    assert by_id == {"j20260101-000000-000001": "a", "j20260101-000000-000002": "[unconfirmed] b"}


def test_fan_retries_one_by_one_after_the_start_timeout_when_no_job_exists(ctx, monkeypatch, tmp_path):
    timeout = KrError("Couldn't start the command on the runtime within 90 seconds.")
    remote = FakeRemote(run_replies=[timeout], json_replies=[[], {}, {}])
    use_remote(ctx, monkeypatch, remote)
    assert c.cmd_fan(ctx, fan_file(tmp_path, "a\nb\n"), "o/r", None, None, False) == 0
    starts = [cmd for cmd in remote.commands if " start " in cmd]
    assert len(starts) == 2
    sent = [cmd.split()[-1] for cmd in starts]
    assert [j.id for j in State.load().jobs] == sent  # the same ids as the failed call


def test_fan_does_not_retry_after_a_timeout_when_a_job_exists(ctx, monkeypatch, tmp_path):
    timeout = KrError("Couldn't start the command on the runtime within 90 seconds.")
    remote = FakeRemote(run_replies=[timeout])
    use_remote(ctx, monkeypatch, remote)
    ids = iter(["j20260101-000000-000001", "j20260101-000000-000002"])
    monkeypatch.setattr(c, "new_job_id", lambda: next(ids))
    remote.json_replies = [[{"id": "j20260101-000000-000001"}]]
    with pytest.raises(KrError):
        c.cmd_fan(ctx, fan_file(tmp_path, "a\nb\n"), "o/r", None, None, False)
    assert not any(" start " in cmd for cmd in remote.commands)


def test_fan_fallback_does_not_open_a_second_session_and_reports_its_own_ids(ctx, monkeypatch, capsys, tmp_path):
    remote = FakeRemote()
    remote.old_image = True
    use_remote(ctx, monkeypatch, remote)
    opened = []
    monkeypatch.setattr(c, "new_session_id", lambda developer: opened.append(1) or "kr-jane-doe-" + "d" * 32)
    # Another kr process adds a newer job to the saved state while the fallback runs.
    real = c.new_job_id
    ours = []
    monkeypatch.setattr(c, "new_job_id", lambda: ours.append(real()) or ours[-1])
    c.cmd_fan(ctx, fan_file(tmp_path, "a\nb\n"), "o/r", None, None, True)
    assert len(opened) == 1
    err = capsys.readouterr().err
    assert all(job_id in err for job_id in ours[-2:])


def test_fan_reads_start_many_output_with_noise_around_the_json(ctx, monkeypatch, tmp_path):
    def noisy(command, on_text=None, stdin=None, **_):
        jobs = json.loads(stdin)
        reply = json.dumps({"ok": True, "results": [{"job": j["job"], "ok": True} for j in jobs]})
        return 0, "warning: {not json}\r\n" + reply + "\nbye"

    remote = use_remote(ctx, monkeypatch, FakeRemote())
    remote.run = noisy
    c.cmd_fan(ctx, fan_file(tmp_path, "a\n"), "o/r", None, None, False)
    assert len(State.load().jobs) == 1


def test_fan_rejects_garbled_start_many_output(ctx, monkeypatch, tmp_path):
    use_remote(ctx, monkeypatch, FakeRemote(run_replies=[(0, "garbage")]))
    with pytest.raises(KrError, match="Unexpected output"):
        c.cmd_fan(ctx, fan_file(tmp_path, "a\n"), "o/r", None, None, False)


def test_fan_checks_the_repo_before_waking_or_starting_anything(ctx, monkeypatch, tmp_path):
    remote = use_remote(ctx, monkeypatch, FakeRemote())
    with pytest.raises(KrError, match="--repo must be"):
        c.cmd_fan(ctx, fan_file(tmp_path, "a\n"), "not a repo", None, None, False)
    assert remote.commands == [] and remote.woken == 0


def test_fan_with_a_new_session_opens_it_once(ctx, monkeypatch, tmp_path):
    ctx.work_session()
    old = ctx.state.session
    remote = use_remote(ctx, monkeypatch, FakeRemote(session_id="kr-jane-doe-" + "c" * 32))
    monkeypatch.setattr(c, "new_session_id", lambda developer: "kr-jane-doe-" + "c" * 32)
    c.cmd_fan(ctx, fan_file(tmp_path, "a\nb\n"), "o/r", None, None, True)
    assert State.load().session == "kr-jane-doe-" + "c" * 32 != old
    assert remote.woken == 1 and len(remote.start_many_calls) == 1


def test_run_with_new_session_drops_the_job_if_the_start_call_fails_and_the_job_is_absent(ctx, monkeypatch):
    ctx.work_session()
    old = ctx.state.session
    new_id = "kr-jane-doe-" + "b" * 32
    remote = FakeRemote(session_id=new_id, json_replies=[c.KrError("boot timed out"), []])
    monkeypatch.setattr(c, "new_session_id", lambda developer: new_id)
    use_remote(ctx, monkeypatch, remote)
    with pytest.raises(c.KrError):
        c.cmd_run(ctx, "Fix it", "o/r", None, None, True, True)
    saved = State.load()
    assert saved.jobs == []  # the runtime did not have the job, so it is not left in the record
    assert saved.session == new_id != old  # --new-session becomes the current session


# ------------------------------------------------------------------ roles and fan file details


def test_run_stores_the_role_and_maps_judge_to_board(ctx, monkeypatch):
    remote = use_remote(ctx, monkeypatch, FakeRemote())
    assert c.cmd_run(ctx, "Fix it", "o/r", None, None, True, False, role="qa") == 0
    assert c.cmd_run(ctx, "Review it", "o/r", None, None, True, False, role="judge") == 0
    assert c.cmd_run(ctx, "Plain", "o/r", None, None, True, False) == 0
    specs = [json.loads(raw) for raw in remote.stdin]
    assert [spec.get("role") for spec in specs] == ["qa", "board", None]


def test_run_refuses_an_unknown_role(ctx, monkeypatch):
    use_remote(ctx, monkeypatch, FakeRemote())
    with pytest.raises(KrError, match="Unknown role"):
        c.cmd_run(ctx, "Fix it", "o/r", None, None, True, False, role="wizard")


def test_resume_stores_the_role(ctx, monkeypatch):
    add_job(ctx)
    remote = use_remote(ctx, monkeypatch, FakeRemote(run_replies=[(0, "/ws")]))
    assert c.cmd_resume(ctx, None, "More", None, True, role="judge") == 0
    assert json.loads(remote.stdin[-1])["role"] == "board"


def test_cli_passes_role_to_run_resume_and_fan(monkeypatch):
    from nightshift import cli

    seen = {}

    class FakeCtx:
        def __init__(self, *a):
            pass

    monkeypatch.setattr(c, "Context", FakeCtx)
    monkeypatch.setattr(c, "cmd_run", lambda *a, **k: seen.update(run=k.get("role")) or 0)
    monkeypatch.setattr(c, "cmd_resume", lambda *a, **k: seen.update(resume=k.get("role")) or 0)
    monkeypatch.setattr(c, "cmd_fan", lambda *a, **k: seen.update(fan=k.get("role")) or 0)
    assert cli.main(["run", "x", "--role", "research"]) == 0
    assert cli.main(["resume", "x", "--role", "judge"]) == 0
    assert cli.main(["fan", "f.txt", "--role", "ops"]) == 0
    assert seen == {"run": "research", "resume": "judge", "fan": "ops"}
    with pytest.raises(SystemExit):
        cli.main(["run", "x", "--role", "wizard"])


def test_fan_line_prefix_sets_the_role_and_overrides_the_flag(ctx, monkeypatch, tmp_path):
    remote = use_remote(ctx, monkeypatch, FakeRemote())
    text = "Plain task\nqa: Test it\nJudge:  Review it\nresearch:Probe: the cache\nops: run it\n"
    assert c.cmd_fan(ctx, fan_file(tmp_path, text), "o/r", None, None, False, role="dev") == 0
    specs = remote.start_many_calls[0]
    assert [(i["spec"]["prompt"], i["spec"]["role"]) for i in specs] == [
        ("Plain task", "dev"), ("Test it", "qa"), ("Review it", "board"), ("Probe: the cache", "research"),
        ("run it", "ops")]


def test_fan_without_roles_adds_no_role_key_and_keeps_unknown_prefixes(ctx, monkeypatch, tmp_path):
    remote = use_remote(ctx, monkeypatch, FakeRemote())
    assert c.cmd_fan(ctx, fan_file(tmp_path, "Fix A\nNote: keep this\n"), "o/r", None, None, False) == 0
    specs = [item["spec"] for item in remote.start_many_calls[0]]
    assert all("role" not in spec for spec in specs) and specs[1]["prompt"] == "Note: keep this"


def test_fan_role_prefix_reaches_the_one_by_one_fallback(ctx, monkeypatch, tmp_path):
    remote = use_remote(ctx, monkeypatch, FakeRemote())
    remote.old_image = True
    assert c.cmd_fan(ctx, fan_file(tmp_path, "qa: Test it\nPlain\n"), "o/r", None, None, False) == 0
    specs = [json.loads(raw) for raw in remote.stdin if raw]
    assert [spec.get("role") for spec in specs] == ["qa", None]


def test_fan_refuses_a_prefix_with_no_prompt(tmp_path):
    with pytest.raises(KrError, match="line 2: the prompt is empty"):
        c.read_fan_prompts(fan_file(tmp_path, "a\nqa:   \n"), 8)


def test_fan_file_with_a_utf8_byte_order_mark_loses_it(tmp_path):
    path = tmp_path / "ps.txt"
    path.write_bytes(b"\xef\xbb\xbfFix A\r\nqa: Fix B\r\n")  # Windows PowerShell 5.1 Set-Content -Encoding utf8
    assert c.read_fan_prompts(str(path), 8) == ["Fix A", "Fix B"]
    assert c.read_fan_entries(str(path), 8) == [(None, "Fix A"), ("qa", "Fix B")]


def test_fan_standard_input_with_a_byte_order_mark(monkeypatch):
    monkeypatch.setattr(c.sys, "stdin", io.StringIO("\ufeffFix A\n"))
    assert c.read_fan_prompts("-", 8) == ["Fix A"]


def test_fan_reads_stdin_as_utf8_bytes_whatever_the_console_encoding(monkeypatch):
    raw = io.BytesIO("\ufeffFix café\nnaïve\n".encode())
    monkeypatch.setattr(c.sys, "stdin", io.TextIOWrapper(raw, encoding="cp1252"))
    assert c.read_fan_prompts("-", 8) == ["Fix café", "naïve"]


def test_exec_records_the_job_before_the_start_call(ctx, exec_setup):
    remote = exec_setup
    seen = []
    original = remote.run_json
    remote.run_json = lambda command, stdin=None: seen.append(len(State.load().jobs)) or original(command, stdin)
    c.cmd_exec(ctx, "make", True, False, [], False)
    assert seen == [1]


def test_exec_keeps_the_record_when_the_job_exists_despite_a_dropped_connection(ctx, exec_setup, capsys):
    remote = exec_setup
    remote.json_replies = [KrError("closed")]
    original = remote.run_json

    def run_json(command, stdin=None):
        if command.endswith("status"):
            return [{"id": State.load().jobs[-1].id}]
        return original(command, stdin)

    remote.run_json = run_json
    assert c.cmd_exec(ctx, "make", True, False, [], False) == 0
    assert len(State.load().jobs) == 1 and "is running" in capsys.readouterr().err


def test_exec_drops_the_record_when_the_start_failed_and_no_job_exists(ctx, exec_setup):
    exec_setup.json_replies = [KrError("bad spec"), []]
    with pytest.raises(KrError, match="bad spec"):
        c.cmd_exec(ctx, "make", True, False, [], False)
    assert State.load().jobs == []


def test_exec_keeps_the_record_and_says_so_when_the_check_fails_too(ctx, exec_setup):
    exec_setup.json_replies = [KrError("closed"), KrError("down")]
    ctx.s3 = lambda: S3Listing(fail=True)
    with pytest.raises(KrError, match="Couldn't tell whether job"):
        c.cmd_exec(ctx, "make", True, False, [], False)
    assert len(State.load().jobs) == 1


def test_resume_records_before_starting_and_drops_a_job_that_does_not_exist(ctx, monkeypatch):
    add_job(ctx)
    remote = FakeRemote(run_replies=[(0, "/work/j1\n")], json_replies=[KrError("closed"), []])
    use_remote(ctx, monkeypatch, remote)
    with pytest.raises(KrError, match="closed"):
        c.cmd_resume(ctx, "abcd", "more", None, True)
    assert [j.id for j in State.load().jobs] == [JOB]


def test_new_job_ids_have_six_random_hex_characters_and_old_ids_still_resolve(ctx):
    assert re.fullmatch(r"j\d{8}-\d{6}-[0-9a-f]{6}", c.new_job_id())
    add_job(ctx, "j20260101-000000-abcd")
    add_job(ctx, "j20260101-000001-12abcd")
    with pytest.raises(KrError, match="more than one job"):
        ctx.state.find_job("abcd")
    assert ctx.state.find_job("12abcd").id.endswith("12abcd")
    assert ctx.state.find_job("j20260101-000000-abcd").id == "j20260101-000000-abcd"


def test_run_keeps_the_job_when_the_start_call_fails_but_the_job_exists(ctx, monkeypatch):
    remote = FakeRemote(json_replies=[c.KrError("dropped"), [{"id": "x"}]])
    use_remote(ctx, monkeypatch, remote)
    monkeypatch.setattr(c, "new_job_id", lambda: "x")
    c.cmd_run(ctx, "Fix it", "o/r", None, None, True, False)
    assert [job.id for job in State.load().jobs] == ["x"]


def test_fan_fallback_continues_after_a_failed_start(ctx, monkeypatch, tmp_path):
    remote = FakeRemote(json_replies=[KrError("boom"), [], {}])
    remote.old_image = True
    use_remote(ctx, monkeypatch, remote)
    with pytest.raises(KrError, match="1 of 2 jobs did not start"):
        c.cmd_fan(ctx, fan_file(tmp_path, "a\nb\n"), "o/r", None, None, False)
    assert len(State.load().jobs) == 1


def test_logs_never_start_a_session_for_a_stopped_one(ctx, monkeypatch, capsys):
    add_job(ctx)
    ctx.state.forget_session(ctx.state.jobs[-1].session)
    ctx.state.save()
    objects = s3_job(JOB, beat=time.time() - 5000)
    use_s3(ctx, monkeypatch, FakeS3(objects))
    monkeypatch.setattr(ctx, "tool_session", no_session)
    assert c.cmd_logs(ctx, None, True) == 125
    assert "did not start a session" in capsys.readouterr().err


def test_status_marks_a_stale_job_of_a_stopped_session_as_stopped(ctx, monkeypatch, capsys):
    add_job(ctx)
    ctx.state.forget_session(ctx.state.jobs[-1].session)
    ctx.state.save()
    use_s3(ctx, monkeypatch, FakeS3(s3_job(JOB, beat=time.time() - 5000)))
    monkeypatch.setattr(ctx, "tool_session", no_session)
    assert c.cmd_status(ctx) == 0
    assert "stopped" in capsys.readouterr().out


def test_fake_s3_honours_ranged_reads():
    fake = FakeS3({"k": "abcdef"})
    assert fake.get_object("b", "k", Range="bytes=2-")["Body"].read() == b"cdef"
    assert fake.get_object("b", "k", Range="bytes=1-2")["Body"].read() == b"bc"


def test_fan_labels_all_its_jobs_with_one_batch_for_kr_office(ctx, monkeypatch, tmp_path):
    sent = []

    def capture(command, on_text=None, stdin=None, **_):
        jobs = json.loads(stdin)
        sent.extend(jobs)
        return 0, json.dumps({"ok": True, "results": [{"job": j["job"], "ok": True} for j in jobs]})

    remote = use_remote(ctx, monkeypatch, FakeRemote())
    remote.run = capture
    c.cmd_fan(ctx, fan_file(tmp_path, "a\nb\nc\n"), "o/r", None, None, False)
    batches = {j["spec"]["batch"] for j in sent}
    assert len(sent) == 3 and len(batches) == 1
    (batch,) = batches
    assert re.fullmatch(r"fan [0-9a-f]{6}", batch) and sent[0]["job"].endswith(batch[4:])

def test_shared_snapshots_build_and_upload_once_for_many_imports(ctx, snapshots):
    shared = c.SharedSnapshots(ctx, Path("."), "shard-x")
    for job in ("j1", "j2", "j3"):
        c._import_changes(ctx, FakeRemote(run_replies=[ok_reply()]), Path("."), job, {"slug": "o/r"}, False, shared=shared)
    assert snapshots == ["changes"]
    ctx.boto_mock.client.return_value.upload_file.assert_called_once()


def test_shared_snapshots_fall_back_once_and_import_from_the_shared_key(ctx, snapshots):
    shared = c.SharedSnapshots(ctx, Path("."), "shard-x")
    remotes = [FakeRemote(run_replies=[refused("missing-prerequisites"), ok_reply()]) for _ in range(2)]
    for i, remote in enumerate(remotes):
        c._import_changes(ctx, remote, Path("."), f"j{i}", {"slug": "o/r"}, False, shared=shared)
    assert snapshots == ["changes", "history"]
    assert ctx.boto_mock.client.return_value.upload_file.call_count == 2


def test_shared_snapshots_do_not_cache_a_failed_upload(ctx, snapshots):
    shared = c.SharedSnapshots(ctx, Path("."), "shard-x")
    upload = ctx.boto_mock.client.return_value.upload_file
    upload.side_effect = [OSError("net"), None]
    with pytest.raises(OSError):
        shared.get("changes")
    assert shared.get("changes")[0].endswith("shard-x/changes-changes.bundle")
    assert snapshots == ["changes", "changes"]


# ------------------------------------------------------------------ gen2: engines set up, handoff, budget, follow


def _only(ctx, *engines):
    ctx.cfg.engines = list(engines)


def test_run_refuses_an_engine_the_developer_did_not_set_up(ctx, monkeypatch):
    _only(ctx, "claude")
    remote = use_remote(ctx, monkeypatch, FakeRemote())
    with pytest.raises(KrError, match=r"kiro engine isn't set up.*ns keys"):
        c.cmd_run(ctx, "do it", "o/r", None, None, True, False, engine="kiro")
    assert remote.commands == []


def test_fan_refuses_an_engine_the_developer_did_not_set_up(ctx, tmp_path):
    _only(ctx, "claude")
    with pytest.raises(KrError, match="kiro engine isn't set up"):
        c.cmd_fan(ctx, fan_file(tmp_path, "a\n"), "o/r", None, None, False, engine="kiro")


def test_handoff_to_an_engine_not_set_up_is_refused(ctx, monkeypatch):
    add_job(ctx)
    ctx.state.jobs[-1].engine = "claude"
    _only(ctx, "claude")
    remote = use_remote(ctx, monkeypatch, FakeRemote(run_replies=[(0, "/work/j1\n")]))
    with pytest.raises(KrError, match=r"kiro engine isn't set up.*ns keys"):
        c.cmd_resume(ctx, "abcd", "", None, True, engine="kiro")
    assert remote.commands == []


def test_no_handoff_offer_for_an_engine_not_set_up(ctx, monkeypatch, capsys):
    _only(ctx, "claude")
    put = {f"{BASE}{JOB}/engine-unavailable-live": json.dumps(
        {"reason": "bedrock-throttle", "engine": "claude", "message": "Bedrock is throttling requests"})}
    use_s3(ctx, monkeypatch, FakeS3(put))
    monkeypatch.setattr(c, "_interactive", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt="": pytest.fail("must not ask"))
    assert c._offer_handoff(ctx, JOB) is None
    err = capsys.readouterr().err
    assert "kr keys" in err and "kr resume" not in err


def test_handoff_keeps_protect_tests_and_role_of_the_old_job(ctx, monkeypatch, capsys):
    add_job(ctx)
    objects = {f"{BASE}{JOB}/spec.json": json.dumps({"mode": "run", "protect_tests": True, "role": "qa"})}
    use_s3(ctx, monkeypatch, FakeS3(objects))
    remote = use_remote(ctx, monkeypatch, FakeRemote(run_replies=[(0, "/work/j1\n")]))
    assert c.cmd_resume(ctx, "abcd", "", None, True, engine="claude") == 0
    spec = json.loads(remote.stdin[0])
    assert spec["protect_tests"] is True and spec["role"] == "qa"
    assert "Keeping --protect-tests" in capsys.readouterr().err


def test_handoff_flags_given_win_and_a_plain_resume_does_not_read_the_old_spec(ctx, monkeypatch):
    add_job(ctx)
    objects = {f"{BASE}{JOB}/spec.json": json.dumps({"protect_tests": True, "role": "qa"})}
    s3 = use_s3(ctx, monkeypatch, FakeS3(objects))
    remote = use_remote(ctx, monkeypatch, FakeRemote(run_replies=[(0, "/work/j1\n"), (0, "/work/j1\n")]))
    assert c.cmd_resume(ctx, "abcd", "", None, True, role="dev", engine="claude") == 0
    assert json.loads(remote.stdin[0])["role"] == "dev"
    s3.gets.clear()
    ctx.state.jobs[-1].engine = "claude"
    assert c.cmd_resume(ctx, ctx.state.jobs[-1].id, "more", None, True) == 0
    assert s3.gets == []


def test_stop_when_done_prints_the_engine_hint_when_it_gives_up(ctx, monkeypatch, tmp_path, capsys):
    from test_cost_controls import Clock, fan_jobs, start_fan

    _remote, s3 = start_fan(ctx, monkeypatch, tmp_path)

    def on_sleep(n, clock):
        job = fan_jobs(ctx)[0]
        s3.objects[f"{BASE}{job}/exit_code"] = "1"
        s3.objects[f"{BASE}{job}/engine-unavailable-live"] = json.dumps(
            {"reason": "bedrock-throttle", "engine": "claude", "message": "Bedrock is throttling requests"})
        if n == 2:  # the second job never ends: the wait times out with the first one failed
            clock.now += 10**6

    Clock(monkeypatch, on_sleep)
    c.cmd_fan(ctx, fan_file(tmp_path, "a\nb\n"), "o/r", None, None, False, stop_when_done=True,
              timeout_minutes=1, engine="claude")
    err = capsys.readouterr().err
    assert "Timed out" in err and "--engine kiro" in err


def test_grace_is_zero_when_the_final_log_is_in_s3(ctx, monkeypatch):
    s3 = use_s3(ctx, monkeypatch, FakeS3({f"{BASE}j1/exit_code": "0", f"{BASE}j1/output-final.log": "done\n"}))
    s3.modified = time.time() - 5  # inside the settle window: without the final log kr would wait ~55 s
    assert c._grace_seconds(ctx, ["j1"]) == 0
    s3.objects[f"{BASE}j2/exit_code"] = "0"
    assert c._grace_seconds(ctx, ["j1", "j2"]) > 40  # j2 has no final log yet


def _fan_spec_remote(ctx, monkeypatch, tmp_path, **kw):
    return use_remote(ctx, monkeypatch, FakeRemote())


def test_run_max_usd_goes_into_the_spec_for_claude_only(ctx, monkeypatch):
    remote = _fan_spec_remote(ctx, monkeypatch, None)
    c.cmd_run(ctx, "do it", "o/r", None, None, True, False, engine="claude", max_usd=7.5)
    assert json.loads(remote.stdin[0])["max_usd"] == 7.5
    with pytest.raises(KrError, match="only applies to the claude engine"):
        c.cmd_run(ctx, "do it", "o/r", None, None, True, False, engine="kiro", max_usd=7.5)
    for bad in (0, -1, float("nan"), float("inf")):
        with pytest.raises(KrError, match="above 0"):
            c.cmd_run(ctx, "do it", "o/r", None, None, True, False, engine="claude", max_usd=bad)
    c.cmd_run(ctx, "again", "o/r", None, None, True, False, engine="claude")
    assert "max_usd" not in json.loads(remote.stdin[-1])


def test_resume_max_usd_goes_into_the_spec(ctx, monkeypatch):
    add_job(ctx)
    ctx.state.jobs[-1].engine = "claude"
    remote = use_remote(ctx, monkeypatch, FakeRemote(run_replies=[(0, "/work/j1\n")]))
    assert c.cmd_resume(ctx, "abcd", "more", None, True, max_usd=3) == 0
    assert json.loads(remote.stdin[0])["max_usd"] == 3


def test_fan_max_usd_goes_into_every_spec_and_the_worst_case_is_printed(ctx, monkeypatch, tmp_path, capsys):
    remote = _fan_spec_remote(ctx, monkeypatch, tmp_path)
    assert c.cmd_fan(ctx, fan_file(tmp_path, "a\nb\nc\n"), "o/r", None, None, False, engine="claude", max_usd=5) == 0
    assert [item["spec"]["max_usd"] for item in remote.start_many_calls[0]] == [5, 5, 5]
    assert "Worst case: 3 jobs x $5 per job = $15.00" in capsys.readouterr().err


def test_fan_worst_case_uses_the_stack_default_without_max_usd(ctx, monkeypatch, tmp_path, capsys):
    remote = _fan_spec_remote(ctx, monkeypatch, tmp_path)
    c.cmd_fan(ctx, fan_file(tmp_path, "a\nb\n"), "o/r", None, None, False, engine="claude")
    assert "Worst case: 2 jobs x $20 per job = $40.00" in capsys.readouterr().err
    assert "max_usd" not in remote.start_many_calls[0][0]["spec"]
    c.cmd_fan(ctx, fan_file(tmp_path, "a\n"), "o/r", None, None, False, engine="kiro")
    assert "Worst case" not in capsys.readouterr().err


def _offline():
    from botocore.exceptions import EndpointConnectionError

    return EndpointConnectionError(endpoint_url='https://s3.ca-central-1.amazonaws.com/bkt/agents/users/dev/jobs/x')


def test_follow_does_not_reconnect_when_offline(monkeypatch):
    calls = []

    class Offline:
        def run(self, command, on_text=None, **_):
            calls.append(command)
            raise KrError("The connection to the runtime failed.") from _offline()

    monkeypatch.setattr(c, "_backoff", lambda attempt: pytest.fail("must not back off"))
    with pytest.raises(KrError, match="offline") as raised:
        c.follow(Offline(), "job-1", keep_following=False)
    assert len(calls) == 1
    assert "amazonaws.com" not in str(raised.value)


def test_follow_does_not_reconnect_on_access_denied_or_an_expired_login(monkeypatch):
    from botocore.exceptions import ClientError, SSOTokenLoadError

    for cause in (ClientError({"Error": {"Code": "AccessDeniedException", "Message": "no"}}, "x"),
                  SSOTokenLoadError(error_msg="expired")):
        calls = []

        class Denied:
            def run(self, command, on_text=None, _calls=calls, _cause=cause, **_):
                _calls.append(command)
                raise KrError("failed") from _cause

        monkeypatch.setattr(c, "_backoff", lambda attempt: pytest.fail("must not back off"))
        with pytest.raises(KrError):
            c.follow(Denied(), "job-1")
        assert len(calls) == 1


def test_follow_still_retries_a_dropped_stream_that_had_output(monkeypatch):
    calls = []

    class Flaky:
        def run(self, command, on_text=None, **_):
            calls.append(command)
            if len(calls) == 1:
                on_text(f"__KR_BLK__ 0 {zlib.crc32(b'hi'):08x} {base64.b64encode(b'hi').decode()}\n")
                raise KrError("dropped") from _offline()
            on_text("__KR_END__ 2 0\n")
            return 0, ""

    monkeypatch.setattr(c, "_backoff", lambda attempt: None)
    assert c.follow(Flaky(), "job-1") == "0"
    assert len(calls) == 2 and calls[1].endswith("--from 2 --follow")


def test_follow_stops_after_the_reconnect_budget(monkeypatch):
    clock = iter(range(0, 10**4, 100))
    monkeypatch.setattr(c.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(c, "_backoff", lambda attempt: None)
    calls = []

    class Down:
        def run(self, command, on_text=None, **_):
            calls.append(command)
            raise KrError("closed")

    with pytest.raises(KrError, match="closed"):
        c.follow(Down(), "job-1")
    assert len(calls) < c._MAX_RECONNECTS


def test_an_offline_logs_read_stops_without_asking_the_session(ctx, monkeypatch, capsys):
    add_job(ctx)
    s3 = MagicMock()
    s3.get_object.side_effect = _offline()
    monkeypatch.setattr(ctx, "s3", lambda: s3)
    monkeypatch.setattr(ctx, "tool_session", no_session)
    with pytest.raises(KrError, match="offline") as raised:
        c.cmd_logs(ctx, "abcd", True)
    assert "amazonaws.com" not in str(raised.value) + capsys.readouterr().err


def test_a_read_timeout_names_no_url_and_falls_back_to_the_session(ctx, monkeypatch, capsys):
    from botocore.exceptions import ReadTimeoutError

    s3 = MagicMock()
    s3.get_object.side_effect = ReadTimeoutError(endpoint_url="https://bkt.s3.amazonaws.com/agents/x")
    monkeypatch.setattr(ctx, "s3", lambda: s3)
    assert c._logs_from_s3(ctx, JOB) is None
    err = capsys.readouterr().err
    assert "asking the session" in err and "amazonaws.com" not in err


def test_an_expired_login_in_the_job_list_raises_the_hint_once(ctx, monkeypatch, capsys):
    from botocore.exceptions import SSOTokenLoadError

    s3 = MagicMock()
    s3.get_paginator.side_effect = SSOTokenLoadError(error_msg="expired")
    monkeypatch.setattr(ctx, "s3", lambda: s3)
    with pytest.raises(KrError, match="aws sso login"):
        c._jobs_from_s3(ctx)
    assert capsys.readouterr().err == ""
