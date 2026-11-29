"""Timed movement steps built on OscOut: walk, strafe, turn, run, jump.

Turning is open loop: OSC gives no heading, so `turn(degrees)` holds
/input/LookHorizontal for degrees / speed seconds, with the speed taken from
the calibration file that `vrchat-agent measure turn` writes.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

from .osc import OscOut

# Used only until `measure turn` has written a calibration file.
DEFAULT_TURN_DEG_PER_S = {1.0: 180.0}


def data_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".local" / "share")
    path = Path(base) / "vrchat-agent"
    path.mkdir(parents=True, exist_ok=True)
    return path


def calibration_path() -> Path:
    return data_dir() / "calibration.json"


def load_calibration() -> dict:
    try:
        return json.loads(calibration_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_calibration(update: dict) -> dict:
    cal = load_calibration()
    cal.update(update)
    calibration_path().write_text(json.dumps(cal, indent=2), encoding="utf-8")
    return cal


def turn_speeds() -> tuple[dict[float, float], bool]:
    """Degrees per second for each calibrated axis value that turns at all
    (VRChat ignores LookHorizontal below about 0.5), and whether calibrated."""
    raw = load_calibration().get("turn_deg_per_s")
    speeds = {float(k): float(v) for k, v in (raw or {}).items() if float(v) > 1.0}
    if not speeds:
        return dict(DEFAULT_TURN_DEG_PER_S), False
    return speeds, True


def speed_at(speeds: dict[float, float], value: float) -> float:
    """Piecewise-linear degrees/s between calibrated points; no extrapolation
    below the lowest point, since the deadzone sits there."""
    points = sorted(speeds.items())
    if value < points[0][0]:
        raise ValueError(f"axis {value} is below the lowest calibrated value "
                         f"{points[0][0]} (VRChat's turn deadzone is about 0.5)")
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        if x0 <= value <= x1:
            return y0 + (y1 - y0) * (value - x0) / (x1 - x0)
    return points[-1][1] * value / points[-1][0]


def hold(seconds: float) -> None:
    """Sleep precisely enough for movement timing (ms-level on Windows)."""
    end = time.perf_counter() + seconds
    while True:
        left = end - time.perf_counter()
        if left <= 0:
            return
        time.sleep(min(left, 0.01) if left > 0.002 else 0)


class Body:
    def __init__(self, out: OscOut):
        self.out = out

    def walk(self, seconds: float, speed: float = 1.0, run: bool = False) -> None:
        """Walk forward (speed > 0) or back (speed < 0) for `seconds`."""
        self._move("Vertical", seconds, speed, run)

    def strafe(self, seconds: float, speed: float = 1.0, run: bool = False) -> None:
        """Strafe right (speed > 0) or left (speed < 0) for `seconds`."""
        self._move("Horizontal", seconds, speed, run)

    def _move(self, axis: str, seconds: float, speed: float, run: bool) -> None:
        try:
            if run:
                self.out.button("Run", True)
            self.out.axis(axis, speed)
            hold(seconds)
        finally:
            self.out.axis(axis, 0.0)
            if run:
                self.out.button("Run", False)

    def look(self, seconds: float, value: float) -> None:
        """Hold the turn axis at `value` (-1 left .. 1 right) for `seconds`."""
        try:
            self.out.axis("LookHorizontal", value)
            hold(seconds)
        finally:
            self.out.axis("LookHorizontal", 0.0)

    def turn(self, degrees: float, value: float | None = None) -> float:
        """Turn right (+) or left (-) by roughly `degrees`. Returns seconds held."""
        speeds, _ = turn_speeds()
        if value is None:
            value = max(speeds)  # the fastest calibrated value
        value = abs(value)
        deg_per_s = speed_at(speeds, value)
        offset = float(load_calibration().get("turn_offset_deg", {}).get(str(value), 0.0))
        seconds = max(0.02, (abs(degrees) - offset) / deg_per_s)
        self.look(seconds, value if degrees >= 0 else -value)
        return seconds

    def turn_closed(self, degrees: float, osc_in, value: float = 1.0, lead: float = 0.012,
                    timeout: float | None = None, settle: float = 0.5) -> dict:
        """Turn by `degrees` (+ right) watching VRChat's AngularY (deg/s,
        same sign as the axis) and release when the running total, plus
        `lead` seconds at the current rate, reaches the target.

        Turn speed changes between sessions (202 to 286 deg/s at full axis
        were both measured), so this beats a timed turn. Falls back to the
        timed `turn` when no AngularY arrives in the first 0.3 s.
        """
        from .measure import integrate  # measure imports body; import late

        target = abs(degrees)
        sign = 1.0 if degrees >= 0 else -1.0
        value = abs(value)
        if timeout is None:
            timeout = 1.0 + target / 40.0  # generous: ~40 deg/s worst case
        t0 = time.monotonic()
        angle = rate = 0.0
        fell_back = False
        try:
            self.out.axis("LookHorizontal", sign * value)
            while True:
                now = time.monotonic()
                samples = osc_in.samples("AngularY", since=t0 - 1.0)
                if not samples and now - t0 > 0.3:
                    fell_back = True
                    break
                angle = sign * integrate(samples, t0, now)
                rate = abs(float(samples[-1][1])) if samples else 0.0
                if angle + rate * lead >= target or now - t0 > timeout:
                    break
                time.sleep(0.003)
        finally:
            self.out.axis("LookHorizontal", 0.0)
        released = time.monotonic()
        if fell_back:
            held = self.turn(degrees, value)
            return {"target": target, "closed_loop": False, "seconds": round(held, 3)}
        hold(settle)
        progress = sign * integrate(osc_in.samples("AngularY", since=t0 - 1.0), t0, time.monotonic())
        return {"target": target, "closed_loop": True, "seconds": round(released - t0, 3),
                "at_release": round(angle, 1), "final": round(progress, 1),
                "error": round(progress - target, 1)}

    def jump(self) -> None:
        self.out.tap("Jump", 0.1)
