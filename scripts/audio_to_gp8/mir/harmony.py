"""Independent treble accompaniment from residual separation, bass-aware labels."""

import time
from collections import Counter

import numpy as np
import scipy.ndimage as ndi

from ..common import read_json, write_json


def initialize():
    global meta, grid, bars
    meta = read_json("grid.json")
    grid = np.array(meta["grid"])
    bars = meta["bar"]


def events(src):
    return read_json(src + (".context.json" if src in ("drums", "bass") else ".events.json"))


def active(src):
    p = np.zeros(len(grid) - 1, int)
    for n in events(src):
        p[n["a"] : n["b"]] = n["p"][0] + int(
            round(max((v for _, v in n.get("bend", [])), default=0) / 50)
        )
    return p


def comping():
    roles = read_json("inventory.json")["roles"]
    if not (roles["other"]["use"] or roles["piano"]["use"]):
        return []
    e = dict(np.load("evidence.npz"))
    lead = active("lead")
    low = active("bass")
    occupied = np.zeros((len(lead), 49), bool)
    for n in events("rhythm"):
        occupied[n["a"] : n["b"], np.array(n["p"]) - 40] = True
    pitches = np.arange(40, 89)
    idx = (
        np.rint(grid[:-1:2, None] * 100 + np.arange(3, 20)).astype(int).clip(0, len(e["time"]) - 1)
    )
    a, b, c, d, m = [e[k][idx].mean(1) for k in ["ha", "otherfund", "hs", "ga", "ma"]]
    h = e["hvol"][idx].mean(1)
    g = e["rms"][idx].mean(1)
    # remove energy explainable by the guitar or its upper partials
    direct = abs(lead[::2, None] - pitches[None]) <= 1
    partial = np.isin(pitches[None] - lead[::2, None], [12, 19, 24])
    score = 0.70 * a + 0.27 * b + 0.22 * c + 0.17 * m - 0.12 * d - 0.42 * direct - 0.26 * partial
    score -= np.where(pitches[None] > 75, 0.09, 0)
    score -= np.where((lead[::2, None] - pitches[None] == 12) & (a < 0.48), 0.15, 0)
    score = ndi.gaussian_filter1d(score, 0.52, axis=0)
    # Hysteresis for note sustains. Reject unsupported short transients and adjacent bins.
    frames = []
    for i, row in enumerate(score):
        same = frames[-1] if i else []
        chosen = []
        if h[i] > 0.00045 and (h[i] > 0.12 * g[i] or a[i].max() > 0.47):
            for u in np.argsort(-row):
                pitch = int(pitches[u])
                if row[u] < (0.48 if pitch in same else 0.565):
                    continue
                if (a[i, u] < 0.285 and (m[i, u] < 0.27 or b[i, u] < 0.55)) or pitch < 46:
                    continue
                if any(
                    abs(pitch - q) <= 1 or (abs(pitch - q) in (12, 19) and a[i, u] < 0.61)
                    for q in chosen
                ):
                    continue
                if occupied[2 * i, u]:
                    continue
                if pitch == lead[2 * i] and d[i, u] > 0.32:
                    continue
                if low[2 * i] == 0 and direct[i, u]:
                    continue
                chosen.append(pitch)
                if len(chosen) >= 4:
                    break
        frames.append(sorted(chosen))
    from .separation import keyboard_mask

    blocked = keyboard_mask(lead[::2], occupied[::2], d, a, b)
    final = []
    for j, ch in enumerate(frames):
        pr = set(frames[j - 1]) if j else set()
        ne = set(frames[j + 1]) if j + 1 < len(frames) else set()
        selected = {
            q for q in ch if q in pr or q in ne or (score[j, q - 40] > 0.735 and h[j] > 0.002)
        }
        selected.update(q for q in pr & ne if score[j, q - 40] > 0.40 and q != lead[2 * j])
        final.append(sorted(q for q in selected if not blocked[j, q - 40]))
    out = []
    for i, ch in enumerate(final):
        if not ch:
            continue
        if out and out[-1]["b"] == 2 * i and ch == out[-1]["p"]:
            out[-1]["b"] = min(len(grid) - 1, 2 * i + 2)
            continue
        out.append(
            dict(
                a=2 * i,
                b=min(len(grid) - 1, 2 * i + 2),
                p=ch,
                vel=int(np.clip(73 + 16 * np.log10(max(h[i], 0.00001) / 0.02), 42, 90)),
            )
        )
    return out


def labels(comp):
    # Fundamental support in separated upper voices, not the bass's own partials
    b = active("bass")
    l = active("lead")
    f = np.zeros((len(b), 12))
    for n in comp + events("rhythm"):
        for q in n["p"]:
            f[n["a"] : n["b"], q % 12] += 1
    for i, q in enumerate(l):
        if q:
            f[i, q % 12] += 0.68
    for i in range(1, len(b) - 1):
        if not b[i] and b[i - 1]:
            b[i] = b[i - 1]
    runs = []
    start = 0
    for i in range(1, len(b) + 1):
        if i == len(b) or (b[i] - b[start]) % 12 or bool(b[i]) != bool(b[start]):
            if b[start]:
                runs.append([start, i, b[start] % 12])
            start = i
    clean = []
    for a, z, r in runs:
        if clean and clean[-1][2] == r and a - clean[-1][1] <= 4:
            clean[-1][1] = z
        else:
            clean.append([a, z, r])
    from .harmony_rules import quality

    result = {}
    # Use sustained bass roots. Qualities need the third, extensions need independent support.
    for a, z, r in clean:
        if z - a < 2:
            continue
        parts = [a] + [u for u in bars if a < u < z] + [z]
        for left, right in zip(parts, parts[1:]):
            if right - left < 2:
                continue
            chroma = np.minimum(f[left:right], 1).mean(0)
            name = quality(chroma, int(r))
            if name and (left in bars or not result or list(result.values())[-1] != name):
                result[left] = name
    return result


if __name__ == "__main__":
    initialize()
    t = time.monotonic()
    notes = comping()
    from .refine import keys, read, write

    info = read("refinement")
    if notes:
        notes = keys(notes, grid, dict(np.load("evidence.npz")))
    from .ownership import opening_parts

    evidence = dict(np.load("evidence.npz"))
    lead, notes, info["opening"] = opening_parts(
        events("lead"), events("rhythm"), notes, grid, evidence, events("drums"), events("bass")
    )
    write("lead.events", lead)
    info["keyboard_restrikes"] = sum(len(n["restrike"]) for n in notes)
    cs = labels(notes)
    if info["enabled"]:
        from .refine import stable_symbols

        old_count = len(cs)
        cs = stable_symbols(cs, bars, meta["cells_per_quarter"])
        info["passing_labels"] = old_count - len(cs)
    write("refinement", info)
    print(len(notes), sum(len(n["p"]) for n in notes), len(cs), Counter(cs.values()))
    print(" ".join("%.1f%s" % (grid[k], v) for k, v in cs.items()))
    write_json("keys.events.json", notes)
    write_json("chords.json", cs)
    write_json(
        "decode_keys.json",
        dict(seconds=round(time.monotonic() - t, 3), events=len(notes), labels=len(cs)),
    )
