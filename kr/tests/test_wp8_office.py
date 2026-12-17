"""WP8: ns naming, the dead-link page, cost, ticket default, debug log, browser opening, link trust."""
import http.client
import re
import time

import pytest
from test_office import BUCKET, DEV, J1, api, call, finished_job, put_result, s3, server  # noqa: F401

from nightshift import office


def static(name):
    return (office.static_dir() / name).read_text(encoding="utf-8")


def test_no_visible_kr_command_is_left_in_the_page():
    text = static("office.js") + static("index.html") + static("m-helpdesk.js") + static("m-blueprint.js")
    assert not re.search(r"\bkr (logs|keys|doctor|resume|fetch|run|admin|upgrade|attach|cancel|fan|flow|stop)\b", text)
    assert "<title>Nightshift office</title>" in static("index.html") and "<h1>Nightshift office</h1>" in static("index.html")


def test_allow_list_accepts_ns_night_and_kr():
    line = next(x for x in static("m-helpdesk.js").splitlines() if "SAFE_CMD =" in x)
    assert "(?:ns|night|kr) (?:stop|upgrade|doctor)" in line


def test_index_without_a_valid_token_is_a_small_html_page(server):  # noqa: F811
    port = server.server_address[1]
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    conn.request("GET", "/?token=wrong")
    reply = conn.getresponse()
    body = reply.read().decode()
    assert reply.status == 403 and reply.getheader("Content-Type").startswith("text/html")
    assert "ns office" in body and "again" in body and "wrong" not in body
    conn.request("GET", "/open/not-a-ticket")
    reply = conn.getresponse()
    assert reply.status == 403 and "ns office" in reply.read().decode()
    conn.close()


def test_page_stops_polling_on_403():
    text = static("office.js")
    assert "r.status === 403" in text and "if (!authLost) pollTimer" in text and "if (authLost) return;" in text


def test_a_github_link_needs_a_known_repo():
    assert "trusted: trustedRepos.length > 0 && trustedRepos.includes(repo)" in static("office.js")


def test_usage_is_read_as_numbers_only():
    assert office._usage({"cost_usd": 0.5, "cost_source": "reported", "turns": 3, "duration_ms": 1200}) == \
        {"cost_usd": 0.5, "turns": 3, "duration_ms": 1200, "cost_source": "reported"}
    assert office._usage({"cost_usd": None, "cost_source": "unknown", "turns": None, "duration_ms": None}) is None
    assert office._usage({"cost_usd": "5", "turns": True, "duration_ms": -1}) is None
    assert office._usage({"cost_usd": float("nan")}) is None
    assert office._usage("x") is None and office._usage(None) is None
    assert office._usage({"cost_usd": 1, "cost_source": "<script>"})["cost_source"] == "unknown"


def test_result_carries_usage(server, s3):  # noqa: F811
    finished_job(s3, J1, "0")
    put_result(s3, J1, status="clean", usage={"cost_usd": 0.25, "cost_source": "reported", "turns": 2, "duration_ms": 5000})
    jobs = api(server, "/api/jobs")[2]["jobs"]
    assert jobs[0]["result"]["usage"] == {"cost_usd": 0.25, "turns": 2, "duration_ms": 5000, "cost_source": "reported"}


def test_panel_and_header_show_cost():
    text = static("office.js")
    assert "row(dl, 'cost', cost)" in text and "'today ' + money(dt)" in text
    assert 'id="dayCost"' in static("index.html")


def test_empty_state_is_a_three_step_card():
    text = static("office.js")
    assert "ns doctor" in text and "ns run \"your task\"" in text and "Keep this tab open" in text


def test_ticket_url_is_the_default(s3, monkeypatch, capsys):  # noqa: F811
    opened = []
    monkeypatch.setattr(office.webbrowser, "open", opened.append)
    monkeypatch.setattr(office, "_can_open_browser", lambda: True)
    monkeypatch.delenv(office.SHOW_TOKEN_ENV, raising=False)
    monkeypatch.setattr(office.OfficeServer, "serve_forever", lambda self, *a, **k: (_ for _ in ()).throw(KeyboardInterrupt))
    office.run_office(s3, BUCKET, DEV, 0, True)
    captured = capsys.readouterr()
    url = captured.out.strip()
    assert "/open/" in url and "token" not in url and opened == [url]
    assert "Do not share this link" in captured.err + captured.out


@pytest.mark.parametrize("platform,env,expected", [
    ("linux", {}, False), ("linux", {"DISPLAY": ":0"}, True), ("linux", {"WAYLAND_DISPLAY": "wayland-0"}, True),
    ("darwin", {}, True), ("win32", {}, True)])
def test_browser_opens_on_linux_only_with_a_display(monkeypatch, platform, env, expected):
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(office.sys, "platform", platform)
    assert office._can_open_browser() is expected


def test_debug_logs_method_path_status_but_no_query_or_ticket(server, monkeypatch, capsys):  # noqa: F811
    monkeypatch.setenv(office.DEBUG_ENV, "1")
    call(server, "/api/jobs?limit=3&secret=abc", {"X-Kr-Token": "tok"})
    call(server, "/open/ticketvalue")
    err = ""
    for _ in range(100):   # the server prints after it sent the reply: wait for both lines
        err += capsys.readouterr().err
        if "GET /api/jobs 200" in err and "/open/<ticket>" in err:
            break
        time.sleep(0.05)
    assert "GET /api/jobs 200" in err and "secret" not in err and "limit" not in err
    assert "/open/<ticket>" in err and "ticketvalue" not in err


def test_debug_is_silent_by_default(server, monkeypatch, capsys):  # noqa: F811
    monkeypatch.delenv(office.DEBUG_ENV, raising=False)
    call(server, "/api/jobs", {"X-Kr-Token": "tok"})
    assert capsys.readouterr().err == ""


def test_debug_logs_the_exception_class(server, monkeypatch, capsys):  # noqa: F811
    monkeypatch.setenv(office.DEBUG_ENV, "1")
    monkeypatch.setattr(office.OfficeData, "jobs", lambda *a, **k: (_ for _ in ()).throw(ZeroDivisionError("boom")))
    assert call(server, "/api/jobs", {"X-Kr-Token": "tok"})[0] == 500
    err = ""
    for _ in range(100):   # the server prints after it sent the reply: wait for the line
        err += capsys.readouterr().err
        if "500 ZeroDivisionError" in err:
            break
        time.sleep(0.05)
    assert "500 ZeroDivisionError" in err and "boom" not in err
