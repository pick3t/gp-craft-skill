"""Evidence-limited pitch changes, note endings and continuous bends at 10 ms."""

import numpy as np
from scipy.ndimage import gaussian_filter1d
from scipy.signal import find_peaks

from .lattice import read, put


def minimum_seconds(beat, density):
    # Density counts independent attacks per quarter, not the number of F0 samples.
    return float(np.clip(beat / (12 if density >= 5 else 6), 0.035, 0.10))


def half_change(e, lo, hi, threshold):
    """Only split two independently supported, stable plateaus separated by an attack."""
    middle = (lo + hi) // 2
    if min(middle - lo, hi - middle) < max(4, round(100 * threshold)):
        return
    result = []
    for a, b in ((lo, middle), (middle, hi)):
        sl = slice(a + 1, b)
        values = e["f0"][sl]
        pitch = int(round(np.median(values)))
        if not 40 <= pitch <= 88 or np.mean(abs(values - pitch) < 0.45) < 0.68:
            return
        if np.mean(e["gs"][sl, pitch - 40]) < 0.56:
            return
        reliable = (abs(e["cre"][sl] - pitch) < 0.50) & (e["conf"][sl] > 0.5)
        if reliable.mean() < 0.5 and e["ga"][sl, pitch - 40].mean() < 0.36:
            return
        result.append(pitch)
    if not 1 <= abs(result[0] - result[1]) <= 9:
        return
    attack = slice(middle - 2, middle + 3)
    if e["att"][attack].max() < 0.21 or e["go"][attack, result[1] - 40].max() < 0.29:
        return
    return result


def contour(values, prob, base):
    """Retain the start, plateau and end of each resolved excursion, in GP units."""
    if len(values) < 20 or np.mean(prob > 0.55) < 0.7:
        return
    y = gaussian_filter1d(np.asarray(values, float) - base, 1)
    if y.min() < -0.48 or y.max() > 3.7 or np.max(abs(np.diff(y))) > 0.52:
        return
    if np.ptp(y) < 0.78:
        return
    # Suppress shallow periodic vibrato. Keep valleys for a return followed by another rise.
    high = find_peaks(y, prominence=0.70, distance=10)[0]
    low = find_peaks(-y, prominence=0.70, distance=10)[0]
    knots = sorted([0, *high, *low, len(y) - 1])
    if len(knots) > 7 or (len(high) == 0 and len(low) > 0):
        return
    curve = []
    for j, k in enumerate(knots):
        center = np.median(y[max(0, k - 1) : k + 2])
        v = max(0, int(round(center * 2)) * 25)
        left = right = k
        while left > (knots[j - 1] if j else 0) and abs(y[left - 1] - center) <= 0.16:
            left -= 1
        while (
            right < (knots[j + 1] if j + 1 < len(knots) else k)
            and abs(y[right + 1] - center) <= 0.16
        ):
            right += 1
        for ix in sorted({left, right}):
            at = int(round(100 * ix / (len(y) - 1)))
            if not curve or at > curve[-1][0]:
                curve.append([at, v])
    if len(curve) < 3 or curve[0][0] != 0 or curve[-1][0] != 100:
        return
    if max(v for _, v in curve) < 50 or min(v for _, v in curve) > 0:
        return
    fit = np.interp(np.linspace(0, 100, len(y)), *zip(*curve)) / 50
    if np.mean(abs(fit - y)) < 0.18 and np.max(abs(fit - y)) < 0.58:
        return curve


def release_cell(n, grid, e):
    """Conservative terminal decay test. Keep coherent decays and linked gestures."""
    a, b = n["a"], n["b"]
    if b - a < 2 or any(k in n for k in ("bend", "vib", "link")):
        return b
    p = n["p"][0]
    frames = np.rint(grid[a : b + 1] * 100).astype(int)
    volume = e["rms"][frames[0] : frames[-1]]
    level = np.percentile(volume, 85)
    end = b
    for i in range(b - 1, a, -1):
        sl = slice(frames[i - a], frames[i - a + 1])
        rms = e["rms"][sl]
        coherent = np.mean((abs(e["cre"][sl] - p) < 0.5) & (e["conf"][sl] > 0.60))
        if (
            np.percentile(rms, 70) > 0.36 * level
            or coherent > 0.50
            or np.mean(e["ga"][sl, p - 40]) > 0.35
        ):
            break
        end = i
    # A single quiet subdivision is often an intentional short articulation.
    # Keep conventional note lengths unless the tail is sustained silence.
    if b - end == 1 and (b - a <= 2 or end % 2):
        return b
    return end


