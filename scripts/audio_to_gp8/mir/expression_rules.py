"""Post-decode decisions based on local acoustic evidence. Indices are sixteenth cells."""

import numpy as np
from scipy.ndimage import gaussian_filter1d


def bend_arc(pitches, periodicity, base, step_ms=10):
    """Identify a resolved, single excursion with audible slopes and stable anchors.
    Physical base may precede the apex. Return GP units (50 per semitone).
    """
    if len(pitches) < 16 or np.mean(np.asarray(periodicity) >= 0.55) < 0.70:
        return
    x = gaussian_filter1d(np.asarray(pitches, dtype=float) - base, 1)
    if abs(np.median(x[:3])) > 0.42 or abs(np.median(x[-4:])) > 0.4:
        return
    j = int(np.argmax(x))
    peak = np.quantile(x[max(0, j - 3) : j + 4], 0.75)
    if not 0.55 <= peak <= 3.65 or j < 4 or j > len(x) - 5:
        return
    if np.max(abs(np.diff(x))) > max(0.45, peak * 0.34):
        return
    high = np.flatnonzero(x >= 0.78 * peak)
    if not len(high) or np.any(np.diff(high) > 2):
        return
    if len(high) * step_ms < 30:
        return
    left, right = high[0], high[-1]
    if np.min(x[:left], initial=0) < -0.55 or np.min(x[right:], initial=0) < -0.55:
        return
    rising = np.count_nonzero((x[:left] > 0.12 * peak) & (x[:left] < 0.78 * peak))
    falling = np.count_nonzero((x[right:] > 0.12 * peak) & (x[right:] < 0.78 * peak))
    if min(rising, falling) < 2:
        return
    amount = int(round(peak * 2)) * 25
    low = np.flatnonzero((np.arange(len(x)) > right) & (x <= 0.16 * peak))
    if not len(low):
        return
    pos = lambda k: int(np.clip(round(100 * k / len(x)), 1, 99))
    return [
        [0, 0],
        [pos(left), amount],
        [pos(right), amount],
        [pos(low[0]), 0],
        [100, 0],
    ]


def refine(seq, grid, ev):
    """Fuse only genuine arcs spanning notes without a new pluck. Trim quiet releases."""
    out = []
    log = []
    i = 0

    def ix(n):
        return int(round(grid[n] * 100))

    while i < len(seq):
        n = dict(seq[i])
        take = 1
        for size in (4, 3, 2):
            part = seq[i : i + size]
            if len(part) != size or any("bend" in u or "link" in u for u in part):
                continue
            if i and seq[i - 1].get("link"):
                continue
            if any(u["b"] != v["a"] for u, v in zip(part, part[1:])):
                continue
            a = ix(n["a"])
            b = ix(part[-1]["b"])
            if b - a > 240 or b - a < 18:
                continue
            if any(
                np.max(ev["att"][max(0, ix(u["a"]) - 3) : ix(u["a"]) + 4]) > 0.32 for u in part[1:]
            ):
                continue
            base = part[-1]["p"][0]
            if min(u["p"][0] for u in part) < base or max(u["p"][0] for u in part) - base > 4:
                continue
            arc = bend_arc(ev["f0"][a:b], ev["conf"][a:b], base)
            if not arc:
                continue
            n.update(p=[base], b=part[-1]["b"], bend=arc)
            n.pop("vib", None)
            n.pop("pm", None)
            log.append(dict(action="joined_bend", start=n["a"], count=size, curve=arc))
            take = size
            break
        if not any(k in n for k in ("link", "bend", "vib")) and n["b"] - n["a"] >= 3:
            lo = ix(n["a"])
            hi = ix(n["b"])
            level = np.percentile(ev["rms"][lo:hi], 80)
            stop = n["b"]
            while stop > n["a"] + 1:
                sl = slice(ix(stop - 1), ix(stop))
                quiet = np.percentile(ev["rms"][sl], 80) < 0.22 * level
                supported = (
                    np.mean(ev["ga"][sl, n["p"][0] - 40]) >= 0.22
                    or np.mean((abs(ev["cre"][sl] - n["p"][0]) < 0.5) & (ev["conf"][sl] > 0.55))
                    > 0.35
                )
                if not quiet or supported:
                    break
                stop -= 1
            if stop < n["b"]:
                log.append(dict(action="quiet_tail", start=n["a"], cells=n["b"] - stop))
                n["b"] = stop
        out.append(n)
        i += take
    return out, log


def ornaments(raw, seq, grid, ev):
    """Return uncertain pre-attacks for review, without forcing an extra GP attack."""
    starts = np.array([grid[n["a"]] for n in seq])
    for note in raw:
        t = note["onset_sec"]
        p = note["sounding_pitch"]
        if not 0 < note["offset_sec"] - t <= 0.12 or note["confidence"] < 0.4 or not 40 <= p <= 88:
            continue
        j = int(np.searchsorted(starts, t + 0.025))
        if j >= len(starts) or starts[j] - t > 0.12 or abs(note["offset_sec"] - starts[j]) > 0.055:
            continue
        if not 1 <= abs(seq[j]["p"][0] - p) <= 7:
            continue
        if j and seq[j - 1]["p"][0] == p and grid[seq[j - 1]["b"]] >= t - 0.03:
            continue
        sl = slice(round(t * 100), round(starts[j] * 100))
        if np.mean((abs(ev["cre"][sl] - p) < 0.6) & (ev["conf"][sl] > 0.5)) >= 0.5:
            yield dict(time=t, pitch=p, next_cell=seq[j]["a"])


