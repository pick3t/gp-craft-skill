"""Validate a sparse keyboard opening with direct evidence."""

import numpy as np


def residual_opening(grid, e, first_kit, first_bass):
    """Abstain unless the rhythm section enters after sustained residual-only notes."""
    stop = min(first_kit, first_bass)
    if not 0 < stop < len(grid) - 1 or grid[stop] - grid[0] < 1.0:
        return []
    ticks = np.rint(grid[: stop + 1] * 100).astype(int)
    lo, hi = ticks[0], ticks[-1]
    guitar, other = e["rms"][lo:hi], e["hvol"][lo:hi]
    if len(guitar) < 100 or np.mean((other > 0.003) & (other > 8 * guitar)) < 0.85:
        return []
    if np.percentile(guitar, 95) > 0.0015:
        return []
    rows = []
    sounding = set()
    for j, (a, b) in enumerate(zip(ticks, ticks[1:])):
        if b <= a:
            return []
        sl = slice(a, b)
        act, mix, fund = (e[k][sl].mean(0) for k in ("ha", "ma", "otherfund"))
        attack = e["ho"][max(0, a - 3) : a + 6].max(0)
        pitches = []
        for k in np.argsort(-(act + fund + mix)):
            p = int(k + 40)
            sustain = p in sounding and act[k] > 0.24 and fund[k] > 0.32
            onset = act[k] > 0.36 and mix[k] > 0.30 and fund[k] > 0.50 and attack[k] > 0.34
            if not (sustain or onset) or any(abs(p - v) <= 1 for v in pitches):
                continue
            if any(abs(p - v) in (12, 19, 24) for v in pitches) and act[k] < 0.62:
                continue
            pitches.append(p)
            if len(pitches) == 5:
                break
        sounding = set(pitches)
        if not pitches:
            continue
        pitches.sort()
        if rows and rows[-1]["p"] == pitches and rows[-1]["b"] == j:
            rows[-1]["b"] += 1
        else:
            rows.append(dict(a=j, b=j + 1, p=pitches, vel=71, restrike=[]))
    if (
        not rows
        or not any(len(n["p"]) >= 2 for n in rows)
        or sum(n["b"] - n["a"] for n in rows) < 0.75 * stop
    ):
        return []
    return rows


def opening_parts(lead, rhythm, keys, grid, e, kit, bass):
    if not kit or not bass or not lead:
        return lead, keys, None
    stop = min(kit[0]["a"], bass[0]["a"])
    intro = residual_opening(grid, e, kit[0]["a"], bass[0]["a"])
    if not intro or any(n["a"] < stop for n in rhythm):
        return lead, keys, None
    pre = [n for n in lead if n["a"] < stop]
    if len(pre) == len(lead):
        return lead, keys, None
    # Do not cut across a new attack, a gesture or a genuine separate melody.
    for n in pre:
        if n["b"] > stop or any(t in n for t in ("link", "bend", "vib", "whammy")):
            return lead, keys, None
        covered = sum(
            max(0, min(n["b"], k["b"]) - max(n["a"], k["a"]))
            for k in intro
            if set(n["p"]) <= set(k["p"])
        )
        if covered < 0.85 * (n["b"] - n["a"]):
            return lead, keys, None
    if any(n["a"] < stop < n["b"] and not set(n["p"]) <= set(intro[-1]["p"]) for n in keys):
        return lead, keys, None
    # A chord may ring through the first drum hit. Carry its measured continuation.
    later = [dict(n, a=max(n["a"], stop)) for n in keys if n["b"] > stop]
    return (
        lead[len(pre) :],
        intro + later,
        dict(stop=stop, removed_leaks=len(pre), states=len(intro)),
    )
