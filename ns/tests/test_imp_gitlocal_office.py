"""Snapshot secret filter, remotes parsing, private bundle dir, office ticket, thread cap, offset parsing."""

from __future__ import annotations

import http.client
import os
import stat
import subprocess

import pytest
from test_office import call, s3, server  # noqa: F401 (fixtures)

from nightshift import gitlocal, office


def git(*args, cwd):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                   env=dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@x", GIT_COMMITTER_NAME="t",
                            GIT_COMMITTER_EMAIL="t@x"))


@pytest.fixture
def repo(tmp_path):
    git("init", "-q", cwd=tmp_path)
    (tmp_path / "a.txt").write_text("a\n")
    git("add", ".", cwd=tmp_path)
    git("commit", "-qm", "init", cwd=tmp_path)
    return tmp_path


@pytest.mark.parametrize("name", ["token.txt", "my-key.json", "firebase-adminsdk-abc.json"])
def test_new_secret_names(tmp_path, name):
    assert gitlocal._should_skip(tmp_path, name, 1024)


def test_docker_rule_is_narrow(tmp_path):
    assert gitlocal._should_skip(tmp_path, ".docker/config.json", 1024)
    assert not gitlocal._should_skip(tmp_path, ".docker/compose.yml", 1024)


# Fake keys are assembled at runtime so secret scanners (gitleaks in CI) do not flag this file.
FAKE_KEY_ID = "AKIA" + "ABCDEFGHIJKLMNOP"
FAKE_PEM = "-----BEGIN RSA " + "PRIVATE KEY-----\nabc"


@pytest.mark.parametrize("text", [FAKE_PEM, f"x = '{FAKE_KEY_ID}'", "k=ASIA" + "ABCDEFGHIJKLMNOP\n"])
def test_content_scan_skips_secrets(tmp_path, text):
    (tmp_path / "notes.md").write_text(text)
    assert gitlocal._should_skip(tmp_path, "notes.md", 1024 * 1024)


def test_content_scan_reads_binary_and_big_but_not_plain(tmp_path):
    (tmp_path / "b.bin").write_bytes(b"\0" + FAKE_KEY_ID.encode())
    (tmp_path / "big.txt").write_text(FAKE_KEY_ID + "\n" + "x" * (1024 * 1024 + 1))
    (tmp_path / "ok.txt").write_text("AKIA is a prefix; BEGIN PUBLIC KEY\n")
    for name in ("b.bin", "big.txt"):
        assert gitlocal._should_skip(tmp_path, name, 100 * 1024 * 1024)
    assert not gitlocal._should_skip(tmp_path, "ok.txt", 100 * 1024 * 1024)


def test_snapshot_leaves_out_key_content_and_warns(repo, capsys):
    (repo / "leak.txt").write_text("-----BEGIN PRIVATE KEY-----\n")
    (repo / "fine.txt").write_text("hi\n")
    (repo / "a.txt").write_text("changed\n")
    snap = gitlocal.snapshot_bundle(repo, kind="history")
    assert snap.skipped == ["leak.txt"]
    mode = stat.S_IMODE(snap.path.parent.stat().st_mode)
    assert snap.path.parent != repo and (os.name == "nt" or mode == 0o700)
    snap.path.unlink()


def test_modified_tracked_secret_warns(repo, capsys):
    (repo / "id_rsa").write_text("one\n")
    git("add", "-f", "id_rsa", cwd=repo)
    git("commit", "-qm", "k", cwd=repo)
    (repo / "id_rsa").write_text("two\n")
    snap = gitlocal.snapshot_bundle(repo, kind="history")
    snap.path.unlink()
    assert "tracked file id_rsa looks like a secret" in capsys.readouterr().err


def test_remotes_keep_urls_with_spaces(repo):
    git("remote", "add", "origin", "https://github.com/o/r.git", cwd=repo)
    git("remote", "add", "my.fork", "/tmp/a dir/repo", cwd=repo)
    assert gitlocal.remotes(repo) == {"origin": "https://github.com/o/r.git", "my.fork": "/tmp/a dir/repo"}


def test_bundle_failure_removes_private_dir(repo, monkeypatch):
    made = []
    real = gitlocal.tempfile.mkdtemp
    monkeypatch.setattr(gitlocal.tempfile, "mkdtemp", lambda **k: made.append(real(**k)) or made[-1])
    orig = gitlocal._git

    def boom(*a, **k):
        if a[:1] == ("bundle",):
            raise gitlocal.NsError("no")
        return orig(*a, **k)

    monkeypatch.setattr(gitlocal, "_git", boom)
    with pytest.raises(gitlocal.NsError):
        gitlocal.snapshot_bundle(repo, kind="history")
    assert not os.path.exists(made[-1])


