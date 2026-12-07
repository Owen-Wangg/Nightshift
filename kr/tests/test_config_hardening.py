import os
import time

import pytest

from kiro_remote import config
from kiro_remote.config import Config, KrError, State, file_lock, valid_session_id


def _cfg(**over):
    data = {"profile": None, "region": "ca-central-1", "prefix": "p", "developer": "d", "github_user": "g",
            "bucket": "b", "runtime_arn": "arn", "stack": "s"}
    data.update(over)
    return data


@pytest.mark.parametrize("key", ["region", "bucket", "runtime_arn"])
def test_empty_values_are_rejected(tmp_path, monkeypatch, key):
    import json
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path))
    (tmp_path / "config.json").write_text(json.dumps(_cfg(**{key: " "})))
    with pytest.raises(KrError, match=f"empty value for {key}.*config.json.bad"):
        Config.load()


def test_missing_keys_are_named(tmp_path, monkeypatch):
    import json
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path))
    data = _cfg()
    del data["bucket"]
    (tmp_path / "config.json").write_text(json.dumps(data))
    with pytest.raises(KrError, match="missing bucket.*config.json.bad"):
        Config.load()


def test_lock_in_unwritable_dir_fails_at_once(tmp_path, monkeypatch):
    def deny(*a, **k):
        raise PermissionError(13, "denied")
    monkeypatch.setattr(os, "open", deny)
    monkeypatch.setattr(os, "access", lambda *a, **k: False)
    start = time.monotonic()
    with pytest.raises(PermissionError), file_lock(tmp_path / "x.lock", timeout=5):
        pass
    assert time.monotonic() - start < 1


def test_valid_session_id():
    assert valid_session_id("kr-dev-" + "a" * 32)
    assert not valid_session_id("short")
    assert not valid_session_id("bad id " + "a" * 40)
    assert not valid_session_id("a" * 257)


def test_malformed_sessions_are_kept_and_flagged(tmp_path, monkeypatch):
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path))
    good = "kr-d-" + "a" * 32
    st = State()
    st.track_session(good)
    st.track_session("bad")
    st.save()
    loaded = State.load()
    assert {r.id for r in loaded.sessions} == {good, "bad"}
    assert loaded.malformed_sessions() == ["bad"]


def test_lock_token(tmp_path):
    f = tmp_path / "t"
    assert config._lock_token(f) is None
    f.write_text("abc")
    assert config._lock_token(f) == "abc"


def test_state_load_retries_on_permission_error(tmp_path, monkeypatch):
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path))
    (tmp_path / "state.json").write_text('{"session": null}')
    real = type(tmp_path).read_text
    calls = []

    def flaky(self, *a, **k):
        if self.name == "state.json" and len(calls) < 2:
            calls.append(1)
            raise PermissionError
        return real(self, *a, **k)
    monkeypatch.setattr(type(tmp_path), "read_text", flaky)
    monkeypatch.setattr(time, "sleep", lambda s: None)
    st = State.load()
    assert len(calls) == 2 and not st._unreadable


def test_state_load_unreadable_after_retries(tmp_path, monkeypatch):
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path))
    (tmp_path / "state.json").write_text("{}")
    monkeypatch.setattr(type(tmp_path), "read_text", lambda self, *a, **k: (_ for _ in ()).throw(PermissionError()))
    monkeypatch.setattr(time, "sleep", lambda s: None)
    assert State.load()._unreadable


def test_corrupt_state_is_set_aside_and_rename_failure_is_ignored(tmp_path, monkeypatch):
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path))
    p = tmp_path / "state.json"
    p.write_text("{not json")
    State.load()
    assert (tmp_path / "state.json.bad").exists() and not p.exists()
    p.write_text("{not json")

    def fail(*a, **k):
        raise OSError("busy")
    monkeypatch.setattr(os, "replace", fail)
    assert State.load().session is None and p.exists()


def test_unreadable_state_rename_failure_raises(tmp_path, monkeypatch):
    p = tmp_path / "state.json"
    p.write_text("{}")
    st = State()
    st._unreadable = True
    monkeypatch.setattr(os, "replace", lambda *a: (_ for _ in ()).throw(PermissionError()))
    with pytest.raises(KrError, match="can't be read"):
        st._refuse_to_overwrite_unreadable(p)
    monkeypatch.setattr(os, "replace", lambda *a: (_ for _ in ()).throw(FileNotFoundError()))
    st._refuse_to_overwrite_unreadable(p)


def test_lock_fails_at_once_even_when_os_access_wrongly_says_writable(tmp_path, monkeypatch):
    """Windows: os.access ignores ACLs, so it can say yes for a folder you cannot write to."""
    def deny(*a, **k):
        raise PermissionError(13, "denied")
    monkeypatch.setattr(os, "open", deny)
    monkeypatch.setattr(os, "access", lambda *a, **k: True)
    start = time.monotonic()
    with pytest.raises(PermissionError), file_lock(tmp_path / "x.lock", timeout=5):
        pass
    assert time.monotonic() - start < 1


def test_lock_contention_on_the_lock_file_alone_still_waits(tmp_path, monkeypatch):
    """Windows contention: only the lock file is refused (being deleted); the folder is writable."""
    real_open = os.open
    lock = tmp_path / "x.lock"

    def refuse_lock(path, *a, **k):
        if os.fspath(path) == os.fspath(lock):
            raise PermissionError(13, "delete pending")
        return real_open(path, *a, **k)
    monkeypatch.setattr(os, "open", refuse_lock)
    start = time.monotonic()
    with pytest.raises(PermissionError), file_lock(lock, timeout=0.3):
        pass
    assert time.monotonic() - start >= 0.3
    assert not [p for p in tmp_path.iterdir() if p.name.startswith(".kr-probe-")]

def test_dir_probe_never_uses_mkstemp(tmp_path, monkeypatch):
    """On Windows mkstemp retries PermissionError up to 2**31 - 1 times when os.access says yes,
    so the probe must make a single attempt (this hung the Windows CI job)."""
    import tempfile

    from kiro_remote import config as config_module

    def no_mkstemp(*a, **k):
        raise AssertionError("mkstemp used")
    monkeypatch.setattr(tempfile, "mkstemp", no_mkstemp)
    assert config_module._dir_writable(tmp_path) is True
    assert list(tmp_path.iterdir()) == []

    def deny(*a, **k):
        raise PermissionError(13, "denied")
    monkeypatch.setattr(os, "open", deny)
    assert config_module._dir_writable(tmp_path) is False