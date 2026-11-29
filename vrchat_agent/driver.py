"""One queue for every movement, so stop and panic can clear it.

Steps run one at a time on a worker thread. `stop()` drops everything
queued, cancels the running step and releases every input. `panic()` does
the same, clears the chatbox queue and mutes the mic.

What /input/Voice does depends on VRChat's mic mode (its OSCQuery
description says so):

- Push to Talk (the default here, and what the agent wants: hold to speak):
  1 = mic open, 0 = muted. Muting is sending 0, which is always safe.
- Toggle Mic: a 0 -> 1 change toggles, so pressing blindly could *unmute*.
  The driver reads MuteSelf first (OSCQuery, else the last OSC echo), only
  presses when it knows the mic is on, and checks that it went off.
"""

from __future__ import annotations

import queue
import threading
import time
from concurrent.futures import Future
from typing import Any, Callable

from .body import Body, Cancelled, hold
from .chat import Chatter
from .osc import OscIn, OscOut
from .oscquery import OscQuery


class Driver:
    def __init__(self, out: OscOut, osc_in: OscIn | None = None,
                 query: OscQuery | None = None, mic_mode: str = "ptt"):
        if mic_mode not in ("ptt", "toggle"):
            raise ValueError("mic_mode is 'ptt' or 'toggle'")
        self.mic_mode = mic_mode
        self.out = out
        self.osc_in = osc_in
        self.query = query
        self.body = Body(out, osc_in)
        self.chat = Chatter(out)
        self._queue: queue.Queue = queue.Queue()
        self._generation = 0
        self._lock = threading.Lock()
        self.current: str | None = None
        self._thread = threading.Thread(target=self._run, name="driver", daemon=True)
        self._thread.start()

    # -- queueing

    def do(self, name: str, fn: Callable[..., Any], *args, **kwargs) -> Future:
        """Queue a step. The future gets its result, or Cancelled."""
        fut: Future = Future()
        with self._lock:
            self._queue.put((self._generation, name, fn, args, kwargs, fut))
        return fut

    def walk(self, seconds, speed=1.0, run=False):
        return self.do(f"walk {seconds}s", self.body.walk, seconds, speed, run)

    def strafe(self, seconds, speed=1.0, run=False):
        return self.do(f"strafe {seconds}s", self.body.strafe, seconds, speed, run)

    def go(self, metres, speed=1.0, run=False, strafe=False):
        if self.osc_in is None:
            raise RuntimeError("walking a distance needs the OSC listener")
        return self.do(f"go {metres}m", self.body.walk_distance, metres, speed, run, strafe)

    def turn(self, degrees, value=1.0):
        if self.osc_in is not None:
            return self.do(f"turn {degrees}", self.body.turn_closed, degrees, None, value)
        return self.do(f"turn {degrees} (timed)", self.body.turn, degrees, value)

    def jump(self):
        return self.do("jump", self.body.jump)

    def pause(self, seconds):
        return self.do(f"wait {seconds}s", self.body._hold, seconds)

    def say(self, text: str) -> list[str]:
        return self.chat.say(text)

    def pending(self) -> list[str]:
        with self._queue.mutex:
            return [item[1] for item in self._queue.queue if item[0] == self._generation]

    # -- stopping

    def stop(self) -> None:
        """Drop the queue, cancel the running step, release every input."""
        with self._lock:
            self._generation += 1
            while True:
                try:
                    item = self._queue.get_nowait()
                except queue.Empty:
                    break
                item[5].set_exception(Cancelled())
            self.body.cancel()
        self.out.release_all()

    def panic(self) -> dict:
        """Stop everything, clear the chatbox queue and make sure the mic is muted."""
        t0 = time.monotonic()
        self.stop()
        self.chat.clear()
        result = {"stopped": True, "mute": self.mute()}
        result["ms"] = round((time.monotonic() - t0) * 1000)
        return result

    def muted(self) -> bool | None:
        """True / False when known, None when VRChat hasn't told us."""
        if self.query is not None and self.query.available:
            value = self.query.param("MuteSelf")
            if value is not None:
                return bool(value)
        if self.osc_in is not None:
            value = self.osc_in.param("MuteSelf")
            if value is not None:
                return bool(value)
        return None

    def mute(self, wait: float = 1.0) -> str:
        if self.mic_mode == "ptt":
            self.out.button("Voice", False)
            return "push-to-talk released"
        state = self.muted()
        if state is None:
            return "unknown: not pressing Voice, it's a toggle"
        if state:
            return "already muted"
        self.out.tap("Voice", 0.1)
        end = time.monotonic() + wait
        while time.monotonic() < end:
            hold(0.05)
            if self.muted():
                return "muted"
        return "pressed Voice but MuteSelf didn't change"

    # -- worker

    def _run(self) -> None:
        while True:
            item = self._queue.get()
            if item is None:
                return
            generation, name, fn, args, kwargs, fut = item
            if generation != self._generation or not fut.set_running_or_notify_cancel():
                if not fut.done():
                    fut.set_exception(Cancelled())
                continue
            self.body.clear_cancel()
            if generation != self._generation:  # stop() landed in between
                fut.set_exception(Cancelled())
                continue
            self.current = name
            try:
                fut.set_result(fn(*args, **kwargs))
            except Cancelled as e:
                fut.set_exception(e)
            except Exception as e:  # keep the worker alive
                fut.set_exception(e)
            finally:
                self.current = None

    def close(self) -> None:
        self.stop()
        self.chat.close()
        self._queue.put(None)