def revise_attacks(seq, grid, ev):
    """Recover re-plucks and measured returns without breaking legato or changing the grid."""
    result, edits = [], []

    def frame(i):
        return round(grid[i] * 100)

    for pos, note in enumerate(seq):
        n = dict(note)
        p = n["p"][0]
        a, b = frame(n["a"]), frame(n["b"])
        tied = n.get("link") or (pos and seq[pos - 1].get("link"))
        if tied or b - a < 18 or p < 40 or p > 88:
            result.append(n)
            continue
        # Refine an already detected gesture, or a note with a genuine plateau.
        # Never join across an onset during this pass.
        contour = ev["cre"][a:b]
        prob = ev["conf"][a:b]
        if not n.get("vib") and len(contour) > 20 and np.mean(prob > 0.65) > 0.80:
            arc = bend_arc(contour, prob, p)
            if arc and np.max(ev["att"][a + 6 : b - 5], initial=0) < 0.32:
                n["bend"] = arc
                n.pop("pm", None)
                edits.append(dict(action="measured_return", start=n["a"], curve=arc))
        if any(k in n for k in ("vib", "bend", "pm")):
            result.append(n)
            continue
        for i in range(n["a"] + 1, n["b"]):
            k = frame(i)
            if k - frame(n["a"]) < 9 or b - k < 9:
                continue
            flux = ev["att"][k - 3 : k + 4]
            onset = ev["go"][k - 4 : k + 5, p - 40]
            if max(flux) < 0.34 or max(onset) < 0.54:
                continue
            after = slice(k + 1, k + 8)
            before = slice(k - 6, k)
            level = np.median(ev["rms"][after])
            if level < 1.8 * max(0.0004, np.min(ev["rms"][before])):
                continue
            if (
                np.mean(ev["ga"][after, p - 40]) < 0.33
                or np.mean(abs(ev["cre"][after] - p) < 0.55) < 0.65
            ):
                continue
            result.append(dict(n, b=i))
            n["a"] = i
            edits.append(dict(action="reattack", start=i, pitch=p))
        result.append(n)
    return result, edits


def resolve_releases(seq, grid, ev):
    """Combine a short upper plateau and lower sustain if a measured release connects them.

    A legato label alone is insufficient. A new attack, register jump or
    simultaneous moving pitch invalidates the merge. Keep the outgoing link.
    """
    result, edits = [], []
    for src in seq:
        n = dict(src)
        if not result:
            result.append(n)
            continue
        prev = result[-1]
        gap = prev["p"][0] - n["p"][0]
        if (
            gap not in (1, 2, 3)
            or prev["b"] != n["a"]
            or n["p"][0] <= 40
            or prev.get("link") == "slide"
            or prev.get("bend")
            or n.get("bend")
            or prev.get("vib")
            or (len(result) > 1 and result[-2].get("link"))
        ):
            result.append(n)
            continue
        a, mid, b = [round(100 * grid[i]) for i in [prev["a"], n["a"], n["b"]]]
        if not (7 <= mid - a <= 35 and b - mid >= 14 and b - a >= 27):
            result.append(n)
            continue
        instrument = n["p"][0]
        peak = ev["att"][mid - 3 : mid + 4].max()
        attack = ev["go"][mid - 3 : mid + 4, instrument - 40].max()
        if peak > 0.32 or (attack > 0.54 and peak > 0.18):
            result.append(n)
            continue
        left, right = max(a + 2, mid - 12), min(b - 2, mid + 16)
        f0 = np.asarray(ev["cre"][left:right]) - instrument
        prob = ev["conf"][left:right]
        if (
            np.mean(prob > 0.36) < 0.56
            or abs(np.median(f0[:4]) - gap) > 0.36
            or abs(np.median(f0[-4:])) > 0.33
            or np.ptp(f0) > gap + 0.94
        ):
            result.append(n)
            continue
        smooth = gaussian_filter1d(f0.astype(float), 1)
        lower = np.flatnonzero(smooth <= 0.18 * gap)
        if len(lower):
            stop = int(lower[0])
            high = np.flatnonzero(smooth[:stop] >= 0.82 * gap)
            if len(high):
                start = int(high[-1])
                # Short steps are often pull-offs or a quantization artifact.
                if (
                    stop - start >= 3
                    and abs(start + left - mid) <= 9
                    and np.max(np.diff(smooth[start : stop + 1])) < 0.09
                    and np.max(abs(np.diff(f0[start : stop + 1]))) < 0.83 * gap
                ):
                    pos = lambda k: round(100 * (k + left - a) / (b - a), 2)
                    curve = [
                        [0, gap * 50],
                        [pos(start), gap * 50],
                        [pos(stop), 0],
                        [100, 0],
                    ]
                    result[-1] = dict(n, a=prev["a"], bend=curve, vel=prev["vel"])
                    result[-1].pop("pm", None)
                    edits.append(dict(action="joined_release", start=prev["a"], curve=curve))
                    continue
        result.append(n)
    return result, edits
