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

from .body import Body, data_dir, hold, save_calibration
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
                angle = integrate(samples, t0, t2)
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
        "note": "angle = integral of AngularY over the turn; units assumed deg/s "
                "until a 360 check confirms",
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
    """Send numbered messages at shrinking intervals; the operator reports
    what the chatbox showed. Needs someone watching (a mirror or a second
    account), because VRChat sends nothing back about the chatbox."""
    results = []
    run = datetime.now().strftime("%H%M%S")
    for interval in intervals:
        print(f"\n--- every {interval}s: {per_phase} messages ---", flush=True)
        times = []
        for k in range(1, per_phase + 1):
            times.append(time.monotonic())
            out.chat(f"rate {interval}s  msg {k}/{per_phase}  [{run}]")
            print(f"  sent {k}/{per_phase}", flush=True)
            if k < per_phase:
                hold(interval)
        print("  phase done (nothing more is sent now)", flush=True)
        time.sleep(3.0)
        last = ask("  Which msg number is showing now? (1-5, 0 = none from this phase): ").strip()
        skipped = ask("  Did you see any number get skipped? (y/n/?): ").strip().lower()
        late = ask("  Did it keep changing after 'phase done'? (y/n/?): ").strip().lower()
        results.append({"interval": interval, "sent": per_phase, "last_shown": last,
                        "skipped": skipped, "kept_changing": late,
                        "actual_gaps": [round(b - a, 3) for a, b in zip(times, times[1:])]})
        print(f"  waiting {cooldown}s before the next phase", flush=True)
        time.sleep(cooldown)
    (data_dir() / "chatbox_measure.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    return results


# ---------------------------------------------------------------- spin check

def measure_spin(out: OscOut, ask=input) -> dict:
    """Check the turn calibration by eye: one 360 and four 90s should each
    end facing the way they started. Confirms AngularY is in degrees/s."""
    body = Body(out)
    result = {"when": datetime.now().isoformat(timespec="seconds")}
    ask("Note which way VRChat is facing, then press Enter to turn 360 right... ")
    result["seconds_360"] = round(body.turn(360), 3)
    time.sleep(1.0)
    result["after_360"] = ask("Facing the same way? (y / or say how far off, e.g. 'short 20'): ").strip()
    ask("Press Enter to turn 90 left four times... ")
    for _ in range(4):
        body.turn(-90)
        time.sleep(1.0)
    result["after_4x90"] = ask("Facing the same way? (y / or how far off): ").strip()
    (data_dir() / "spin_check.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    return result
