"""Speaking: text to speech into the microphone VRChat records from.

The voice plays into a virtual output device whose recording side is a
microphone: "Dummy Output (Voicemod)" feeds the Voicemod mic, VB-CABLE
"CABLE Input" feeds "CABLE Output", Virtual Audio Cable "Line 1" feeds
"Line 1". The device that feeds the Windows default microphone is picked
first, so with Voicemod you and the AI share one mic (as in gmod-agent).

VRChat only transmits while push-to-talk is held, so the mouth holds
/input/Voice for the whole reply and lets go after the last sentence.
Replies are synthesized a sentence ahead, so speech starts after the first
sentence instead of the whole reply. It stops when `interrupt()` says so.

Device handling is adapted from gmod-agent's audio_win.py (GPL-3.0).
"""

from __future__ import annotations

import ctypes
import logging
import queue
import re
import threading
import time
from typing import Callable

import numpy as np

from .osc import OscOut

log = logging.getLogger(__name__)

CABLE_PATTERN = (r"Dummy Output \(Voicemod\)|CABLE Input|^Line \d+ \(Virtual Audio Cable\)"
                 r"|VoiceMeeter Input")
RATE = 48000


def _com_init() -> None:
    try:
        ctypes.windll.ole32.CoInitializeEx(None, 0)
    except (AttributeError, OSError):
        pass


def _family(name: str) -> str:
    """The driver part of a device name: "Microphone (Voicemod)" -> "voicemod"."""
    m = re.search(r"\(([^()]*)\)\s*$", name)
    return (m.group(1) if m else name).strip().lower()


def find_cable(pattern: str = CABLE_PATTERN, name: str | None = None):
    """The playback device that feeds the default microphone, else the first virtual cable."""
    import soundcard as sc

    if name:
        return sc.get_speaker(name)
    rx = re.compile(pattern, re.I)
    candidates = [s for s in sc.all_speakers() if rx.search(s.name)]
    try:
        fam = _family(sc.default_microphone().name)
        same = [s for s in candidates if _family(s.name) == fam]
        if same:
            return same[0]
    except Exception:
        pass
    return candidates[0] if candidates else None


def play_out(device, data: np.ndarray, rate: int, interrupt=None) -> tuple[bool, int]:
    """Play and block until the device has played it all, or until `interrupt` returns
    true (checked every 0.1 s). Returns (cut off, samples played)."""
    _com_init()
    written = 0
    with device.player(samplerate=rate) as player:
        step, cut = rate // 10, False
        for k in range(0, len(data), step):
            if interrupt is not None and interrupt():
                cut = True   # stop feeding; the last 0.1 s still plays out, no click
                break
            player.play(data[k:k + step])
            written = min(len(data), k + step)
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and getattr(player, "currentpadding", 0) > 0:
            time.sleep(0.01)
    return cut, written


def sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+", text.strip())
    return [p for p in parts if re.search(r"[A-Za-z0-9]", p)]


def to_rate(samples: np.ndarray, rate: int, to: int = RATE) -> np.ndarray:
    if rate == to or len(samples) == 0:
        return samples.astype(np.float32)
    n = int(len(samples) * to / rate)
    return np.interp(np.linspace(0, len(samples) - 1, n), np.arange(len(samples)),
                     samples).astype(np.float32)


class Mouth:
    def __init__(self, out: OscOut | None, voice, device=None, ptt: bool = True,
                 interrupt: Callable[[], bool] | None = None):
        self.out = out
        self.voice = voice
        self.device = device if device is not None else find_cable()
        if self.device is None:
            raise RuntimeError("no virtual audio cable found (Voicemod, VB-CABLE or Virtual Audio Cable)")
        self.ptt = ptt and out is not None
        self.interrupt = interrupt
        self._cancel = threading.Event()
        self._lock = threading.Lock()
        self.speaking = False

    def cancel(self) -> None:
        self._cancel.set()

    def _stop_now(self) -> bool:
        return self._cancel.is_set() or bool(self.interrupt and self.interrupt())

    def say(self, text: str) -> dict:
        """Speak `text`, blocking until done or interrupted."""
        parts = sentences(text)
        if not parts:
            return {"spoken": 0, "cut": False}
        with self._lock:
            self._cancel.clear()
            ready: queue.Queue = queue.Queue(maxsize=2)

            def synth():
                for p in parts:
                    if self._cancel.is_set():
                        break
                    x, r = self.voice.synth(p)
                    ready.put(to_rate(x, r))
                ready.put(None)

            threading.Thread(target=synth, name="tts", daemon=True).start()
            spoken, cut, t0 = 0, False, time.monotonic()
            first_at = None
            try:
                while True:
                    clip = ready.get()
                    if clip is None:
                        break
                    if self._stop_now():
                        cut = True
                        break
                    if not self.speaking:
                        self.speaking = True
                        first_at = time.monotonic() - t0
                        if self.ptt:
                            self.out.button("Voice", True)
                            time.sleep(0.15)   # VRChat opens the mic a moment after the press
                    pad = np.zeros(int(RATE * 0.05), np.float32)
                    cut, _ = play_out(self.device, np.concatenate([pad, np.clip(clip, -1, 1), pad]),
                                      RATE, self._stop_now)
                    if cut:
                        break
                    spoken += 1
            finally:
                self._cancel.set()   # stop the synth thread if we left early
                if self.speaking:
                    time.sleep(0.15)
                    if self.ptt:
                        self.out.button("Voice", False)
                self.speaking = False
        return {"spoken": spoken, "of": len(parts), "cut": cut,
                "first_audio_s": round(first_at, 2) if first_at is not None else None,
                "seconds": round(time.monotonic() - t0, 2)}
