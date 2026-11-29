"""Command line: move, chat, listen, measure and drive. No AI involved."""

from __future__ import annotations

import argparse
import json
import sys
import time

from .body import Body, calibration_path, load_calibration, turn_speeds
from .osc import OscIn, OscOut, VRCHAT_HOST, VRCHAT_IN_PORT, VRCHAT_OUT_PORT


def _out(args) -> OscOut:
    out = OscOut(args.host, args.port)
    out.install_safety()
    return out


def _in(args) -> OscIn:
    return OscIn(args.host, args.listen_port).start()


def cmd_walk(args):
    Body(_out(args)).walk(args.seconds, -args.speed if args.back else args.speed, run=args.run)


def cmd_strafe(args):
    Body(_out(args)).strafe(args.seconds, -args.speed if args.left else args.speed, run=args.run)


def cmd_turn(args):
    body = Body(_out(args))
    if not args.timed:
        osc_in = _in(args)
        try:
            print(json.dumps(body.turn_closed(args.degrees, osc_in, args.axis or 1.0)))
        finally:
            osc_in.stop()
        return
    speeds, calibrated = turn_speeds()
    if not calibrated:
        print("warning: turn speed not calibrated yet, guessing; run `vrchat-agent measure turn`",
              file=sys.stderr)
    seconds = body.turn(args.degrees, args.axis)
    print(f"held LookHorizontal for {seconds:.3f}s")


def cmd_look(args):
    Body(_out(args)).look(args.seconds, args.value)


def cmd_jump(args):
    Body(_out(args)).jump()


def cmd_go(args):
    osc_in = _in(args)
    try:
        metres = -args.metres if args.back else args.metres
        result = Body(_out(args), osc_in).walk_distance(metres, args.speed, run=args.run,
                                                        strafe=args.strafe)
        print(json.dumps(result))
    finally:
        osc_in.stop()


def cmd_say(args):
    from .chat import Chatter, pages

    text = " ".join(args.text)
    out = _out(args)
    if args.keyboard or args.sound or len(pages(text)) <= 1:
        out.chat(text, send_now=not args.keyboard, sound=args.sound)
        return
    chatter = Chatter(out)
    split = chatter.say(text)
    print(f"{len(split)} pages", file=sys.stderr)
    while chatter.busy():
        time.sleep(0.1)
    time.sleep(2.0)  # let the last page be read before exiting


def cmd_typing(args):
    _out(args).typing(args.state == "on")


def cmd_stop(args):
    OscOut(args.host, args.port).release_all()
    print("released all axes and buttons")


def cmd_panic(args):
    from .driver import Driver
    from .oscquery import OscQuery

    driver = Driver(OscOut(args.host, args.port), None, OscQuery(), mic_mode=args.mic)
    print(json.dumps(driver.panic()))
    driver.close()


def cmd_voice(args):
    from . import voiceloop

    {"echo": voiceloop.run_echo, "hear": voiceloop.run_hear,
     "speak": voiceloop.run_speak}[args.cmd](args)


def cmd_drive(args):
    from .drive import run_drive

    run_drive(args)


def cmd_listen(args):
    osc_in = _in(args)
    print(f"listening on {args.host}:{osc_in.port}  (Ctrl+C to stop)", flush=True)

    def show(t, address, values):
        if args.filter and args.filter.lower() not in address.lower():
            return
        print(f"{t:10.3f}  {address}  {' '.join(map(repr, values))}", flush=True)

    osc_in.on_message(show)
    end = time.monotonic() + args.seconds if args.seconds else None
    try:
        while end is None or time.monotonic() < end:
            time.sleep(0.1)
    except KeyboardInterrupt:
        pass
    finally:
        osc_in.stop()


def cmd_calibration(args):
    print(calibration_path())
    print(json.dumps(load_calibration(), indent=2))


