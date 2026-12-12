from kiro_remote.remote import OutputFilter, begin_marker, rc_marker

TOKEN = "tok123"


def make():
    out: list[str] = []
    return OutputFilter(out.append, TOKEN), out


def start(f):
    f.feed(begin_marker(TOKEN) + "\n")


def test_line_shows_immediately_before_silence():
    f, out = make()
    start(f)
    assert f.feed("hello world\n") is False
    assert "".join(out) == "hello world"  # only the newline is held


def test_partial_line_without_newline_shows_immediately():
    f, out = make()
    start(f)
    f.feed("progress 50%")
    assert "".join(out) == "progress 50%"


def test_marker_prefix_tail_is_held_then_resolved():
    f, out = make()
    start(f)
    rc = rc_marker(TOKEN)
    f.feed("a\n" + rc[:5])
    assert "".join(out) == "a"
    f.feed(rc[5:] + "1")
    assert out == ["a"]
    assert f.feed("7\n") is True
    assert f.rc == 17
    assert f.text == "a"


def test_false_alarm_tail_is_released():
    f, out = make()
    start(f)
    f.feed("x\n__KR")
    assert "".join(out) == "x"
    f.feed("_nope\n")
    assert "".join(out) == "x\n__KR_nope"


def test_marker_char_by_char():
    f, _out = make()
    start(f)
    data = "line\n" + rc_marker(TOKEN) + "0\n"
    done = False
    for ch in data:
        done = f.feed(ch)
    assert done and f.rc == 0 and f.text == "line"
