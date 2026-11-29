"""The agent behind the menu window: one object that owns the OSC link, the
movement queue, the voice loop and the kill switch.

Every call returns at once; slow work (loading the voice, speaking) runs on
threads, and everything worth showing goes out through `on_event(kind,
text, **data)` with kind one of heard, said, move, info, warn. The window
polls `status()` for the live state.
"""

from __future__ import annotations

import threading
import time
from typing import Callable

from . import watchdog
from .drive import _report, execute
from .driver import Driver
from .osc import VRCHAT_HOST, VRCHAT_IN_PORT, VRCHAT_OUT_PORT, OscIn, OscOut
from .oscquery import OscQuery, find_port

VOICES = ["pocket:MrHat", "pocket:Greggy", "pocket:STONE", "pocket:developer-1",
          "kokoro:am_michael", "kokoro:af_heart"]


class AgentApp:
    def __init__(self, on_event: Callable[..., None] | None = None, host: str = VRCHAT_HOST,
                 port: int = VRCHAT_IN_PORT, listen_port: int = VRCHAT_OUT_PORT,
                 hotkey: str = "ctrl+alt+end", use_watchdog: bool = True):
        self.on_event = on_event or (lambda *a, **k: None)
        self.host, self.port, self.listen_port = host, port, listen_port
        self.hotkey_combo = hotkey
        self.use_watchdog = use_watchdog
        self.out = OscOut(host, port)
        self.osc_in: OscIn | None = None
        self.driver: Driver | None = None
        self.hotkey = None
        self.voice = None
        self.voice_spec: str | None = None
        self.loop = None
        self._busy: set[str] = set()   # long jobs running: "voice", "speak", "loop"
        self._lock = threading.Lock()
        self._vrchat = (0.0, None)      # (checked at, pid)

    # -- lifetime

    def start(self) -> "AgentApp":
        self.out.release_all()          # clear anything a crashed run left held
        if self.use_watchdog:
            watchdog.start(self.host, self.port)
        try:
            self.osc_in = OscIn(self.host, self.listen_port).start()
        except OSError as e:
            self.osc_in = None
            self.on_event("warn", f"not listening to VRChat: {e} Turns and walks run on timers.")
        self.driver = Driver(self.out, self.osc_in, OscQuery(), mic_mode="ptt")
        if self.hotkey_combo and self.hotkey_combo != "none":
            from .hotkey import Hotkey
            self.hotkey = Hotkey(self.hotkey_combo, self.panic).start()
            if self.hotkey.active:
                self.on_event("info", f"kill switch: {self.hotkey_combo}")
            else:
                self.on_event("warn", f"kill switch off: {self.hotkey.error}")
        return self

    def close(self) -> None:
        if self.loop is not None:
            self.loop.stop()
        if self.hotkey is not None:
            self.hotkey.stop()
        if self.driver is not None:
            self.driver.close()
        if self.osc_in is not None:
            self.osc_in.stop()
        self.out.release_all()

    # -- status

    def vrchat_pid(self) -> int | None:
        checked, pid = self._vrchat
        if time.monotonic() - checked > 3.0:   # tasklist is slow; look every few seconds
            from .procloop import find_pid
            pid = find_pid()
            self._vrchat = (time.monotonic(), pid)
        return pid

    def status(self) -> dict:
        d = self.driver
        last = None
        if self.osc_in is not None and self.osc_in.latest:
            last = max(t for t, _ in self.osc_in.latest.values())
        return {
            "vrchat": self.vrchat_pid() is not None,
            "oscquery_port": find_port() if self.vrchat_pid() else None,
            "osc_heard_ago": (time.monotonic() - last) if last else None,
            "listening": self.osc_in is not None,
            "current": d.current if d else None,
            "queued": d.pending() if d else [],
            "ptt_held": "Voice" in self.out._active_buttons,
            "loop": bool(self.loop and self.loop.running),
            "speaking": bool(self.loop and self.loop.speaking) or "speak" in self._busy,
            "hearing": bool(self.loop and self.loop.running and self.loop.hearing),
            "busy": sorted(self._busy),
            "voice": self.voice_spec,
            "hotkey": self.hotkey_combo if self.hotkey and self.hotkey.active else None,
        }

    # -- movement and chat

    def command(self, line: str) -> None:
        """Movement commands like `go 3; turn 90; jump`, as in `vrchat-agent drive`."""
        for part in line.split(";"):
            if part.strip():
                execute(self.driver, part, self.on_event)

    def move(self, metres: float, run: bool = False, strafe: bool = False) -> None:
        """Walk (or strafe: + right, - left) a distance; timed if VRChat isn't heard."""
        way = ("right" if metres >= 0 else "left") if strafe else ("forward" if metres >= 0 else "back")
        label = f"{'run' if run else 'strafe' if strafe else 'walk'} {way} {abs(metres):g} m"
        try:
            if self.osc_in is not None:
                fut = self.driver.go(metres, run=run, strafe=strafe)
            else:   # no velocities to watch: about 3 m/s walking, 4 running
                secs = abs(metres) / (4.0 if run else 3.0)
                sign = 1.0 if metres >= 0 else -1.0
                fut = (self.driver.strafe(secs, sign, run) if strafe else self.driver.walk(secs, sign, run))
        except RuntimeError as e:
            self.on_event("warn", f"{label}: {e}")
            return
        _report(label, fut, self.on_event)

    def chat(self, text: str) -> None:
        if text.strip():
            pages = self.driver.say(text)
            self.on_event("said", text, via="chatbox", pages=len(pages))

    def typing(self, on: bool) -> None:
        self.out.typing(on)

    def stop(self) -> None:
        self.driver.stop()
        if self.loop is not None:
            self.loop.cut()
        self.on_event("move", "stopped")

    def panic(self) -> dict:
        if self.loop is not None:
            self.loop.cut()
        result = self.driver.panic()
        self.on_event("warn", "PANIC: everything released, push-to-talk off", result=result)
        return result

    # -- voice

    def _job(self, name: str, fn: Callable[[], None]) -> bool:
        with self._lock:
            if name in self._busy:
                return False
            self._busy.add(name)

        def run():
            try:
                fn()
            except Exception as e:
                self.on_event("warn", f"{name} failed: {e}")
            finally:
                with self._lock:
                    self._busy.discard(name)
        threading.Thread(target=run, name=f"job-{name}", daemon=True).start()
        return True

    def _ensure_voice(self, spec: str) -> None:
        if self.voice is not None and self.voice_spec == spec:
            return
        from .speech import load_voice
        self.on_event("info", f"loading voice {spec} ...")
        engine, _, name = spec.partition(":")
        if engine == "pocket":
            name = name.lower()
        self.voice, warning = load_voice(f"{engine}:{name}" if name else engine)
        self.voice_spec = spec if not warning else self.voice.spec
        if warning:
            self.on_event("warn", warning)
        self.on_event("info", f"voice ready: {self.voice_spec}")

    def speak(self, text: str, spec: str = VOICES[0]) -> bool:
        """Say a line into VRChat with push-to-talk."""
        if not text.strip():
            return False

        def run():
            self._ensure_voice(spec)
            from .mouth import Mouth
            mouth = self.loop.mouth if self.loop and self.loop.mouth else Mouth(self.out, self.voice)
            self.on_event("said", text, via="voice")
            result = mouth.say(text)
            if result.get("cut"):
                self.on_event("info", "speech cut short")
        return self._job("speak", run)

    def start_loop(self, spec: str = VOICES[0], chatbox: bool = False, barge_in: bool = True) -> bool:
        if self.loop is not None and self.loop.running:
            return False

        def run():
            self._ensure_voice(spec)
            from .voiceloop import VoiceLoop
            if self.loop is not None and self.loop.voice is self.voice:
                self.loop.chatbox, self.loop.barge_in = chatbox, barge_in   # restart, models loaded
            else:
                self.on_event("info", "loading speech recognition ...")
                self.loop = VoiceLoop(self.out, self.voice, self.on_event, chatbox=chatbox,
                                      barge_in=barge_in)
            self.loop.start()
        return self._job("loop", run)

    def stop_loop(self) -> None:
        if self.loop is not None:
            self.loop.stop()
            self.on_event("info", "voice loop stopped")
