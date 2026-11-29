"""Hearing: VRChat's own audio, cut into utterances and transcribed locally.

Capture is per process (procloop), so YouTube, Discord and other games
aren't heard, and neither is our own voice: VRChat doesn't play the local
mic back. That's why there's no echo canceller here, unlike gmod-agent,
which captures the whole speaker output.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Callable

import numpy as np

log = logging.getLogger(__name__)


def lowpass_taps(cutoff: float, rate: float, n: int = 63) -> np.ndarray:
    """Windowed-sinc low-pass FIR."""
    m = np.arange(n) - (n - 1) / 2
    h = np.sinc(2 * cutoff / rate * m) * np.hamming(n)
    return (h / h.sum()).astype(np.float32)


class Decimator:
    """Streaming 48 kHz -> 16 kHz (low-pass, then every third sample)."""

    def __init__(self, factor: int = 3, rate: int = 48000):
        self.factor = factor
        self.h = lowpass_taps(0.45 * rate / factor, rate)
        self.hist = np.zeros(len(self.h) - 1, np.float32)
        self.pos = 0  # input samples consumed so far

    def __call__(self, x: np.ndarray) -> np.ndarray:
        if len(x) == 0:
            return np.zeros(0, np.float32)
        y = np.convolve(np.concatenate([self.hist, x]), self.h, "valid")
        self.hist = np.concatenate([self.hist, x])[-(len(self.h) - 1):]
        start = (-self.pos) % self.factor
        self.pos += len(x)
        return y[start::self.factor].astype(np.float32)


class Ears:
    """Hear VRChat. `on_text(text, seconds)` gets each finished utterance."""

    def __init__(self, on_text: Callable[[str, float], None], pid: int | None = None,
                 transcriber=None):
        self.on_text = on_text
        self.pid = pid
        self.transcriber = transcriber
        self.decimate = Decimator()
        self.level = 0.0        # RMS of the last block, for a meter
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._capture = None

    @property
    def talking(self) -> bool:
        """Someone in VRChat is talking right now."""
        return bool(self.transcriber is not None and self.transcriber.active)

    def start(self) -> "Ears":
        from .procloop import ProcessCapture, find_pid
        from .speech import Transcriber

        pid = self.pid or find_pid()
        if pid is None:
            raise RuntimeError("VRChat.exe isn't running")
        if self.transcriber is None:
            self.transcriber = Transcriber(self.on_text)
        self._capture = ProcessCapture(pid).start()
        self._thread = threading.Thread(target=self._run, name="ears", daemon=True)
        self._thread.start()
        return self

    def feed(self, block48k: np.ndarray) -> None:
        """Push captured audio (frames x channels at 48 kHz) through to the transcriber."""
        mono = block48k.mean(axis=1) if block48k.ndim == 2 else block48k
        if len(mono):
            self.level = float(np.sqrt(np.mean(mono ** 2)))
        self.transcriber.feed(self.decimate(mono.astype(np.float32)))

    def _run(self) -> None:
        while not self._stop.is_set():
            time.sleep(0.03)
            block = self._capture.read()
            if len(block):
                self.feed(block)

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(1)
        if self._capture is not None:
            self._capture.stop()