def cmd_measure(args):
    from . import measure

    out = _out(args)
    if args.what == "chatbox":
        print("Watch the chatbox (a mirror or a second account) and answer after each phase.")
        rows = measure.measure_chatbox(out, per_phase=args.count, cooldown=args.cooldown)
        print(json.dumps(rows, indent=2))
        return
    osc_in = _in(args)
    try:
        if args.what == "spin":
            args.values = args.values or "1.0,0.7"
            values = tuple(float(v) for v in args.values.split(","))
            print(json.dumps(measure.measure_spin(out, osc_in, values=values,
                                                  passes=args.passes,
                                                  save=not args.no_save), indent=2))
        elif args.what == "probe":
            print(json.dumps(measure.probe(out, osc_in), indent=2))
        elif args.what == "turn":
            args.values = args.values or "0.6,0.8,1.0"
            values = tuple(float(v) for v in args.values.split(","))
            durations = tuple(float(v) for v in args.durations.split(","))
            report = measure.measure_turn(out, osc_in, values=values, durations=durations,
                                          reps=args.reps, save=not args.no_save)
            if not report["ok"]:
                print("no AngularY came back: is OSC enabled in VRChat?", file=sys.stderr)
            print(json.dumps({k: report[k] for k in ("foreground", "results", "rows")}, indent=2))
        elif args.what == "focus":
            print(f"{args.cycles} cycles, {args.gap}s apart. Switch focus between VRChat "
                  "and another window during the gaps.", flush=True)
            measure.measure_focus(out, osc_in, cycles=args.cycles, gap=args.gap,
                                  chat=not args.no_chat)
    finally:
        osc_in.stop()


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="vrchat-agent", description=__doc__)
    p.add_argument("--host", default=VRCHAT_HOST)
    p.add_argument("--port", type=int, default=VRCHAT_IN_PORT, help="VRChat's OSC input port")
    p.add_argument("--listen-port", type=int, default=VRCHAT_OUT_PORT,
                   help="port VRChat sends to")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("walk", help="walk forward (or --back) for N seconds")
    s.add_argument("seconds", type=float)
    s.add_argument("--speed", type=float, default=1.0)
    s.add_argument("--back", action="store_true")
    s.add_argument("--run", action="store_true")
    s.set_defaults(fn=cmd_walk)

    s = sub.add_parser("strafe", help="strafe right (or --left) for N seconds")
    s.add_argument("seconds", type=float)
    s.add_argument("--speed", type=float, default=1.0)
    s.add_argument("--left", action="store_true")
    s.add_argument("--run", action="store_true")
    s.set_defaults(fn=cmd_strafe)

    s = sub.add_parser("run", help="run forward for N seconds")
    s.add_argument("seconds", type=float)
    s.set_defaults(fn=lambda a: Body(_out(a)).walk(a.seconds, 1.0, run=True))

    s = sub.add_parser("turn", help="turn N degrees (+ right, - left), watching AngularY")
    s.add_argument("degrees", type=float)
    s.add_argument("--axis", type=float, default=None, help="axis value to turn at (0.55-1)")
    s.add_argument("--timed", action="store_true",
                   help="open loop: hold for degrees / calibrated speed instead")
    s.set_defaults(fn=cmd_turn)

    s = sub.add_parser("go", help="walk N metres, stopping on VRChat's own velocity")
    s.add_argument("metres", type=float)
    s.add_argument("--speed", type=float, default=1.0)
    s.add_argument("--back", action="store_true")
    s.add_argument("--run", action="store_true")
    s.add_argument("--strafe", action="store_true", help="sideways: + right, - left")
    s.set_defaults(fn=cmd_go)

    s = sub.add_parser("look", help="hold the turn axis at VALUE for N seconds")
    s.add_argument("seconds", type=float)
    s.add_argument("value", type=float)
    s.set_defaults(fn=cmd_look)

    s = sub.add_parser("jump", help="jump once")
    s.set_defaults(fn=cmd_jump)

    s = sub.add_parser("say", help="post to the chatbox; long text goes out in 144-char pages")
    s.add_argument("text", nargs="+")
    s.add_argument("--sound", action="store_true", help="play the notification sound")
    s.add_argument("--keyboard", action="store_true",
                   help="open the keyboard with the text instead of sending")
    s.set_defaults(fn=cmd_say)

    s = sub.add_parser("typing", help="chatbox typing indicator on/off")
    s.add_argument("state", choices=["on", "off"])
    s.set_defaults(fn=cmd_typing)

    s = sub.add_parser("stop", help="release every axis and button")
    s.set_defaults(fn=cmd_stop)

    s = sub.add_parser("panic", help="release every input and mute the mic (never unmutes)")
    s.add_argument("--mic", choices=["ptt", "toggle"], default="ptt",
                   help="VRChat's mic mode: push to talk (default) or Toggle Mic")
    s.set_defaults(fn=cmd_panic)

    s = sub.add_parser("drive", help="type moves into one queue; stop/panic clear it")
    s.add_argument("--script", default="",
                   help="run these commands (separated by ;) and exit when done")
    s.add_argument("--no-watchdog", action="store_true")
    s.add_argument("--mic", choices=["ptt", "toggle"], default="ptt",
                   help="VRChat's mic mode: push to talk (default) or Toggle Mic")
    s.add_argument("--no-panel", action="store_true", help="don't start the operator panel")
    s.add_argument("--panel-port", type=int, default=8770)
    s.add_argument("--hotkey", default="ctrl+alt+end",
                   help="global kill switch, e.g. ctrl+alt+end or ctrl+shift+f12; none to turn off")
    s.set_defaults(fn=cmd_drive)

    s = sub.add_parser("hear", help="transcribe VRChat's own audio (not YouTube, not your mic)")
    s.add_argument("--seconds", type=float, default=0, help="stop after N seconds")
    s.set_defaults(fn=cmd_voice)

    s = sub.add_parser("speak", help="say a line into VRChat's mic with push-to-talk")
    s.add_argument("text", nargs="+")
    s.add_argument("--voice", default=None, help="pocket[:name or wav] or kokoro:<voice>")
    s.add_argument("--no-ptt", action="store_true", help="play into the cable without pressing Voice")
    s.set_defaults(fn=cmd_voice)

    s = sub.add_parser("echo", help="voice loop test: answer every line with 'I heard you say ...'")
    s.add_argument("--voice", default=None, help="pocket[:name or wav] or kokoro:<voice>")
    s.add_argument("--chatbox", action="store_true", help="also post the reply to the chatbox")
    s.add_argument("--no-barge-in", action="store_true", help="don't stop when talked over")
    s.add_argument("--no-panel", action="store_true", help="don't start the operator panel")
    s.add_argument("--panel-port", type=int, default=8770)
    s.add_argument("--hotkey", default="ctrl+alt+end",
                   help="global kill switch, e.g. ctrl+alt+end or ctrl+shift+f12; none to turn off")
    s.set_defaults(fn=cmd_voice)

    s = sub.add_parser("listen", help="print what VRChat sends on 9001")
    s.add_argument("--filter", default="", help="only addresses containing this")
    s.add_argument("--seconds", type=float, default=0, help="stop after N seconds")
    s.set_defaults(fn=cmd_listen)

    s = sub.add_parser("calibration", help="show the saved calibration")
    s.set_defaults(fn=cmd_calibration)

    s = sub.add_parser("measure", help="M0 tests: probe, turn, focus, spin, chatbox")
    s.add_argument("what", choices=["probe", "turn", "focus", "spin", "chatbox"])
    s.add_argument("--reps", type=int, default=2, help="turn: repeats per setting")
    s.add_argument("--values", default=None,
                   help="turn/spin: axis values, comma separated (turn 0.6,0.8,1.0; spin 1.0,0.7)")
    s.add_argument("--passes", type=int, default=5, help="spin: Enter presses per value")
    s.add_argument("--durations", default="1,3", help="turn: hold times in seconds (two)")
    s.add_argument("--no-save", action="store_true", help="turn: don't save the calibration")
    s.add_argument("--cycles", type=int, default=6, help="focus: number of cycles")
    s.add_argument("--gap", type=float, default=4.0, help="focus: seconds between cycles")
    s.add_argument("--no-chat", action="store_true", help="focus: skip the chatbox line")
    s.add_argument("--count", type=int, default=5, help="chatbox: messages per phase")
    s.add_argument("--cooldown", type=float, default=10.0, help="chatbox: pause between phases")
    s.set_defaults(fn=cmd_measure)
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        args.fn(args)
    except KeyboardInterrupt:
        print("stopped", file=sys.stderr)
        return 130
    except OSError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
