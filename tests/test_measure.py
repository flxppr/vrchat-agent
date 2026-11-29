"""Measurement tests against a fake VRChat (no game needed)."""

import time

import pytest

from vrchat_agent import body as body_mod
from vrchat_agent.body import Body
from vrchat_agent.measure import integrate, measure_turn
from vrchat_agent.osc import OscIn, OscOut

from .fake import FakeVRChat


@pytest.fixture
def tmp_data(tmp_path, monkeypatch):
    monkeypatch.setattr(body_mod, "data_dir", lambda: tmp_path)
    import vrchat_agent.measure as m
    monkeypatch.setattr(m, "data_dir", lambda: tmp_path)
    return tmp_path


def test_integrate_zero_order_hold():
    samples = [(1.0, 10.0), (2.0, 0.0)]
    assert integrate(samples, 0.0, 3.0) == pytest.approx(10.0)
    assert integrate(samples, 1.5, 3.0) == pytest.approx(5.0)


def test_measure_turn_against_fake(tmp_data):
    listener = OscIn(port=0).start()
    fake = FakeVRChat(reply_port=listener.port, deg_per_s=120.0)
    try:
        out = OscOut(port=fake.port)
        report = measure_turn(out, listener, values=(0.5, 1.0), durations=(0.3, 0.8), reps=1)
        assert report["ok"]
        assert report["results"][1.0]["deg_per_s"] == pytest.approx(120, rel=0.1)
        assert report["results"][0.5]["deg_per_s"] == pytest.approx(60, rel=0.1)
        speeds, calibrated = body_mod.turn_speeds()
        assert calibrated and speeds[1.0] == pytest.approx(120, rel=0.1)

        listener.clear_history()
        t0 = time.monotonic()
        Body(out).turn(90)
        time.sleep(0.3)
        angle = integrate(listener.samples("AngularY", t0 - 1), t0, time.monotonic())
        assert angle == pytest.approx(90, abs=10)
    finally:
        fake.stop()
        listener.stop()


def test_turn_closed_loop_against_fake():
    listener = OscIn(port=0).start()
    fake = FakeVRChat(reply_port=listener.port, deg_per_s=200.0)
    try:
        result = Body(OscOut(port=fake.port)).turn_closed(-90, listener)
        assert result["closed_loop"]
        assert result["final"] == pytest.approx(90, abs=12)  # degrees turned, either way
    finally:
        fake.stop()
        listener.stop()
