"""Inspect pitch-curve returns, harmonics, very short muted events and tuplet evidence."""

import time

import numpy as np
import scipy.ndimage as ndi
import scipy.signal as ss

from ..common import read_json, write_json
from . import melody
from .melody import curve, frames, pt, span


def inspect(seq):
    melody.initialize()
    meta, bars, ev, grid = melody.meta, melody.bars, melody.ev, melody.grid
    start = time.monotonic()
    pressure = read_json("bp_guitar/notes.json")
    from .expression_rules import ornaments, refine, resolve_releases, revise_attacks

    seq, edits = refine(seq, grid, ev)
    seq, releases = resolve_releases(seq, grid, ev)
    edits.extend(releases)
    seq, more = revise_attacks(seq, grid, ev)
    edits.extend(more)
    cues = list(ornaments(pressure, seq, grid, ev))
    contour = [z for z in pressure if z["pitch_bends"] and len(z["pitch_bends"]) >= 4]
    raw = np.load("features_guitar.npz")
    fund = raw["fund"]
    odd = raw["odd"]
    arcs = []
    art = []
    dead = []
    triplets = []
    for idx_note, n in enumerate(seq):
        a, b = n["a"], n["b"]
        connected = n.get("link") or (idx_note and seq[idx_note - 1].get("link"))
        free = not connected and not any(k in n for k in ("bend", "vib", "pm"))
        m = pt(n)
        sl = frames(a, b)
        idx = (m - 39) * 6
        direct = np.median(fund[sl, idx] / fund[sl].max(1).clip(1e-7))
        partial = np.median(odd[sl, idx] / (fund[sl, idx] ** 0.79 + 1.0e-6))
        conf = ev["conf"][sl].mean()
        if span(n) <= 1 and conf < 0.17 and direct < 0.22 and ev["att"][sl].max() > 0.38:
            dead.append(round(grid[a], 3))
            if free and ev["att"][sl].max() > 0.48 and ev["ga"][sl].max() < 0.24:
                n["dead"] = True
        if m >= 64 and direct > 0.86 and partial < 0.09 and conf > 0.83 and span(n) >= 3:
            art.append(round(grid[a], 3))
            if free and direct > 0.91 and partial < 0.045:
                n["thin_tone"] = True
        if free and grid[b] - grid[a] > 0.31 and conf > 0.62:
            # Require at least four periodic attacks on the same pitch.
            peaks = ss.find_peaks(ev["att"][sl], height=0.34, prominence=0.18, distance=4)[0]
            if (
                len(peaks) >= 4
                and np.std(np.diff(peaks)) / np.mean(np.diff(peaks)) < 0.17
                and np.mean(abs(ev["cre"][sl] - m) < 0.45) > 0.86
            ):
                n["tremolo"] = "1/8" if np.median(np.diff(peaks)) < 9 else "1/4"
            y = ndi.gaussian_filter1d(ev["cre"][sl], 1.0)
            if (
                not n.get("tremolo")
                and min(y) - m < -1.3
                and min(y) - m > -8.5
                and max(abs(np.diff(y))) < 0.49
                and max(y) - m < 0.52
                and abs(y[0] - m) < 0.35
                and abs(y[-1] - m) < 0.35
                and (ev["conf"][sl] > 0.52).mean() > 0.9
            ):
                at = int(np.clip(round(100 * np.argmin(y) / len(y)), 1, 99))
                n["whammy"] = [[0, 0], [at, round((min(y) - m) * 2) * 25], [100, 0]]
        if (
            any(k in n for k in ("bend", "whammy", "tremolo"))
            or span(n) < 3
            or n.get("vib")
            or n.get("link")
            or len(curve(n)) < 16
        ):
            continue
        x = ndi.gaussian_filter1d(curve(n), 1.4) - m
        if abs(np.median(x[1:5])) > 0.36 or abs(np.median(x[-9:-3])) > 0.24:
            continue
        j = int(np.argmax(x[4:-7])) + 4
        if x[j] < 0.48 or x[j] > 3.65 or conf < 0.60 or j < 6:
            continue
        if np.max(abs(np.diff(x[2:-4]))) > 0.42:
            continue
        left = j
        right = j
        while left > 0 and x[left - 1] > 0.70 * x[j]:
            left -= 1
        while right < len(x) - 1 and x[right + 1] > 0.70 * x[j]:
            right += 1
        if right - left < 4 or right >= len(x) - 5:
            continue
        if len(ss.find_peaks(x[3:-3], height=0.45, prominence=0.34, distance=7)[0]) != 1:
            continue
        # Require either corroboration in the neural curve or a high confidence CREPE arc.
        bend_bp = [
            z
            for z in contour
            if z["onset_sec"] < grid[a] + right / 100
            and z["offset_sec"] > grid[a] + left / 100
            and abs(z["sounding_pitch"] - m) <= 1
        ]
        basic = any(
            (max(z["pitch_bends"]) - min(z["pitch_bends"]) >= 1 or z["sounding_pitch"] == m + 1)
            for z in bend_bp
        )
        if not basic and conf < 0.86:
            continue
        amount = 25 * round(x[j] * 2)
        l, r = [round(k * 100 / len(x)) for k in [left, right]]
        n["bend"] = [
            [0, 0],
            [l, amount],
            [r, amount],
            [min(99, r + round(700 / len(x))), 0],
            [100, 0],
        ]
        arcs.append(dict(time=round(grid[a], 3), amount=amount, basic_pitch=basic))
    for a, b in zip(bars, bars[1:]):
        q = meta["cells_per_quarter"]
        edges = [e for e in meta.get("quarter_edges", range(a, b + 1, q)) if a <= e <= b]
        for j, k in zip(edges, edges[1:]):
            s = frames(j, k, 0.0, 0)
            flux = ev["att"][s]
            peaks = ss.find_peaks(flux, height=0.25, distance=7)[0] / len(flux)
            if (
                len(peaks) > 1
                and min(abs(peaks - 1 / 3)) < 0.051
                and min(abs(peaks - 2 / 3)) < 0.051
            ):
                pitches = [round(np.median(chunk)) for chunk in np.array_split(ev["f0"][s], 3)]
                if len(set(pitches)) == 3 and ev["conf"][s].mean() > 0.58:
                    triplets.append(round(grid[j], 3))
    results = dict(
        ornament_cues=cues,
        refinements=edits,
        seconds=round(time.monotonic() - start, 3),
        bend_release=arcs,
        thin_tone_candidates=art,
        unpitched_candidates=dead,
        triplet_candidates=triplets,
    )
    print(results)
    write_json("expression.json", results)
    write_json("lead.events.json", seq)


if __name__ == "__main__":
    inspect(read_json("lead.events.json"))
