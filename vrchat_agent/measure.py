"""M0 measurements: is VRChat listening, turn speed, chatbox rate, focus.

Ground truth comes from VRChat's own built-in avatar parameters echoed on
port 9001 (AngularY, VelocityX/Y/Z, VelocityMagnitude, Grounded), so no
screen capture is needed. The chatbox has no echo, so its test asks the
operator what they see.
"""

from __future__ import annotations

import json
import statistics
import time
from datetime import datetime

from .body import Body, data_dir, hold, load_calibration, save_calibration
from .osc import OscIn, OscOut
from .winfocus import foreground_process


def integrate(samples: list[tuple[float, float]], t0: float, t1: float,
              start_value: float = 0.0) -> float:
    """Integral of a sampled signal over [t0, t1], holding each value until
    the next sample (VRChat only sends a parameter when it changes)."""
    total = 0.0
    value, t = start_value, t0
    for ts, v in samples:
        if ts <= t0:
            value = float(v)
            continue
        if ts >= t1:
            break
        total += value * (ts - t)
        value, t = float(v), ts
    total += value * (t1 - t)
    return total


def peak(samples: list[tuple[float, float]]) -> float:
    return max((abs(float(v)) for _, v in samples), default=0.0)


def _settle(osc_in: OscIn, name: str, quiet: float = 0.3, timeout: float = 3.0) -> None:
    """Wait until `name` has been ~0 (or silent) for `quiet` seconds."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        recent = osc_in.samples(name, since=time.monotonic() - quiet)
        if all(abs(float(v)) < 1.0 for _, v in recent) and abs(float(osc_in.param(name, 0) or 0)) < 1.0:
            return
        time.sleep(0.05)


# ---------------------------------------------------------------- probe

def probe(out: OscOut, osc_in: OscIn, wait: float = 2.0) -> dict:
    """Tap Jump and walk a moment, then list what VRChat sent back."""
    osc_in.clear_history()
    t0 = time.monotonic()
    body = Body(out)
    body.jump()
    hold(0.6)
    body.walk(0.4, 1.0)
    body.walk(0.4, -1.0)
    hold(wait)
    seen = {addr: len(h) for addr, h in osc_in.history.items()}
    return {
        "foreground": foreground_process(),
        "messages": sum(seen.values()),
        "addresses": dict(sorted(seen.items(), key=lambda kv: -kv[1])),
        "grounded_changes": len(osc_in.samples("Grounded", t0)),
        "peak_velocity": round(peak(osc_in.samples("VelocityMagnitude", t0)), 3),
    }


# ---------------------------------------------------------------- turn

def measure_turn(out: OscOut, osc_in: OscIn, values=(0.6, 0.8, 1.0),
                 durations=(1.0, 3.0), reps: int = 2, save: bool = True) -> dict:
    """Hold LookHorizontal and integrate AngularY.

    For each axis value it fits degrees = slope * seconds + offset over two
    hold times, so a ramp-up or lag shows as an offset rather than skewing
    the speed. Turns alternate right/left so the avatar ends where it began.
    """
    body = Body(out)
    rows = []
    results = {}
    sign = 1
    scale = float(load_calibration().get("angulary_scale") or 1.0)
    for value in values:
        per_duration = {}
        for seconds in durations:
            angles = []
            for _ in range(reps):
                _settle(osc_in, "AngularY")
                fg = foreground_process()
                t0 = time.monotonic()
                body.look(seconds, sign * value)
                t1 = time.monotonic()
                hold(0.8)  # let any deceleration finish
                t2 = time.monotonic()
                samples = osc_in.samples("AngularY", since=t0 - 1.0)
                angle = integrate(samples, t0, t2) / scale
                angles.append(sign * angle)
                rows.append({"value": value, "seconds": seconds, "foreground": fg, "held": round(t1 - t0, 4),
                             "angle": round(sign * angle, 2), "samples": len(samples),
                             "peak": round(peak(samples), 2)})
                sign = -sign
            per_duration[seconds] = statistics.mean(angles)
        (d_a, a_a), (d_b, a_b) = list(per_duration.items())[0], list(per_duration.items())[-1]
        slope = (a_b - a_a) / (d_b - d_a) if d_b != d_a else a_b / d_b
        offset = a_a - slope * d_a
        results[value] = {"deg_per_s": round(slope, 2), "offset_deg": round(offset, 2)}

    report = {
        "when": datetime.now().isoformat(timespec="seconds"),
        "foreground": foreground_process(),
        "results": results,
        "rows": rows,
        "angulary_scale": scale,
        "note": "angle = integral of AngularY over the turn divided by angulary_scale "
                "(from `measure spin`; 1.0 means not yet known)",
    }
    got_samples = any(r["samples"] for r in rows)
    report["ok"] = got_samples
    if save and got_samples:
        save_calibration({
            "turn_deg_per_s": {str(v): r["deg_per_s"] for v, r in results.items()},
            "turn_offset_deg": {str(v): r["offset_deg"] for v, r in results.items()},
            "turn_measured": report["when"],
        })
    (data_dir() / "turn_measure.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


# ---------------------------------------------------------------- focus

def measure_focus(out: OscOut, osc_in: OscIn, cycles: int = 6, gap: float = 4.0,
                  chat: bool = True) -> list[dict]:
    """Each cycle: note who has focus, then walk, turn and jump and check
    VRChat's own parameters for a reaction. Switch focus between cycles."""
    body = Body(out)
    rows = []
    for i in range(1, cycles + 1):
        fg = foreground_process()
        row = {"cycle": i, "foreground": fg, "vrchat_focused": fg.lower() == "vrchat.exe"}

        t0 = time.monotonic()
        body.walk(0.8, 1.0)
        body.walk(0.8, -1.0)
        hold(0.4)
        row["walk_peak_velocity"] = round(peak(osc_in.samples("VelocityMagnitude", t0)), 3)

        t0 = time.monotonic()
        body.look(0.5, 1.0)
        body.look(0.5, -1.0)
        hold(0.4)
        row["turn_peak_angular"] = round(peak(osc_in.samples("AngularY", t0)), 2)

        t0 = time.monotonic()
        body.jump()
        hold(1.2)
        grounded = [v for _, v in osc_in.samples("Grounded", t0)]
        row["jumped"] = any(not bool(v) for v in grounded)

        if chat:
            out.chat(f"focus test {i}/{cycles}: {'focused' if row['vrchat_focused'] else 'background'}")

        row["fg_after"] = foreground_process()
        row["walked"] = row["walk_peak_velocity"] > 0.5
        row["turned"] = row["turn_peak_angular"] > 5
        rows.append(row)
        print(json.dumps(row), flush=True)
        if i < cycles:
            time.sleep(gap)
    (data_dir() / "focus_measure.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")
    return rows


