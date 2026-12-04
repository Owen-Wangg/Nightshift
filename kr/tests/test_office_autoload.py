"""The office page finds office_static/m-*.js by itself: a new module file needs no edit to index.html or a test list.

The tests work on a copy of office_static (office.static_dir is pointed at it), so a dropped file never shows up in
other tests that run at the same time under pytest-xdist."""

from __future__ import annotations

import re
import shutil
from importlib import resources
from pathlib import Path

import pytest
from test_office import call, s3, server  # noqa: F401  (fixtures)

from kiro_remote import office

REAL = Path(str(resources.files("kiro_remote").joinpath("office_static")))
DROPPED = "m-zz-autoload-probe.js"


@pytest.fixture
def folder(tmp_path, monkeypatch):
    copy = tmp_path / "office_static"
    shutil.copytree(REAL, copy)
    monkeypatch.setattr(office, "static_dir", lambda: copy)
    return copy


def drop(folder: Path, name: str = DROPPED, first: str = "'use strict';") -> None:
    (folder / name).write_text(f"{first}\nwindow.krOffice.register({{ name: 'zz-autoload-probe', init() {{}} }});\n", encoding="utf-8")


def tags(body: str) -> list[tuple[str, str]]:
    return re.findall(r'<script nonce="([^"]+)" src="/static/([^"]+)"></script>', body)


def test_a_dropped_file_is_loaded_with_the_nonce_and_served(server, folder):  # noqa: F811
    drop(folder)
    status, headers, body = call(server, "/?token=tok")
    nonce = re.search(r"script-src 'nonce-([\w-]+)'", headers["Content-Security-Policy"]).group(1)
    found = tags(body.decode())
    assert status == 200 and (nonce, DROPPED) in found
    assert all(n == nonce for n, _ in found) and "__KR_MODULES__" not in body.decode()
    assert call(server, f"/static/{DROPPED}")[0] == 200


def test_the_page_loads_office_first_then_every_module_in_order():
    names = office.module_files()
    assert [name for _, name in tags(office.render_index("t", "n"))] == ["office.js", *names]
    assert sorted(names) == sorted(p.name for p in REAL.glob("m-*.js"))  # every file, once
    assert names == office.module_files()  # the same order on every call


def test_the_order_comment_moves_a_file_and_unmarked_files_load_last(folder):
    drop(folder)
    assert office.module_files()[-1] == DROPPED  # no comment: the default order, after every numbered module
    drop(folder, first="// kr-order: 1")
    assert office.module_files()[0] == DROPPED
    drop(folder, first="// kr-order: nope")
    assert office.module_files()[-1] == DROPPED
    drop(folder, "m-zz-autoload-aaa.js", "// kr-order: 5000")
    drop(folder, "m-zz-autoload-bbb.js", "// kr-order: 5000")
    assert office.module_files()[-2:] == ["m-zz-autoload-aaa.js", "m-zz-autoload-bbb.js"]  # equal order: by name


def test_only_m_files_with_a_plain_name_are_modules(folder):
    for name in ("m-Bad_Name.js", "m-x.css", "x-m-y.js"):
        (folder / name).write_text("x", encoding="utf-8")
    names = office.module_files()
    assert not {"m-Bad_Name.js", "m-x.css", "x-m-y.js", "demo.js", "office.js"} & set(names)
