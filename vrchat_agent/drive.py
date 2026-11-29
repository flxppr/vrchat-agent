"""`vrchat-agent drive`: type moves into the driver's queue.

    go 3; turn 90; go -1.5     walk 3 m, turn right 90, back up 1.5 m
    walk 2 | run 2 | strafe -1  timed moves (seconds; strafe - is left)
    jump | wait 1.5             jump, or pause the queue
    say <text>                  chatbox, paged when long
    stop                        drop the queue and release everything
    panic                       stop, clear the chatbox and mute the mic
    status | quit

Commands on one line separated by ';' are queued in order. stop and panic
act at once, even while a step is running.
"""

from __future__ import annotations

import json
import sys
import time
from concurrent.futures import Future

from .driver import Driver
from .osc import OscIn, OscOut
from .oscquery import OscQuery


PANEL = None   # the operator panel, when running


def _report(name: str, fut: Future) -> None:
    def done(f: Future) -> None:
        exc = f.exception()
        if exc is not None:
            line = f"{name}: {type(exc).__name__} {exc}".rstrip()
        elif f.result() is not None:
            line = f"{name}: {json.dumps(f.result())}"
        else:
            line = f"{name}: done"
        print("  " + line, flush=True)
        if PANEL is not None:
            PANEL.event("move", line)
    fut.add_done_callback(done)


def execute(driver: Driver, line: str) -> bool:
    """Run one command. False means quit."""
    parts = line.strip().split(maxsplit=1)
    if not parts:
        return True
    cmd, rest = parts[0].lower(), (parts[1] if len(parts) > 1 else "")
    nums = [float(x) for x in rest.split()] if cmd not in ("say",) and rest else []
    flags = rest.lower().split()

    if cmd in ("quit", "exit", "q"):
        return False
    if cmd == "stop":
        driver.stop()
        print("  stopped", flush=True)
        return True
    if cmd == "panic":
        print(f"  panic: {json.dumps(driver.panic())}", flush=True)
        return True
    if cmd == "status":
        print(f"  running: {driver.current}  queued: {driver.pending()}  "
              f"muted: {driver.muted()}", flush=True)
        return True
    if cmd == "say":
        print(f"  say: {len(driver.say(rest))} page(s)", flush=True)
        if PANEL is not None:
            PANEL.event("said", rest, via="chatbox")
        return True

    try:
        if cmd == "go":
            fut = driver.go(nums[0])
        elif cmd == "walk":
            fut = driver.walk(nums[0], nums[1] if len(nums) > 1 else 1.0)
        elif cmd == "back":
            fut = driver.walk(nums[0], -1.0)
        elif cmd == "run":
            fut = driver.walk(nums[0], 1.0, run=True)
        elif cmd == "strafe":
            fut = driver.strafe(abs(nums[0]), 1.0 if nums[0] >= 0 else -1.0)
        elif cmd == "turn":
            fut = driver.turn(nums[0])
        elif cmd == "jump":
            fut = driver.jump()
        elif cmd == "wait":
            fut = driver.pause(nums[0])
        else:
            print(f"  unknown command {cmd!r} (see `vrchat-agent drive --help`)", flush=True)
            return True
    except (IndexError, ValueError):
        print(f"  {cmd}: needs a number", flush=True)
        return True
    _report(line.strip(), fut)
    return True


def run_drive(args) -> None:
    out = OscOut(args.host, args.port)
    out.install_safety()
    out.release_all()  # clear anything a crashed run left held
    if not args.no_watchdog:
        from . import watchdog
        watchdog.start(args.host, args.port)
    osc_in = OscIn(args.host, args.listen_port).start()
    driver = Driver(out, osc_in, OscQuery(), mic_mode=args.mic)
    global PANEL
    from .panel import start_operator
    PANEL, hotkey = start_operator(driver, args)
    try:
        if args.script:
            for cmd in args.script.split(";"):
                execute(driver, cmd)
            while driver.current or driver.pending() or driver.chat.busy():
                time.sleep(0.05)
            time.sleep(0.1)  # let the last result print
            return
        print(__doc__.split("\n\n", 1)[1].rstrip(), flush=True)
        for line in sys.stdin:
            keep = True
            for cmd in line.split(";"):
                keep = execute(driver, cmd) and keep
            if not keep:
                break
    finally:
        if hotkey is not None:
            hotkey.stop()
        if PANEL is not None:
            PANEL.stop()
        driver.close()
        osc_in.stop()