# ---------------------------------------------------------------- chatbox

def measure_chatbox(out: OscOut, intervals=(3.0, 2.0, 1.5, 1.25, 1.0, 0.75, 0.5),
                    per_phase: int = 5, cooldown: float = 10.0, ask=input) -> list[dict]:
    """Send numbered messages at shrinking intervals; after each round the
    operator answers one question: does the chatbox show the last one?

    A rate limit drops messages, so the round's last message never shows
    (or shows late). Needs someone watching (a mirror or a second account),
    because VRChat sends nothing back about the chatbox and doesn't log it.
    Results are saved after every round, so stopping early keeps them.
    """
    results = []
    path = data_dir() / "chatbox_measure.json"
    last_end = 0.0
    for interval in intervals:
        print(f"\n--- round: one message every {interval}s ---", flush=True)
        ask("  Get the mirror in view, then press Enter to start this round... ")
        wait = cooldown - (time.monotonic() - last_end)
        if wait > 0:  # keep rounds apart so one round's limit can't spill into the next
            print(f"  starting in {wait:.0f}s", flush=True)
            time.sleep(wait)
        times = []
        for k in range(1, per_phase + 1):
            times.append(time.monotonic())
            out.chat(f"{interval}s test  {k}/{per_phase}")
            if k < per_phase:
                hold(interval)
        time.sleep(3.0)
        answer = ask(f"  Does the chatbox say '{interval}s test  {per_phase}/{per_phase}'? "
                     "(y / n / ? can't see): ").strip().lower()
        row = {"interval": interval, "sent": per_phase, "last_shown": answer,
               "actual_gaps": [round(b - a, 3) for a, b in zip(times, times[1:])]}
        results.append(row)
        print("  " + json.dumps(row), flush=True)
        path.write_text(json.dumps(results, indent=2), encoding="utf-8")
        last_end = time.monotonic()
    return results


