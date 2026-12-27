"""Unsupervised self-check. Scores indicate agreement, never ground-truth accuracy."""

import time

import numpy as np

from ..common import read_json, write_json


def initialize():
    global meta, grid, bars, e, t
    meta = read_json("grid.json")
    grid = np.array(meta["grid"])
    bars = meta["bar"]
    e = dict(np.load("evidence.npz"))
    t = e["time"]


def load(name):
    return read_json(name + ".events.json")


def mask(seq):
    pitch = np.zeros(len(t))
    vel = np.zeros(len(t))
    for n in seq:
        a, b = grid[n["a"]], grid[n["b"]]
        idx = slice(round(a * 100), round(b * 100))
        bend = n.get("whammy", n.get("bend", [[0, 0], [100, 0]]))
        pitch[idx] = n["p"][0] + np.interp((t[idx] - a) / (b - a) * 100, *zip(*bend)) / 50
        vel[idx] = n["vel"]
    return pitch


def metrics(seq):
    p = mask(seq)
    delta = abs(p - e["cre"])
    solid = (e["conf"] > 0.72) & (e["rms"] > 0.003)
    live = (p > 0) & (e["rms"] > 0.003)
    raw = np.rint(p).astype(int).clip(40, 88) - 40
    ix = np.arange(len(t))
    strength = e["gs"][ix, raw]
    mix = e["ms"][ix, raw]
    bp = e["ga"][ix, raw]
    score = (
        0.23 * strength
        + 0.16 * mix
        + 0.17 * bp
        + 0.12 * e["fund"][ix, raw]
        + 0.32 * e["conf"] * np.exp(-(((p - e["cre"]) / 0.72) ** 2))
    )
    attacks = np.array([round(grid[n["a"]] * 100) for n in seq])
    flux = np.array([np.max(e["att"][max(0, i - 5) : i + 6]) for i in attacks])
    on = np.array(
        [
            np.max(e["go"][max(0, i - 6) : i + 7, max(0, n["p"][0] - 41) : n["p"][0] - 38])
            for n, i in zip(seq, attacks)
        ]
    )

    def mean(values):
        return float(np.mean(values)) if values.size else float("nan")

    ans = dict(
        events=len(seq),
        confident_frames=int(solid.sum()),
        voiced_coverage=mean(p[solid] > 0),
        within_75_cents=mean(delta[solid] < 0.75),
        octave_disagreement=mean(abs(delta[solid] - 12) < 0.75),
        harmonic_guitar=mean(strength[live]),
        harmonic_mix=mean(mix[live]),
        onset_support=mean((flux > 0.255) | (on > 0.48)),
        fusion_support=mean(score[live]),
    )
    return (
        {k: round(v, 5) if np.isfinite(v) else None for k, v in ans.items()},
        score,
        p,
    )


if __name__ == "__main__":
    initialize()
    st = time.monotonic()
    bef, old, p0 = metrics(load("initial"))
    aft, cur, p1 = metrics(load("lead"))
    print(bef, aft)
    k = []
    changed = []
    for i, (a, b) in enumerate(zip(bars, bars[1:])):
        ix = slice(round(grid[a] * 100), round(grid[b] * 100))
        d = cur[ix] - old[ix]
        ac = p1[ix] > 0
        changed.append(
            (
                i,
                round(grid[a], 2),
                round(np.mean(d), 3),
                int((abs(p0[ix] - p1[ix]) > 10).sum()),
            )
        )
        if ac.any():
            k.append(
                (
                    i,
                    round(grid[a], 2),
                    round(cur[ix][ac].mean(), 3),
                    float(round(e["conf"][ix].mean(), 3)),
                )
            )
    print("worst", sorted(k, key=lambda x: x[2])[:20])
    print("changed", [(i, t, d, q) for i, t, d, q in changed if q > 8 or abs(d) > 0.025])
    print("large leaps")
    seq = load("lead")
    print(
        [
            (round(grid[m["a"]], 2), n["p"][0], m["p"][0])
            for n, m in zip(seq, seq[1:])
            if m["a"] - n["b"] < 2 and abs(n["p"][0] - m["p"][0]) >= 12
        ]
    )
    write_json(
        "diagnostics.json",
        dict(
            seconds=time.monotonic() - st,
            initial=bef,
            final=aft,
            lowest=sorted(k, key=lambda x: x[2])[:22],
            changes=changed,
        ),
    )
