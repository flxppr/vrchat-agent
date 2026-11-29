"""OSC sender/listener tests on loopback ports (no game needed)."""

import pytest

from vrchat_agent.osc import OscIn, OscOut, fit_chatbox

from .helpers import wait_for


def test_fit_chatbox_limits():
    assert len(fit_chatbox("x" * 300)) == 144
    assert fit_chatbox("\n".join(str(i) for i in range(20))).count("\n") == 8


def test_send_types_and_release():
    sink = OscIn(port=0).start()
    out = OscOut(port=sink.port)
    out.axis("Vertical", 2.0)       # clamped to 1
    out.button("Jump", True)
    out.chat("hello", send_now=True, sound=False)
    out.typing(True)
    assert wait_for(lambda: "/chatbox/typing" in sink.latest)
    assert sink.latest["/input/Vertical"][1] == (1.0,)
    assert sink.latest["/input/Jump"][1] == (1,)
    assert sink.latest["/chatbox/input"][1] == ("hello", True, False)
    assert sink.latest["/chatbox/typing"][1] == (True,)

    out.release_all()
    assert wait_for(lambda: sink.latest["/input/Jump"][1] == (0,))
    assert wait_for(lambda: sink.latest["/input/Vertical"][1] == (0.0,))
    assert "/input/PanicButton" not in sink.latest
    assert wait_for(lambda: sink.latest.get("/input/Voice", (0, ()))[1] == (0,))
    sink.stop()


def test_unknown_input_rejected():
    out = OscOut(port=9)
    with pytest.raises(ValueError):
        out.axis("LookVertical", 1)
    with pytest.raises(ValueError):
        out.button("Fly", True)


def test_stop_without_start_does_not_hang():
    import time

    listener = OscIn(port=0)
    t0 = time.monotonic()
    listener.stop()
    assert time.monotonic() - t0 < 1.0
