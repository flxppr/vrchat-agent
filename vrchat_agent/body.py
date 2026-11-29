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
    """Degrees per second for each calibrated axis value, and whether calibrated."""
    raw = load_calibration().get("turn_deg_per_s")
    if not raw:
        return dict(DEFAULT_TURN_DEG_PER_S), False
    return {float(k): float(v) for k, v in raw.items()}, True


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
        deg_per_s = speeds.get(value)
        if deg_per_s is None:  # interpolate linearly through 0
            nearest = min(speeds, key=lambda k: abs(k - value))
            deg_per_s = speeds[nearest] * value / nearest
        offset = float(load_calibration().get("turn_offset_deg", {}).get(str(value), 0.0))
        seconds = max(0.02, (abs(degrees) - offset) / deg_per_s)
        self.look(seconds, value if degrees >= 0 else -value)
        return seconds

    def jump(self) -> None:
        self.out.tap("Jump", 0.1)
