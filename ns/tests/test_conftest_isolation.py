"""conftest: tests never touch the real ns config dir; guard wrapper files skip on old Python."""

from __future__ import annotations

import os
from pathlib import Path

from conftest import skip_on_old_python


def test_config_dir_is_a_temp_dir():
    from nightshift.config import config_dir

    assert Path(os.environ["NS_CONFIG_DIR"]) == config_dir()
    assert config_dir() not in (Path.home() / ".kiro-remote", Path.home() / ".nightshift")


def test_skip_only_wrapper_files_on_old_python():
    assert skip_on_old_python("ns/tests/test_guard_hook.py", (3, 10))
    assert skip_on_old_python("ns\\tests\\test_guard_improvements.py", (3, 10))
    assert not skip_on_old_python("ns/tests/test_guard_launcher.py", (3, 10))
    assert not skip_on_old_python("ns/tests/test_guard_fuzz.py", (3, 10))
    assert not skip_on_old_python("ns/tests/test_guard_hook.py", (3, 12))
