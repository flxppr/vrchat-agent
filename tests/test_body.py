"""Body tests on loopback ports (no game needed)."""

from vrchat_agent.body import Body
from vrchat_agent.osc import OscIn, OscOut

from .helpers import wait_for


def test_walk_releases_axis_and_run():
    sink = OscIn(port=0).start()
    Body(OscOut(port=sink.port)).walk(0.05, 1.0, run=True)
    assert wait_for(lambda: sink.latest.get("/input/Run", (0, ()))[1] == (0,))
    values = [a[0] for _, a in sink.history["/input/Vertical"]]
    assert values == [1.0, 0.0]
    sink.stop()


def test_speed_at_interpolates_and_respects_deadzone():
    import pytest

    from vrchat_agent.body import speed_at

    speeds = {0.6: 55.0, 0.8: 160.0, 1.0: 280.0}
    assert speed_at(speeds, 0.7) == pytest.approx(107.5)
    assert speed_at(speeds, 1.0) == pytest.approx(280.0)
    with pytest.raises(ValueError):
        speed_at(speeds, 0.4)


def test_integrate_hypot_two_signals():
    import pytest

    from vrchat_agent.series import integrate_hypot

    xs = [(0.0, 3.0), (2.0, 0.0)]
    zs = [(1.0, 4.0), (2.0, 0.0)]
    # 0-1 s: |v| = 3; 1-2 s: |v| = 5
    assert integrate_hypot(xs, zs, 0.0, 3.0) == pytest.approx(8.0)


def test_walk_distance_against_fake():
    import pytest

    from .fake import FakeVRChat

    listener = OscIn(port=0).start()
    fake = FakeVRChat(reply_port=listener.port, walk=3.0)
    try:
        body = Body(OscOut(port=fake.port), listener)
        result = body.walk_distance(2.0)
        assert not result["blocked"]
        assert result["final"] == pytest.approx(2.0, abs=0.2)
        back = body.walk_distance(-1.0, run=True)
        assert back["final"] == pytest.approx(1.0, abs=0.2)
    finally:
        fake.stop()
        listener.stop()


def test_walk_distance_reports_blocked():
    from .fake import FakeVRChat

    listener = OscIn(port=0).start()
    fake = FakeVRChat(reply_port=listener.port, walk=3.0, wall_after=1.0)
    try:
        result = Body(OscOut(port=fake.port), listener).walk_distance(5.0)
        assert result["blocked"]
        assert result["final"] < 1.5
    finally:
        fake.stop()
        listener.stop()


def test_cancel_stops_a_walk_and_releases():
    import threading
    import time

    import pytest

    from vrchat_agent.body import Cancelled

    sink = OscIn(port=0).start()
    body = Body(OscOut(port=sink.port))
    threading.Timer(0.2, body.cancel).start()
    t0 = time.monotonic()
    with pytest.raises(Cancelled):
        body.walk(5.0)
    assert time.monotonic() - t0 < 0.5
    assert wait_for(lambda: sink.latest["/input/Vertical"][1] == (0.0,))
    sink.stop()
