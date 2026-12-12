"""merge_remote: the warm venv is rebuilt when its file list changed or holds a startup hook no package owns."""

import os

import pytest

from kiro_remote import merge_remote as mr

posix_only = pytest.mark.skipif(os.name == "nt", reason="the merge job runs on the Linux VM")


class _Git:
    def out(self, *args, **kw):
        return "uv.lock\0"


def _env(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "uv").write_text("", encoding="utf-8", newline="\n")
    (bin_dir / "uv").chmod(0o755)
    (tmp_path / "uv.lock").write_bytes(b"lock")
    return {"PATH": str(bin_dir) + os.pathsep + "/usr/bin" + os.pathsep + "/bin", "KR_TEST_OUT": str(tmp_path / "out.txt")}, str(tmp_path / "cache")


def _site(venv):
    site = os.path.join(venv, "lib", "python3.12", "site-packages")
    os.makedirs(site, exist_ok=True)
    return site


def test_venv_key_includes_the_uv_version_and_platform():
    assert mr.venv_key(b"a", "py3.12", "uv 0.5|linux") != mr.venv_key(b"a", "py3.12", "uv 0.6|linux")
    assert mr.venv_key(b"a", "py3.12", "uv 0.5|linux") != mr.venv_key(b"a", "py3.12", "uv 0.5|macos")
    assert mr.venv_key(b"a", "py3.12") == mr.venv_key(b"a", "py3.12")


def test_a_pth_no_package_owns_is_found_and_an_owned_one_is_not(tmp_path):
    site = _site(str(tmp_path / "v"))
    dist = os.path.join(site, "pkg-1.dist-info")
    os.makedirs(dist)
    with open(os.path.join(dist, "RECORD"), "w", encoding="utf-8", newline="\n") as f:
        f.write("pkg.pth,sha256=x,1\n")
    for name in ("pkg.pth", "x.pth", "sitecustomize.py"):
        with open(os.path.join(site, name), "w", encoding="utf-8", newline="\n") as f:
            f.write("print(1)\n")
    found = sorted(os.path.basename(p) for p in mr.unowned_startup_files(str(tmp_path / "v")))
    assert found == ["sitecustomize.py", "x.pth"]


def test_venv_trust_follows_the_recorded_file_list(tmp_path):
    venv = str(tmp_path / "v")
    assert mr.venv_is_trusted(venv)  # nothing to distrust
    site = _site(venv)
    assert not mr.venv_is_trusted(venv)  # a venv with no recorded hash
    mr.seal_venv(venv)
    assert mr.venv_is_trusted(venv)
    with open(os.path.join(site, "newpkg.py"), "w", encoding="utf-8", newline="\n") as f:
        f.write("")
    assert not mr.venv_is_trusted(venv)


def test_seal_drops_a_venv_with_a_planted_hook(tmp_path):
    venv = str(tmp_path / "v")
    with open(os.path.join(_site(venv), "x.pth"), "w", encoding="utf-8", newline="\n") as f:
        f.write("import os\n")
    mr.seal_venv(venv)
    assert not os.path.exists(venv) and not os.path.exists(venv + ".files")


@posix_only
def test_a_pth_written_by_the_test_command_is_gone_before_the_next_run(tmp_path):
    env, cache = _env(tmp_path)
    venv = mr.warm_venv_path(str(tmp_path), _Git(), env, cache)
    site = os.path.join(venv, "lib", "python3.12", "site-packages")
    first = f'mkdir -p "{site}" && echo "print(1)" > "{site}/x.pth"'
    assert mr.run_test_command(first, str(tmp_path), _Git(), env, cache, lock_wait=0) == 0
    assert not os.path.exists(venv)  # poisoned: dropped right after the run
    # a clean run is sealed, then tampering between runs forces a rebuild
    assert mr.run_test_command(f'mkdir -p "{site}"', str(tmp_path), _Git(), env, cache, lock_wait=0) == 0
    assert mr.venv_is_trusted(venv)
    with open(os.path.join(site, "y.pth"), "w", encoding="utf-8", newline="\n") as f:
        f.write("print(2)\n")
    probe = f'test -e "{site}/y.pth" && echo present > "$KR_TEST_OUT" || echo gone > "$KR_TEST_OUT"'
    assert mr.run_test_command(probe, str(tmp_path), _Git(), env, cache, lock_wait=0) == 0
    assert (tmp_path / "out.txt").read_text(encoding="utf-8").strip() == "gone"