# ---------------------------------------------------------------- spin check

def _key_presses(count: int, timeout: float) -> list[float]:
    """Monotonic times of `count` Enter presses; stops early on q or timeout."""
    times: list[float] = []
    end = time.monotonic() + timeout
    try:
        import msvcrt
    except ImportError:  # not Windows: plain blocking input
        for _ in range(count):
            input()
            times.append(time.monotonic())
        return times
    while msvcrt.kbhit():  # drop anything typed before we started
        msvcrt.getwch()
    while len(times) < count and time.monotonic() < end:
        if msvcrt.kbhit():
            ch = msvcrt.getwch()
            if ch in (chr(13), chr(10)):
                times.append(time.monotonic())
                print(f"  pass {len(times)}/{count}", flush=True)
            elif ch.lower() == "q":
                break
        time.sleep(0.002)
    return times


def measure_spin(out: OscOut, osc_in: OscIn, values=(1.0, 0.7), passes: int = 5,
                 timeout: float = 60.0, save: bool = True) -> dict:
    """Real turn speed by eye, no guessing how far off.

    The avatar turns nonstop; the operator presses Enter each time the
    screen's centre dot passes a landmark. The time between passes is one
    full turn, so reaction time cancels out. AngularY is integrated over
    the same span to find how its units relate to real degrees.
    """
    body = Body(out)
    rows = {}
    for value in values:
        input(f"\nAxis {value}: line the centre dot up with something (mirror edge, a door), "
              f"then press Enter to start turning. Press Enter each time the dot passes it "
              f"({passes} presses, q to stop)... ")
        osc_in.clear_history()
        t_start = time.monotonic()
        try:
            out.axis("LookHorizontal", value)
            presses = _key_presses(passes, timeout)
        finally:
            out.axis("LookHorizontal", 0.0)
        if len(presses) < 2:
            print("  need at least 2 presses; skipped", flush=True)
            continue
        revs = len(presses) - 1
        period = (presses[-1] - presses[0]) / revs
        laps = [round(b - a, 3) for a, b in zip(presses, presses[1:])]
        reported = integrate(osc_in.samples("AngularY", t_start - 1.0), presses[0], presses[-1]) / revs
        rows[value] = {
            "deg_per_s": round(360.0 / period, 2),
            "seconds_per_turn": round(period, 3),
            "laps": laps,
            "angulary_per_turn": round(reported, 1),
            "angulary_scale": round(reported / 360.0, 3) if reported else None,
        }
        print("  " + json.dumps(rows[value]), flush=True)
    report = {"when": datetime.now().isoformat(timespec="seconds"),
              "foreground": foreground_process(), "results": rows}
    if save and rows:
        scales = [r["angulary_scale"] for r in rows.values() if r["angulary_scale"]]
        update = {
            "turn_deg_per_s": {str(v): r["deg_per_s"] for v, r in rows.items()},
            "turn_offset_deg": {},
            "turn_measured": report["when"],
            "turn_source": "spin",
        }
        if scales:
            update["angulary_scale"] = round(statistics.mean(scales), 3)
        save_calibration(update)
    (data_dir() / "spin_check.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report
