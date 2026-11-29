"""Voice pieces without models or audio devices: resampling, sentence split,
push-to-talk handling and barge-in."""

import time

import numpy as np
import pytest

from vrchat_agent import mouth as mouth_mod
from vrchat_agent.ears import Decimator
from vrchat_agent.mouth import Mouth, sentences
from vrchat_agent.osc import OscIn, OscOut
from vrchat_agent.voiceloop import TalkOver

from .helpers import wait_for


def tone(freq, seconds=0.5, rate=48000):
    t = np.arange(int(seconds * rate)) / rate
    return np.sin(2 * np.pi * freq * t).astype(np.float32)


def test_decimator_keeps_speech_band_and_cuts_alias():
    for freq, keep in ((1000, True), (11000, False)):
        d = Decimator()
        x = tone(freq)
        y = np.concatenate([d(x[k:k + 480]) for k in range(0, len(x), 480)])
        assert len(y) == pytest.approx(len(x) / 3, abs=2)
        rms = float(np.sqrt(np.mean(y[200:] ** 2)))
        if keep:
            assert rms == pytest.approx(1 / np.sqrt(2), rel=0.05)
        else:
            assert rms < 0.05   # 11 kHz would alias to 5 kHz at 16 kHz


def test_sentences_split():
    assert sentences("Hi there! How are you? Good.") == ["Hi there!", "How are you?", "Good."]
    assert sentences("  ") == []


class FakeVoice:
    def synth(self, text):
        return np.zeros(2400, np.float32), 24000   # 0.1 s


class FakeDevice:
    name = "Fake Cable"


@pytest.fixture
def fake_play(monkeypatch):
    calls = []

    def play_out(device, data, rate, interrupt=None):
        calls.append(len(data))
        end = time.monotonic() + len(data) / rate
        while time.monotonic() < end:
            if interrupt is not None and interrupt():
                return True, 0
            time.sleep(0.01)
        return False, len(data)

    monkeypatch.setattr(mouth_mod, "play_out", play_out)
    return calls


def test_mouth_holds_ptt_for_the_whole_reply(fake_play):
    sink = OscIn(port=0).start()
    m = Mouth(OscOut(port=sink.port), FakeVoice(), device=FakeDevice())
    result = m.say("One. Two. Three.")
    assert result["spoken"] == 3 and not result["cut"]
    assert wait_for(lambda: len(sink.history["/input/Voice"]) >= 2)
    assert [a for _, a in sink.history["/input/Voice"]] == [(1,), (0,)]   # one press, one release
    sink.stop()


def test_mouth_stops_when_interrupted_and_releases(fake_play):
    sink = OscIn(port=0).start()
    flag = {"on": False}
    m = Mouth(OscOut(port=sink.port), FakeVoice(), device=FakeDevice(), interrupt=lambda: flag["on"])
    import threading
    threading.Timer(0.3, lambda: flag.update(on=True)).start()
    result = m.say(" ".join(f"Sentence {i}." for i in range(20)))
    assert result["cut"] and result["spoken"] < 20
    assert wait_for(lambda: sink.latest["/input/Voice"][1] == (0,))
    sink.stop()


def test_talk_over_needs_sustained_speech():
    class E:
        talking = False
    e = E()
    t = TalkOver(e, hold=0.2)
    assert not t()
    e.talking = True
    assert not t()          # just started
    time.sleep(0.25)
    assert t()              # still talking after hold
    e.talking = False
    assert not t()


@pytest.mark.skipif(__import__("sys").platform != "win32", reason="Windows audio")
def test_capture_module_then_cable_in_one_process():
    """soundcard refuses to load on a thread where comtypes already set up COM;
    procloop loads it first, so the voice still works after capture started."""
    import subprocess
    import sys

    code = ("import vrchat_agent.procloop, soundcard; "
            "print(len(soundcard.all_speakers()) >= 0)")
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr[-500:]
