"""Driver tests against a fake VRChat: queue, stop, panic."""

import time

import pytest

from vrchat_agent.body import Cancelled
from vrchat_agent.driver import Driver
from vrchat_agent.osc import OscIn, OscOut

from .fake import FakeVRChat
from .helpers import wait_for


@pytest.fixture
def rig():
    listener = OscIn(port=0).start()
    fakes = []

    def make(mic_mode="toggle", **kw):
        fake = FakeVRChat(reply_port=listener.port, **kw)
        fakes.append(fake)
        driver = Driver(OscOut(port=fake.port), listener, mic_mode=mic_mode)
        return fake, driver

    yield make
    for f in fakes:
        f.stop()
    listener.stop()


def test_steps_run_in_order(rig):
    fake, d = rig()
    order = []
    a = d.do("a", lambda: order.append("a") or 1)
    b = d.do("b", lambda: order.append("b") or 2)
    assert a.result(2) == 1 and b.result(2) == 2
    assert order == ["a", "b"]
    d.close()


def test_stop_cancels_running_and_queued(rig):
    fake, d = rig()
    running = d.walk(5.0)
    queued = d.turn(90)
    assert wait_for(lambda: d.current is not None)
    t0 = time.monotonic()
    d.stop()
    with pytest.raises(Cancelled):
        running.result(1)
    with pytest.raises(Cancelled):
        queued.result(1)
    assert time.monotonic() - t0 < 0.5
    assert wait_for(lambda: fake.inbox.latest["/input/Vertical"][1] == (0.0,))
    # the queue works again afterwards
    assert d.do("after", lambda: "ok").result(2) == "ok"
    d.close()


def test_panic_mutes_when_unmuted(rig):
    fake, d = rig(muted=False)
    assert wait_for(lambda: d.muted() is False)
    result = d.panic()
    assert result["mute"] == "muted"
    assert fake.muted is True
    d.close()


def test_panic_never_unmutes(rig):
    fake, d = rig(muted=True)
    assert wait_for(lambda: d.muted() is True)
    assert d.panic()["mute"] == "already muted"
    assert fake.muted is True
    d.close()


def test_panic_leaves_voice_alone_when_state_unknown():
    sink = OscIn(port=0).start()
    d = Driver(OscOut(port=sink.port), osc_in=None, query=None, mic_mode="toggle")
    assert d.panic()["mute"].startswith("unknown")
    time.sleep(0.1)
    # only the release-all zero, never a press
    assert [a for _, a in sink.history["/input/Voice"]] == [(0,)]
    d.close()
    sink.stop()


def test_panic_in_push_to_talk_only_releases():
    sink = OscIn(port=0).start()
    d = Driver(OscOut(port=sink.port), osc_in=None, query=None)  # ptt is the default
    assert d.panic()["mute"] == "push-to-talk released"
    time.sleep(0.1)
    assert all(a == (0,) for _, a in sink.history["/input/Voice"])
    d.close()
    sink.stop()
