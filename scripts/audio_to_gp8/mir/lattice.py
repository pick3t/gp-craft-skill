"""Determine the guitar lattice directly from acoustic frames, before decoding any lead notes."""

from pathlib import Path
from ..common import read_json, write_json
from collections import Counter
import numpy as np
from .recovery_gate import proposals, phrase_mask, divisions


def read(k):
    return read_json(k + ".json")


def put(k, v):
    write_json(k + ".json", v)


def nearest(grid, t):
    i = int(np.searchsorted(grid, t))
    if i == len(grid):
        return i - 1
    return i - 1 if i and t - grid[i - 1] < grid[i] - t else i


def sustained(track, lo, hi):
    """A smooth confident pitch excursion, without an independent second attack."""
    p, c = track["pitch"][lo:hi], track["prob"][lo:hi]
    if len(p) < 22 or np.mean(c > 0.53) < 0.78:
        return False
    from scipy.ndimage import median_filter

    p = median_filter(p, 3)
    return bool(np.max(abs(np.diff(p))) < 0.57 and np.ptp(p) > 0.52)


def choose(rows, track, beats, bars, q):
    mask, phase, stats = phrase_mask(rows, beats, bars)
    # A lone short burst plus its dilation is poor evidence for a sustained
    # subdivision change. Require two independently supported nearby windows.
    triggers = np.asarray([w["trigger"] for w in stats["windows"]], bool)
    for i, w in enumerate(stats["windows"]):
        if triggers[max(0, i - 2) : i + 3].sum() < 2 and not stats["sustained"]:
            mask[w["a"] : w["b"]] = False
    veto = []
    for k in np.flatnonzero(mask):
        lo, hi = np.searchsorted(phase, [k, k + 1])
        notes = rows[lo:hi]
        fresh = [n for n in notes if n["attack"] >= 0.205 or n["bp"] >= 0.28]
        a, b = np.rint(beats[k : k + 2] * 200).astype(int)
        curved = sustained(track, max(0, a), b)
        held = any(n["end"] - n["t"] >= 0.68 * (beats[k + 1] - beats[k]) for n in notes)
        if (curved and sum(n["attack"] >= 0.23 for n in notes) < 2) or (
            not stats["sustained"] and (len(notes) < 2 or not fresh or held)
        ):
            mask[k] = False
            veto.append(int(k))
    div = divisions(phase, mask, q, stats["prefer_swing"], ())
    stats.update(active_quarters=int(mask.sum()), gesture_veto=veto)
    return mask, div, stats


def quantize(rows, track, grid, beat_id, mask):
    """Sparse attack and occupancy observations used by the single Viterbi pass."""
    selected = {}
    for n in rows:
        if not grid[0] - 0.065 <= n["t"] <= grid[-1]:
            continue
        i = nearest(grid, n["t"])
        if i >= len(beat_id) or not mask[beat_id[i]]:
            continue
        quality = n["quality"] - 0.95 * abs(grid[i] - n["t"])
        if i in selected and quality <= selected[i]["quality"]:
            continue
        j = max(i + 1, nearest(grid, n["end"]))
        selected[i] = dict(a=i, b=j, p=n["p"], quality=quality, att=n["attack"])
    found = list(selected.values())
    for a, b in zip(found, found[1:]):
        a["b"] = min(a["b"], b["a"])
    return found


def plan():
    clock = read("grid")
    grid = np.array(clock["grid"])
    q = clock["cells_per_quarter"]
    bars = np.array(clock["bar"])
    # Persist the independently decoded rhythm section before any change of coordinates.
    kit = {k: read(k + ".events") for k in ("drums", "bass")}
    put("ensemble_plan", dict(clock=clock, **kit))
    stats = dict(active_quarters=0, total_quarters=(len(grid) - 1) / q)
    idx = np.arange(len(grid))
    lead_grid = grid
    anchors = []
    dense = np.zeros(len(grid) - 1, bool)
    div = []
    if q in (4, 8) and not np.any(bars % q):
        rows, track, _ = proposals(Path.cwd())
        beats = grid[::q]
        mask, div, stats = choose(rows, track, beats, bars // q, q)
        from .compound import compound_plan

        phase = np.interp([n["t"] for n in rows], beats, np.arange(len(beats)))
        mask, div, forced = compound_plan(beats, track, phase, mask, div, stats)
        changed = mask | (np.asarray(div) != q)
        stats.update(
            active_quarters=int(changed.sum()),
            ternary_beats=sum(d % 3 == 0 for d in div),
        )
        beat_id = np.repeat(np.arange(len(mask)), div)
        dense = mask[beat_id]
        if changed.any():
            idx = np.array(
                [k * 24 + j * 24 // v for k, v in enumerate(div) for j in range(v)]
                + [len(div) * 24]
            )
            lead_grid = np.interp(idx * q / 24, np.arange(len(grid)), grid)
            anchors = quantize(rows, track, lead_grid, beat_id, mask) if forced is None else forced
            edges = np.r_[0, np.cumsum(div)]
            new = dict(
                clock,
                grid=lead_grid.tolist(),
                bar=edges[bars // q].tolist(),
                quarter_edges=edges.tolist(),
            )
            put("grid", new)
    else:
        stats["fixed_clock"] = "explicit ternary meter or fractional pickup"
        stats["ternary_beats"] = (len(grid) - 1) // q if q == 3 else 0
    # Only conditioning observations of bass and kit use the lead coordinates.
    for key, seq in kit.items():
        put(
            key + ".context",
            [
                dict(
                    n,
                    a=nearest(lead_grid, grid[n["a"]]),
                    b=nearest(lead_grid, grid[n["b"]]),
                )
                for n in seq
            ],
        )
    stats.update(
        base_resolution=q,
        divisions=div,
        division_counts=dict(Counter(div)),
        acoustic_anchors=len(anchors),
        mixed=bool(dense.any() or any(d != q for d in div)),
    )
    put("decision", stats)
    put("lattice", dict(dense=dense.tolist(), anchors=anchors, ticks=idx.tolist()))


def emissions(p, rest, obs, conf):
    dense = np.asarray(obs["dense"], bool)
    attack = np.zeros(len(p), bool)
    occupied = np.zeros(len(p), bool)
    for n in obs["anchors"]:
        a, b = n["a"], n["b"]
        attack[a] = True
        occupied[a:b] = True
        p[a:b, n["p"] - 40] += 1.25 + n["quality"]
        rest[a:b] = False
    # Avoid inventing notes on empty subcells of rapid passages. Keep
    # a strongly periodic sustain that extends past an observed attack.
    rest[dense & ~occupied & (conf < 0.72)] = True
    return attack, occupied


if __name__ == "__main__":
    plan()