def revise(seq, grid, q, e, *, prequantized=False):
    """Honor the unified lattice. Only standalone, unquantized input can request a split."""
    extra = 2 if q == 4 and not prequantized else 1
    ticks = np.rint(grid * 100).astype(int)
    hard = find_peaks(e["att"], height=0.23, prominence=0.12, distance=4)[0]
    edits = []
    out = []
    for j, note in enumerate(seq):
        n = dict(note)
        a, b = n["a"], n["b"]
        lo, hi = ticks[a], ticks[b]
        p = n["p"][0]
        linked = n.get("link") or (j and seq[j - 1].get("link"))
        if not linked and b - a >= 3 and not (n.get("whammy") or n.get("tremolo")):
            stop = release_cell(n, grid, e)
            if stop != b:
                edits.append(dict(action="decay", tick=a, cells=b - stop))
                b = n["b"] = stop
                hi = ticks[b]
            if hi - lo >= 20 and p > 40 and e["att"][lo + 5 : hi - 4].max(initial=0) < 0.38:
                curve = contour(e["cre"][lo:hi], e["conf"][lo:hi], p)
                if curve:
                    old = n.get("bend", [[0, 0], [100, 0]])

                    def err(c):
                        pred = np.interp(np.linspace(0, 100, hi - lo), *zip(*c)) / 50
                        return np.mean(abs(e["cre"][lo:hi] - p - pred))

                    if err(curve) + 0.12 < err(old):
                        n.update(bend=curve)
                        n.pop("pm", None)
                        edits.append(dict(action="contour", tick=a, curve=curve))
        pieces = []
        if extra == 2 and not linked and not any(k in n for k in ("bend", "vib", "pm")):
            for k in range(a, b):
                u, v = ticks[k : k + 2]
                beat = (grid[k + 1] - grid[k]) * q
                density = np.sum(abs(hard - u) < beat * 50)
                threshold = minimum_seconds(beat, density)
                pair = half_change(e, u, v, threshold)
                if pair and p in pair and (k == a or pair[0] == p) and (k + 1 == b or pair[1] == p):
                    pieces = [
                        dict(n, a=2 * a, b=2 * k + 1, p=[pair[0]]),
                        dict(n, a=2 * k + 1, b=2 * b, p=[pair[1]]),
                    ]
                    edits.append(dict(action="fast_attack", tick=k, pitches=pair))
                    break
        out.extend(pieces or [dict(n, a=a * extra, b=b * extra)])
    if extra == 2 and not any(edit["action"] == "fast_attack" for edit in edits):
        for n in out:
            n.update(a=n["a"] // 2, b=n["b"] // 2)
        extra = 1
    return out, extra, edits


def main():
    plan = read("ensemble_plan")
    clock = plan["clock"]
    native = read("lattice")
    stats = read("decision")
    lead, _, edits = revise(
        read("lead.events"),
        np.array(read("grid")["grid"]),
        clock["cells_per_quarter"],
        dict(np.load("evidence.npz")),
        prequantized=True,
    )
    for i, n in enumerate(lead):
        if n["p"][0] <= 40:
            n["p"][0] = 40
            n.pop("bend", None)
        if n.get("link") and (i + 1 == len(lead) or lead[i + 1]["a"] != n["b"]):
            n.pop("link")
    q = clock["cells_per_quarter"]
    scale = 24 // q if stats["mixed"] else 1
    ticks = native["ticks"]
    for k, notes in [
        ("lead", lead),
        ("initial", read("initial.events")),
        ("rhythm", read("rhythm.events")),
        ("keys", read("keys.events")),
    ]:
        put(k + ".events", [dict(n, a=ticks[n["a"]], b=ticks[n["b"]]) for n in notes])
    put("chords", {ticks[int(k)]: v for k, v in read("chords").items()})
    for k in ("drums", "bass"):
        put(k + ".events", [dict(n, a=n["a"] * scale, b=n["b"] * scale) for n in plan[k]])
    final = dict(clock, kit_resolution=q)
    if stats["mixed"]:
        grid = clock["grid"]
        div = stats["divisions"]
        parts = {k: div for k in ("lead", "rhythm", "keys")}
        parts["bass"] = [q] * len(div)
        final.update(
            divisions=parts,
            bar=[i * scale for i in clock["bar"]],
            cells_per_quarter=24,
            grid=np.interp(
                np.arange((len(grid) - 1) * scale + 1) / scale, np.arange(len(grid)), grid
            ).tolist(),
        )
    put("grid", final)
    # The review queue uses the same final coordinates as the score.
    review = read("refinement")
    for entry in review["octaves"]:
        entry["tick"] = ticks[entry["tick"]]
    put("refinement", review)
    put(
        "adaptation",
        dict(
            input_cells_per_quarter=q,
            factor=scale,
            edits=edits,
            density=read("density"),
            subdivision=stats,
        ),
    )


if __name__ == "__main__":
    main()
