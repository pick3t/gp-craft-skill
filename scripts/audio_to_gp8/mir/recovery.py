"""Recover a stationary clock when joint integration accumulates detector slips."""

import numpy as np


def stationary_clock(mix, kit):
    """Use absolute phase residuals and coverage, not cumulative rounded intervals."""
    x, y = (np.asarray(z, float) for z in (mix, kit))
    if any(len(z) < 49 or not np.isfinite(z).all() or np.any(np.diff(z) <= 0) for z in (x, y)):
        return None
    # Long windows average detector quantisation noise. Absolute tick assignments
    # allow both missed beats and extra half pulses without shifting later bars.
    d = np.median((x[24:] - x[:-24]) / 24)
    origin = x[0]
    points = np.concatenate([x, y])
    for radius in (0.45, 0.45, 0.18, 0.18, 0.18, 0.18):
        tick = np.rint((points - origin) / d)
        ok = abs(points - origin - tick * d) < radius * d
        if ok.sum() < 32 or np.ptp(tick[ok]) < 24:
            return None
        d, origin = np.polyfit(tick[ok], points[ok], 1)
        if d <= 0:
            return None

    support = {}
    for name, seq in (("mix", x), ("kit", y)):
        f = (seq - origin) / d
        error = abs(f - np.rint(f))
        on = error < 0.095
        half = error > 0.405
        coverage = len(np.unique(np.rint(f[on]))) / (1 + round(f[-1]) - round(f[0]))
        # Independent witnesses on whole beats are mandatory, even when a
        # detector also reports a second, faster clock.
        if coverage < 0.88 or (on | half).mean() < 0.93 or (name == "mix" and on.mean() < 0.9):
            return None
        for block in np.array_split(f, 4):
            distance = abs(block - np.rint(block))
            if np.mean((distance < 0.095) | (distance > 0.405)) < 0.86:
                return None
        support[name] = dict(
            whole=float(on.mean()), half=float(half.mean()), coverage=float(coverage)
        )
    overlap = min(x[-1], y[-1]) - max(x[0], y[0])
    if overlap < 0.75 * max(np.ptp(x), np.ptp(y)):
        return None
    return float(d), float(origin), support


def swing_profile(times, origin, period):
    """Measure late offbeats on *both* halves of the candidate slow quarter."""
    phases = (np.asarray(times, float) - origin) / period % 1
    support = []
    for parity in (0, 1):
        phi = phases[(phases * 2).astype(int) == parity] * 2 - parity
        late = int(np.sum(abs(phi - 2 / 3) < 0.08))
        middle = int(np.sum(abs(phi - 0.5) < 0.08))
        early = int(np.sum(abs(phi - 1 / 3) < 0.08))
        support.append(dict(late=late, straight=middle, early=early))
    return support


def subdivision_choice(drum_hits, guitar_hits, origin, period):
    data = {
        name: swing_profile(hits, origin, period)
        for name, hits in (("kit", drum_hits), ("guitar", guitar_hits))
    }

    def strong(rows, margin):
        return (
            min(z["late"] for z in rows) >= 8
            and sum(z["late"] for z in rows) > margin * sum(z["straight"] for z in rows)
            and sum(z["late"] for z in rows) > 1.2 * sum(z["early"] for z in rows)
        )

    # A full triplet with equal early/late activity, a binary subdivision or a
    # single instrument alone cannot force the faster swing notation.
    data["promote"] = strong(data["kit"], 2) and strong(data["guitar"], 1.2)
    return data
