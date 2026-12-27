"""Local tests for shared bass, sympathetic partials and re-attacks.

Input consists only of the two pitch trackers, stems and model activations.
Use audio time rather than assuming fixed bar sizes, downbeats or pitch classes.
"""

import json
from pathlib import Path

import numpy as np


def read(name):
    return json.loads(Path(name + ".json").read_text())


def write(name, obj):
    Path(name + ".json").write_text(json.dumps(obj, allow_nan=False))


def shared_low(g, b):
    """Both trackers have a 5 ms source-time hop (the bass input was decimated)."""
    n = min(len(g["pitch"]), len(b["pitch"]))
    x, y = g["pitch"][:n], b["pitch"][:n]
    lo = (x >= 39.5) & (x < 55) & (g["prob"][:n] >= 0.45)
    mask = lo & (b["prob"][:n] >= 0.45) & (abs(x - y) < 0.45)
    share = float(mask.sum() / max(1, lo.sum()))
    fraction = float(mask.sum() / max(1, n))
    # Require recurrence across the track, not a few unison attacks.
    chunks = [mask[k : k + 400] for k in range(0, n, 400)]
    windows = sum(int(u.sum() >= 24) for u in chunks)
    return mask, dict(
        shared_fraction=fraction,
        low_agreement=share,
        windows=windows,
        enabled=share >= 0.25 and fraction >= 0.04 and windows >= 4,
    )


def low_ownership(note, grid, mask, g, bass, bp, times):
    p = note["p"][0]
    if (
        len(note["p"]) != 1
        or p >= 55
        or any(k in note for k in ("vib", "bend", "link", "bilateral"))
    ):
        return False
    a, b = grid[note["a"]], grid[note["b"]]
    u, v = round((a + 0.015) * 200), min(round(b * 200), len(mask))
    if v - u < 10:
        return False
    agree = mask[u:v] & (abs(g["pitch"][u:v] - p) < 0.48)
    if agree.mean() < 0.55:
        return False
    l, r = np.searchsorted(times, [a, b])
    if r <= l or np.mean(bp[l:r, p - 21]) < 0.34:
        return False
    return any(row["p"] == [p] and row["a"] <= note["a"] < row["b"] for row in bass)


def harmonic_shadow(gains, odd, activation, onset, pan_delta):
    """An upper partial without a distinct attack, odd series, or stereo position."""
    lower, upper = gains
    return (
        lower > 0.42
        and 0.025 < upper < 0.35 * lower
        and odd < 0.045
        and activation < 0.45
        and onset < 0.35
        and abs(pan_delta) < 0.10
    )


def separate(lead, rhythm, bass, grid, g, mask, bp, times, evidence, peaks):
    from .polyphony import positions

    edits = []

    def clean(rows, solo):
        out = []
        for i, n in enumerate(rows):
            adjacent = i and rows[i - 1].get("link")
            if not adjacent and low_ownership(n, grid, mask, g, bass, bp, times):
                edits.append(dict(tick=n["a"], pitch=n["p"][0], action="bass_duplicate"))
                continue
            if solo or n.get("bilateral"):
                out.append(n)
                continue
            u, v = n["a"], n["b"]
            keep = list(n["p"])
            for p in n["p"]:
                for m in np.unique(active[u:v]):
                    if not m or p - m not in (12, 19, 24, 28) or not np.all(active[u:v] == m):
                        continue
                    a, b = np.rint(grid[[u, v]] * 100).astype(int)
                    z = peaks[u:v]
                    lo, hi = m - 40, p - 40
                    direct = np.median(z[:, [lo, hi], 0], axis=0)
                    odds = z[:, hi, 1:3].max()
                    spread = np.median(abs(z[:, lo, 3] - z[:, hi, 3]))
                    strength = evidence["ga"][a:b, hi].max(initial=0.0)
                    attack = evidence["go"][max(0, a - 4) : a + 7, hi].max(initial=0.0)
                    if harmonic_shadow(direct, odds, strength, attack, spread):
                        keep.remove(p)
                    break
            if keep and not positions(tuple(keep)):
                keep = n["p"]
            for p in set(n["p"]) - set(keep):
                edits.append(dict(tick=u, pitch=p, action="partial"))
            if keep:
                out.append(dict(n, p=keep))
        return out

    active = np.zeros(len(grid) - 1, int)
    new = clean(lead, True)
    # Never erase an entire pitched part as the result of a source-label decision.
    if not new or len(new) < 0.55 * len(lead):
        return lead, rhythm, []
    for row in new:
        if "bend" not in row:
            active[row["a"] : row["b"]] = row["p"][0]
    return new, clean(rhythm, False), edits


