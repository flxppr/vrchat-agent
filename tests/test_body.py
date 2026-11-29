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
