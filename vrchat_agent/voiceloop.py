"""The M1 voice loop without a brain: hear a line, answer "I heard you say ...".

It proves ears -> transcript -> mouth -> VRChat end to end before any model
is involved, so it costs no tokens. Replies run on the main thread: the
transcriber keeps listening while the mouth talks, so a person talking
over the reply cuts it short (barge-in).
"""

from __future__ import annotations

import json
import queue
import time
from datetime import datetime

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


def run_echo(args) -> None:
    out = OscOut(args.host, args.port)
    out.install_safety()
    out.release_all()
    from . import watchdog
    watchdog.start(args.host, args.port)   # lets go of push-to-talk if we're killed

    voice, warning = load_voice(args.voice)
    if warning:
        print(warning, flush=True)
    lines: queue.Queue = queue.Queue()
    ears = Ears(lambda text, seconds: lines.put((text, seconds)))
    ears.start()
    mouth = Mouth(out, voice, interrupt=TalkOver(ears) if not args.no_barge_in else None)
    driver = Driver(out, None, None, mic_mode="ptt")
    panel, hotkey = start_operator(driver, args, on_panic=mouth.cancel,
                                   extra_state={"speaking": lambda: mouth.speaking,
                                                "hearing": lambda: ears.talking})
    print(f"listening to VRChat, speaking into {mouth.device.name} with push-to-talk "
          f"(voice {voice.spec}). Ctrl+C to stop.", flush=True)
    try:
        while True:
            text, seconds = lines.get()
            while not lines.empty():          # answer only the latest line
                text, seconds = lines.get()
            stamp = datetime.now().strftime("%H:%M:%S")
            print(f"{stamp} heard ({seconds:.1f}s): {text}", flush=True)
            reply = f"I heard you say: {text}"
            if panel is not None:
                panel.event("heard", text, seconds=round(seconds, 1))
                panel.event("said", reply)
            if args.chatbox:
                out.chat(reply[:144])
            result = mouth.say(reply)
            print(f"{stamp} said: {json.dumps(result)}", flush=True)
            if panel is not None and result.get("cut"):
                panel.event("info", "reply cut short: talked over or stopped")
    except KeyboardInterrupt:
        pass
    finally:
        mouth.cancel()
        out.button("Voice", False)
        if hotkey is not None:
            hotkey.stop()
        if panel is not None:
            panel.stop()
        driver.close()
        ears.stop()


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
