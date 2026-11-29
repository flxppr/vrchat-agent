"""The M1 voice loop without a brain: hear a line, answer "I heard you say ...".

It proves ears -> transcript -> mouth -> VRChat end to end before any model
is involved, so it costs no tokens. Replies run on their own thread: the
transcriber keeps listening while the mouth talks, so a person talking
over the reply cuts it short (barge-in).
"""

from __future__ import annotations

import json
import queue
import threading
import time
from datetime import datetime
from typing import Callable

from .driver import Driver
from .ears import Ears
from .mouth import Mouth
from .osc import OscOut
from .panel import start_operator
from .speech import load_voice


class TalkOver:
    """True once someone has been talking for `hold` seconds during our reply."""

    def __init__(self, ears: Ears, hold: float = 0.5):
        self.ears, self.hold = ears, hold
        self.since: float | None = None

    def __call__(self) -> bool:
        if self.ears.talking:
            self.since = self.since or time.monotonic()
            return time.monotonic() - self.since >= self.hold
        self.since = None
        return False


def echo_reply(text: str) -> str:
    return f"I heard you say: {text}"


class VoiceLoop:
    """Ears -> reply -> mouth on its own thread, startable and stoppable.

    `reply(text)` makes the answer (the fixed echo for now; the brain plugs
    in here later). `on_event(kind, text, **data)` reports heard / said /
    info lines to whoever shows them (the CLI, the panel, the menu).
    """

    def __init__(self, out: OscOut, voice, on_event: Callable[..., None] | None = None,
                 reply: Callable[[str], str] = echo_reply, chatbox: bool = False,
                 barge_in: bool = True):
        self.out = out
        self.voice = voice
        self.on_event = on_event or (lambda *a, **k: None)
        self.reply = reply
        self.chatbox = chatbox
        self.lines: queue.Queue = queue.Queue()
        self.ears = Ears(lambda text, seconds: self.lines.put((text, seconds)))
        self.mouth: Mouth | None = None
        self.barge_in = barge_in
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def speaking(self) -> bool:
        return bool(self.mouth and self.mouth.speaking)

    @property
    def hearing(self) -> bool:
        return self.ears.talking

    def start(self) -> "VoiceLoop":
        self.ears.start()
        self.mouth = Mouth(self.out, self.voice,
                           interrupt=TalkOver(self.ears) if self.barge_in else None)
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="voiceloop", daemon=True)
        self._thread.start()
        self.on_event("info", f"listening to VRChat, speaking into {self.mouth.device.name} "
                              f"with push-to-talk (voice {self.voice.spec})")
        return self

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                text, seconds = self.lines.get(timeout=0.2)
            except queue.Empty:
                continue
            while not self.lines.empty():          # answer only the latest line
                text, seconds = self.lines.get()
            self.on_event("heard", text, seconds=round(seconds, 1))
            try:
                answer = self.reply(text)
            except Exception as e:
                self.on_event("warn", f"reply failed: {e}")
                continue
            if not answer:
                continue
            self.on_event("said", answer)
            if self.chatbox:
                self.out.chat(answer[:144])
            result = self.mouth.say(answer)
            if result.get("cut"):
                self.on_event("info", "reply cut short: talked over or stopped")

    def cut(self) -> None:
        """Stop talking now (the loop keeps listening)."""
        if self.mouth is not None:
            self.mouth.cancel()
        self.out.button("Voice", False)

    def stop(self) -> None:
        self._stop.set()
        self.cut()
        if self._thread is not None:
            self._thread.join(2)
        self.ears.stop()
        # restartable, on the same transcriber so the models aren't loaded again
        self.ears = Ears(lambda text, seconds: self.lines.put((text, seconds)),
                         transcriber=self.ears.transcriber)


def run_echo(args) -> None:
    out = OscOut(args.host, args.port)
    out.install_safety()
    out.release_all()
    from . import watchdog
    watchdog.start(args.host, args.port)   # lets go of push-to-talk if we're killed

    voice, warning = load_voice(args.voice)
    if warning:
        print(warning, flush=True)
    driver = Driver(out, None, None, mic_mode="ptt")
    panel_ref: dict = {}

    def show(kind, text, **data):
        stamp = datetime.now().strftime("%H:%M:%S")
        extra = f" ({data['seconds']:.1f}s)" if "seconds" in data else ""
        print(f"{stamp} {kind}{extra}: {text}", flush=True)
        if panel_ref.get("panel") is not None:
            panel_ref["panel"].event(kind, text, **data)

    loop = VoiceLoop(out, voice, show, chatbox=args.chatbox, barge_in=not args.no_barge_in)
    loop.start()
    panel, hotkey = start_operator(driver, args, on_panic=loop.cut,
                                   extra_state={"speaking": lambda: loop.speaking,
                                                "hearing": lambda: loop.hearing})
    panel_ref["panel"] = panel
    print("Ctrl+C to stop.", flush=True)
    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        loop.stop()
        if hotkey is not None:
            hotkey.stop()
        if panel is not None:
            panel.stop()
        driver.close()


def run_hear(args) -> None:
    """Print what VRChat's audio says, nothing else."""
    def show(text, seconds):
        print(f"{datetime.now():%H:%M:%S} ({seconds:.1f}s) {text}", flush=True)

    ears = Ears(show).start()
    print("listening to VRChat only. Ctrl+C to stop.", flush=True)
    end = time.monotonic() + args.seconds if args.seconds else None
    try:
        while end is None or time.monotonic() < end:
            time.sleep(0.2)
    except KeyboardInterrupt:
        pass
    finally:
        ears.stop()


def run_speak(args) -> None:
    """Say one line into VRChat (holding push-to-talk unless --no-ptt)."""
    out = OscOut(args.host, args.port)
    out.install_safety()
    voice, warning = load_voice(args.voice)
    if warning:
        print(warning, flush=True)
    mouth = Mouth(out, voice, ptt=not args.no_ptt)
    print(json.dumps({"device": mouth.device.name, **mouth.say(" ".join(args.text))}), flush=True)