def held_strings(rows, grid, evidence):
    """A tie must retain pitch and physical string. No tie across rests or a new attack."""
    for left, right in zip(rows, rows[1:]):
        if left["b"] != right["a"] or right.get("bilateral"):
            continue
        k = round(grid[right["a"]] * 100)
        if k < 5 or k + 6 > len(evidence["ga"]):
            continue
        prev = set(zip(left["p"], left["strings"]))
        held = []
        for p, s in zip(right["p"], right["strings"]):
            if (p, s) not in prev:
                continue
            sl = slice(k - 4, k + 6)
            if (
                evidence["go"][sl, p - 40].max() < 0.30
                and evidence["ga"][sl, p - 40].min() > 0.35
                and evidence["fund"][sl, p - 40].mean() > 0.40
            ):
                held.append(p)
        if held:
            right["hold"] = held


def keyboard_restrike(pitches, tick, grid, e):
    """Only untie an existing key when the residual attack and envelope restart together."""
    k = round(grid[tick] * 100)
    if k < 7 or k + 7 > len(e["hvol"]):
        return []
    before, after = slice(k - 7, k - 2), slice(k, k + 7)
    level = e["hvol"][after].max()
    if level < max(0.002, 1.8 * e["hvol"][before].mean()):
        return []
    return [
        p
        for p in sorted(pitches)
        if e["ho"][k - 3 : k + 6, p - 40].max() > 0.62
        and e["ha"][after, p - 40].mean() > 0.42
        and e["otherfund"][after, p - 40].mean() > 0.48
        and e["ga"][after, p - 40].mean() < 0.22
    ]


def keys(rows, grid, e):
    """Separate ringing common tones from repeated stabs, even for identical chords."""
    out = []
    for n in rows:
        a = n["a"]
        common = set(n["p"]) & set(out[-1]["p"]) if out and out[-1]["b"] == a else set()
        repeat = keyboard_restrike(common, a, grid, e) if common else []
        for j in range(a + 2, n["b"], 2):
            attacks = keyboard_restrike(n["p"], j, grid, e)
            if attacks:
                out.append(dict(n, a=a, b=j, restrike=repeat))
                a, repeat = j, attacks
        out.append(dict(n, a=a, restrike=repeat))
    return out


def stable_symbols(labels, bars, resolution):
    """In busy bass passages, suppress sub-beat passing labels between downbeats."""
    steps = sorted(labels)
    down = set(bars)
    if len(steps) <= 1.5 * (len(bars) - 1):
        return labels
    return {
        a: labels[a]
        for a, b in zip(steps, steps[1:] + [bars[-1]])
        if a in down or b - a >= resolution
    }


def octave_review(lead, grid, e):
    """Flag unresolved octaves. A large overtone alone cannot prove the register."""
    rows = []
    for n in lead:
        if "bend" in n or n.get("link"):
            continue
        a, b = np.rint(grid[[n["a"], n["b"]]] * 100).astype(int)
        if b - a < 10:
            continue
        k = n["p"][0] - 40
        for other in (k - 12, k + 12):
            if not 0 <= other < 49:
                continue
            sl = slice(a + 1, b - 1)
            energy = e["fund"][sl][:, [k, other]].mean(0)
            conf = e["ga"][sl][:, [k, other]].mean(0)
            if min(energy) > 0.35 and max(energy) > 0.72 and min(conf) > 0.21:
                rows.append(
                    dict(
                        tick=n["a"],
                        pitch=k + 40,
                        alternative=other + 40,
                        fundamentals=energy.round(3).tolist(),
                        activations=conf.round(3).tolist(),
                    )
                )
    return rows


def main():
    g = dict(np.load("f0_guitar.npz"))
    mask, info = shared_low(g, dict(np.load("f0_bass.npz")))
    grid = np.asarray(read("grid")["grid"])
    evidence = dict(np.load("evidence.npz"))
    info.update(edits=[], octaves=octave_review(read("lead.events"), grid, evidence))
    info["enabled"] = bool(info["enabled"] and read("inventory")["roles"]["bass"]["use"])
    if not info["enabled"]:
        mask[:] = False
    if info["enabled"] or read("rhythm.events"):
        import soundfile as sf

        from .polyphony import stereo_peaks

        x, sr = sf.read("stems/guitar.wav", dtype="float32")
        peaks = stereo_peaks(x, sr, grid, np.arange(40, 89))
        lead, rhythm, edits = separate(
            read("lead.events"),
            read("rhythm.events"),
            read("bass.context"),
            grid,
            g,
            mask,
            np.load("bp_bass/activations.npz")["note"],
            np.load("bp_bass/time.npy"),
            evidence,
            peaks,
        )
        write("lead.events", lead)
        write("rhythm.events", rhythm)
        info["edits"] = edits
        stats = read("polyphony")
        stats.update(emitted=len(rhythm), enabled=bool(rhythm))
        write("polyphony", stats)
    else:
        info["enabled"] = False
    write("refinement", info)


if __name__ == "__main__":
    main()
