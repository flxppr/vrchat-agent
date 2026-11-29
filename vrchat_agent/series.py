"""Math on parameter samples. VRChat only sends a parameter when it changes,
so each value holds until the next sample (zero-order hold)."""

from __future__ import annotations

import math


def integrate(samples: list[tuple[float, float]], t0: float, t1: float,
              start_value: float = 0.0) -> float:
    """Integral of a sampled signal over [t0, t1]."""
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


def value_at(samples: list[tuple[float, float]], t: float, default: float = 0.0) -> float:
    """The held value at time t."""
    value = default
    for ts, v in samples:
        if ts > t:
            break
        value = float(v)
    return value


def integrate_hypot(xs: list[tuple[float, float]], zs: list[tuple[float, float]],
                    t0: float, t1: float) -> float:
    """Integral of sqrt(x^2 + z^2) over [t0, t1], two signals sampled apart:
    horizontal distance from VelocityX and VelocityZ."""
    times = sorted({t for t, _ in xs + zs if t0 < t < t1})
    x, z = value_at(xs, t0), value_at(zs, t0)
    ix = iz = 0
    xs_sorted, zs_sorted = sorted(xs), sorted(zs)
    total, t = 0.0, t0
    # advance indices past t0
    while ix < len(xs_sorted) and xs_sorted[ix][0] <= t0:
        ix += 1
    while iz < len(zs_sorted) and zs_sorted[iz][0] <= t0:
        iz += 1
    for ts in times:
        total += math.hypot(x, z) * (ts - t)
        while ix < len(xs_sorted) and xs_sorted[ix][0] <= ts:
            x = float(xs_sorted[ix][1])
            ix += 1
        while iz < len(zs_sorted) and zs_sorted[iz][0] <= ts:
            z = float(zs_sorted[iz][1])
            iz += 1
        t = ts
    total += math.hypot(x, z) * (t1 - t)
    return total


def peak(samples: list[tuple[float, float]]) -> float:
    return max((abs(float(v)) for _, v in samples), default=0.0)
