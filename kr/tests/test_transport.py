"""Transport details of remote.py with a fake shell: decoding across a reconnect and bounded capture."""

from __future__ import annotations

import asyncio
import types

from kiro_remote import remote as r


def frame(channel, payload=b""):
    return types.SimpleNamespace(channel=channel, payload=payload)


def read_all(frames, flt, guard, on_frame=None):
    """Run Remote._read over frames; on_frame(i) runs before frame i is delivered."""
    from bedrock_agentcore.runtime.shell import ShellChannel

    class Shell:
        def __aiter__(self):
            return self._gen()

        async def _gen(self):
            for i, payload in enumerate(frames):
                if on_frame:
                    on_frame(i)
                yield frame(ShellChannel.STDOUT, payload)

    ready, begun = asyncio.Event(), asyncio.Event()
    ready.set()
    asyncio.run(r.Remote._read(Shell(), flt, guard, ready, begun, ShellChannel))


def test_a_multibyte_character_split_across_replayed_frames_survives():
    flt, seen = r.OutputFilter(None, "tok"), []
    flt.on_text = seen.append
    guard = r.ReplayGuard()
    head = f"{r.begin_marker('tok')}\r\naaaa".encode()
    text = "é€\r\n".encode()  # é is 2 bytes, € is 3 bytes
    tail = f"{r.rc_marker('tok')}0\r\n".encode()
    replay = head + text
    # The reconnect happens after the full output arrived; the replay splits "€" while still inside it.
    frames = [replay, replay[:len(head) + 3], replay[len(head) + 3:], tail]
    read_all(frames, flt, guard, lambda i: guard.reconnected() if i == 1 else None)
    assert "".join(seen) == "aaaaé€" and "\ufffd" not in flt.text


def test_the_decoder_restarts_once_per_reconnect_not_per_frame():
    guard = r.ReplayGuard()
    assert guard.epoch == 0
    guard.reconnected()
    guard.reconnected()
    assert guard.epoch == 2


def test_captured_text_is_bounded_while_streaming(monkeypatch):
    monkeypatch.setattr(r.OutputFilter, "STREAM_CAPTURE_LIMIT", 100)
    seen = []
    flt = r.OutputFilter(seen.append, "tok")
    flt.feed(f"{r.begin_marker('tok')}\n")
    for i in range(200):
        flt.feed(f"{i:04d} " + "x" * 50 + "\n")
    assert len("".join(seen)) > 10000  # the caller received everything
    assert len(flt.text) <= 100 + 60 * 2 + 200  # only a tail is kept (a chunk may exceed the limit)


def test_captured_text_is_complete_without_a_streaming_callback():
    flt = r.OutputFilter(None, "tok")
    flt.feed(f"{r.begin_marker('tok')}\n")
    for _ in range(100):
        flt.feed("y" * 5000 + "\n")
    assert flt.feed(f"\n{r.rc_marker('tok')}0\n")
    assert len(flt.text) > 500000