def raw(srv, path):
    conn = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=10)
    conn.request("GET", path)
    reply = conn.getresponse()
    reply.read()
    conn.close()
    return reply.status, dict(reply.getheaders())


def test_ticket_is_single_use_and_redirects_without_token(server):  # noqa: F811
    ticket = server.new_ticket()
    status, headers = raw(server, f"/open/{ticket}")
    assert status == 303 and headers["Location"] == "/" and "ns_office_" in headers["Set-Cookie"]
    assert "tok" not in headers["Location"]
    assert raw(server, f"/open/{ticket}")[0] == 403
    assert raw(server, "/open/nope")[0] == 403


def test_a_ticket_expires_and_expiry_prunes_the_others(server):  # noqa: F811
    clock = [1000.0]
    server.ticket_clock = lambda: clock[0]
    old, live = server.new_ticket(), None
    clock[0] += office.TICKET_TTL_SECONDS - 1
    live = server.new_ticket()
    clock[0] += 2  # old is now past its time, live is not
    assert server.use_ticket(live) is True
    assert server._tickets == {}  # the expired one was pruned by the same call
    assert server.use_ticket(old) is False
    expired = server.new_ticket()
    clock[0] += office.TICKET_TTL_SECONDS + 1
    assert server.use_ticket(expired) is False


def test_empty_and_undecodable_tickets_are_refused_without_a_cookie(server):  # noqa: F811
    server.new_ticket()
    for path in ("/open/", "/open/%ff%fe"):
        status, headers = raw(server, path)
        assert status == 403 and "Set-Cookie" not in headers


def test_the_ticket_cookie_opens_the_page_but_is_no_api_credential(server):  # noqa: F811
    cookie = None
    conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=10)
    conn.request("GET", f"/open/{server.new_ticket()}")
    reply = conn.getresponse()
    reply.read()
    cookie = reply.getheader("Set-Cookie").split(";")[0]
    for path, expected in (("/", 200), ("/api/jobs", 403)):
        conn.request("GET", path, headers={"Cookie": cookie})
        reply = conn.getresponse()
        reply.read()
        assert reply.status == expected, path
    conn.close()


def test_run_office_shows_token_when_asked(s3, monkeypatch, capsys):  # noqa: F811
    opened = []
    monkeypatch.setattr(office.webbrowser, "open", opened.append)
    monkeypatch.setattr(office, "_can_open_browser", lambda: True)
    monkeypatch.setenv(office.SHOW_TOKEN_ENV, "1")
    monkeypatch.setattr(office.OfficeServer, "serve_forever", lambda self, *a, **k: (_ for _ in ()).throw(KeyboardInterrupt))
    office.run_office(s3, "bucket", "dev", 0, True)
    url = capsys.readouterr().out.strip()
    assert "/?token=" in url and opened == [url]


def test_thread_cap_drops_when_full(server, monkeypatch):  # noqa: F811
    monkeypatch.setattr(office, "THREAD_WAIT_SECONDS", 0.05)
    for _ in range(office.MAX_REQUEST_THREADS):
        assert server._slots.acquire(blocking=False)
    closed = []
    monkeypatch.setattr(server, "shutdown_request", closed.append)
    server.process_request("req", ("127.0.0.1", 1))
    assert closed == ["req"]


@pytest.mark.parametrize("offset", ["%D9%A3", "+5", "%205", "1e3", "-2", "9" * 30])
def test_offset_accepts_only_ascii_digits(server, offset):  # noqa: F811
    status = call(server, f"/api/jobs/j20240101-000000-abcdef/log?offset={offset}", {"X-Ns-Token": "tok"})[0]
    assert status == 400


def test_same_second_same_size_edit_is_in_the_snapshot(repo):
    """The temporary index keeps the real index's mtime, so git's racy-clean check still re-reads
    a tracked file whose stat data matches: a same-size edit in the same second must not be lost."""
    (repo / "same.txt").write_text("one\n")
    git("add", "same.txt", cwd=repo)
    git("commit", "-qm", "s", cwd=repo)
    index = repo / ".git" / "index"
    target = repo / "same.txt"
    target.write_text("two\n")
    stamp = index.stat().st_mtime_ns
    os.utime(target, ns=(stamp, stamp))  # file looks exactly as old as the index entry
    snap = gitlocal.snapshot_bundle(repo, kind="history")
    try:
        shown = subprocess.run(["git", "show", f"{snap.commit}:same.txt"], cwd=repo, capture_output=True,
                               text=True, check=True).stdout
    finally:
        snap.path.unlink()
    assert shown == "two\n"