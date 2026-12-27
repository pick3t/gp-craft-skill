"""Frame-to-note lead decoder, articulation inference and diagnostic pass."""

import time
from collections import Counter

import numpy as np
import scipy.ndimage as ndi
import scipy.signal as ss

from ..common import read_json, write_json


def initialize():
    global meta, grid, bars, ev, notes, D
    meta = read_json("grid.json")
    grid = np.array(meta["grid"])
    bars = meta["bar"]
    ev = dict(np.load("evidence.npz"))
    notes = np.arange(40, 89)
    D = aggregate()


def frames(a, b, lo=0.019, hi=0.003):
    return slice(round((grid[a] + lo) * 100), round((grid[b] - hi) * 100))


def aggregate():
    t = grid[:-1, None] + np.diff(grid)[:, None] * np.linspace(0.16, 0.89, 9)
    ix = np.rint(t * 100).astype(int).clip(0, len(ev["time"]) - 1)
    D = {
        k: ev[k][ix].mean(1)
        for k in [
            "ga",
            "go",
            "gs",
            "ha",
            "hs",
            "otherfund",
            "score",
            "fund",
            "ms",
            "gc",
            "ma",
            "rms",
            "conf",
            "hvol",
        ]
    }
    f0 = ev["f0"][ix]
    f0mid = np.median(f0, axis=1)
    td = grid[:-1, None] * 100 + np.arange(-4, 6)
    i = np.rint(td).astype(int).clip(0, len(ev["time"]) - 1)
    ac = ev["att"][i].max(1)
    D.update(f0=f0mid, attack=ac, on=ev["go"][i].max(1))
    return D


def pitches(correct=True):
    # A second pass penalizes octave and twelfth errors with direct support tests.
    p = D["score"] + 0.09 * D["ga"] + 0.045 * D["gc"] + 0.045 * D["ms"] + 0.05 * D["fund"]
    if correct:
        upper = np.zeros_like(p)
        for diff in [12, 19]:
            high = D["fund"][:, diff:]
            low = D["fund"][:, :-diff]
            alt = np.maximum(D["ga"][:, diff:], 0.7 * D["ma"][:, diff:])
            cand = (high > 0.80) & (D["gs"][:, diff:] > 0.54) & ((alt > 0.20) | (high > 0.87))
            # require multiple frames with upper-register independent support
            gain = (
                np.clip((high - low - 0.29) * 1.1, 0, 0.48)
                * cand
                * np.clip((alt - D["ga"][:, :-diff] + 0.31) * 3, 0, 1)
                * np.clip((D["gs"][:, diff:] - 0.56) * 2.9, 0, 1)
            )
            # An octave change needs support outside a single harmonic stack.
            raw = D["ms"][:, diff:] - D["ms"][:, :-diff]
            new = D["on"][:, diff:] - 0.7 * D["on"][:, :-diff]
            gain *= np.where((raw > 0.08) & ((new > 0.08) | (alt > 0.5)), 1.0, 0.25)
            gain *= np.clip((1.12 - D["conf"][:, None]) * 1.62, 0.27, 1.0)
            gain = ndi.gaussian_filter1d(gain, 0.85, axis=0) * 0.85 + gain * 0.15
            p[:, :-diff] -= gain * 0.42
            upper[:, diff:] = np.maximum(upper[:, diff:], gain * 0.70)
        p += upper + 0.045 * D["ga"] + 0.018 * D["fund"]
        p += 0.020 * (D["ga"] > 0.65) * (D["fund"] > 0.66)
        p += 0.045 * D["ga"] * (D["gs"] > 0.84) * (D["fund"] > 0.75) * (D["conf"][:, None] < 0.46)
    # Spectral and energy gates distinguish decay, weak but coherent notes and silence
    vol = 20 * np.log10(D["rms"] + 1e-9)
    ref = ndi.percentile_filter(vol, 90, size=39)
    snr = vol - ref
    rest = (
        (vol < -66)
        | (snr < -23)
        | ((snr < -15) & (D["conf"] < 0.41) & (D["ga"].max(1) < 0.43))
        | ((vol < -54) & (D["conf"] < 0.33))
    )
    if correct:
        # Reassign a melody leaking into the residual stem in sparse breaks.
        occupied = np.zeros(len(p))
        for event in read_json("bass.events.json"):
            occupied[event["a"] : event["b"]] = 1
        sparse = ndi.uniform_filter1d(occupied, 15) < 0.14
        support = D["ha"] * 0.65 + D["hs"] * 0.28 + D["otherfund"] * 0.14 + D["ma"] * 0.30
        use = (
            sparse
            & (D["hvol"] > 0.004)
            & (D["ga"].max(1) > 0.19)
            & (support.max(1) > 0.88)
            & (vol < -35)
        )
        p[use] = p[use] * 0.61 + support[use] * 0.78
        rest[use] = False
    prior = np.zeros(len(notes))
    trace = []
    delta = abs(notes[:, None] - notes)
    dist = np.where(delta == 0, 0, 0.092 + np.minimum(delta, 12) * 0.019 + 0.115 * (delta > 10))
    for k, row in enumerate(p):
        cost = dist * np.clip(1.54 - D["attack"][k] * 2.1, 0.38, 1.36)
        cost += 0.062 * ((k % 2) == 1) * (delta > 0)
        if correct:
            cost += 0.104 * (delta > 10) + 0.16 * ((delta == 12) | (delta == 19)) * (
                D["attack"][k] < 0.36
            )
        if k and rest[k - 1]:
            cost *= 0.1
        scores = prior[:, None] - cost
        trace.append(scores.argmax(0))
        prior = scores.max(0) + (row if not rest[k] else 0)
    route = [prior.argmax()]
    for e in trace[:0:-1]:
        route.append(e[route[-1]])
    path = notes[route[::-1]]
    path[rest] = 0
    if correct:
        # Check large octave alternatives against confident monophonic frames and
        # the unseparated mix. Fall back on ambiguous stretches, never fill rests.
        baseline, _ = pitches(False)
        changed = (abs(baseline - path) >= 10) & (baseline > 0) & (path > 0)
        for block in ndi.find_objects(ndi.label(changed)[0]):
            ids = np.arange(len(path))[block[0]]
            x = baseline[ids] - 40
            y = path[ids] - 40
            delta = np.mean(D["ms"][ids, y] - D["ms"][ids, x])
            v = np.mean(D["conf"][ids])
            amp = np.mean(D["fund"][ids, y] - D["fund"][ids, x])
            support = np.mean(D["ga"][ids, y] - D["ga"][ids, x])
            if (
                delta < -0.20
                or (v > 0.58 and amp < 0.28 and support < 0.12)
                or (support < -0.20 and v > 0.49)
            ):
                path[ids] = baseline[ids]
    return path, p


def cleanup(path, p):
    # Prefer continuous tone to one-cell spurs without an attack
    path = path.copy()
    for j in range(1, len(path) - 1):
        a, b, c = path[j - 1 : j + 2]
        if b == a or b == c:
            continue
        if a == c and (
            b == 0 or (D["attack"][j] < 0.21 and D["conf"][j] < 0.42) or abs(b - a) <= 1
        ):
            path[j] = a
            continue
        if not b:
            continue
        if a and c and abs(a - c) <= 2 and min(abs(b - a), abs(b - c)) > 6 and D["attack"][j] < 0.3:
            path[j] = a
            continue
        if (
            a
            and abs(a - b) == 1
            and D["attack"][j] < 0.32
            and D["ga"][j, b - 40] < 0.42
            and (abs(a - c) > 3 or not c or abs(a - c) == 1)
        ):
            path[j] = a
        elif (
            c
            and abs(c - b) == 1
            and (not a or (abs(b - a) > 4 and D["attack"][j + 1] < 0.22 and j % 2))
        ):
            path[j] = c
        elif (
            j % 2
            and a
            and c
            and abs(a - c) > 5
            and D["attack"][j] < 0.24
            and D["conf"][j] < 0.35
            and D["ga"][j, b - 40] < 0.40
        ):
            path[j] = a
    return path


def split(path):
    out = []
    for j, b in enumerate(path):
        if not b:
            continue
        repeat = False
        if out and out[-1]["b"] == j and out[-1]["p"][0] == b:
            flux = D["attack"][j]
            onset = D["on"][j, b - 40]
            growth = D["rms"][j] / D["rms"][j - 1]
            same = out[-1]["a"]
            repeat = (
                (
                    flux > 0.38
                    and (onset > 0.48 or growth > 1.65)
                    or flux > 0.55
                    and onset > 0.29
                    or (flux > 0.28 and onset > 0.77 and growth > 1.27)
                )
                and (j - same > 1 or flux > 0.57)
                and (j % 2 == 0 or flux > 0.5)
            )
            if not repeat:
                out[-1]["b"] += 1
                continue
        out.append(dict(a=j, b=j + 1, p=[int(b)]))
    return out


def span(n):
    return n["b"] - n["a"]


def pt(n):
    return n["p"][0]


def curve(n):
    a, b = n["a"], n["b"]
    pitch = pt(n)
    sl = frames(a, b, 0.0, 0)
    x = ev["f0"][sl]
    y = ev["cre"][sl]
    w = ev["conf"][sl]
    # If the octave diagnosis won, use folded F0 only when it is close
    out = x.copy()
    for z in [12, -12, 19, -19]:
        ok = (abs(x + z - pitch) < 1.3) & (abs(x - pitch) > 6)
        out[ok] = x[ok] + z
    ok = (abs(y - pitch) < 1.8) & (w > 0.55)
    out[ok] = y[ok]
    return ndi.median_filter(out, size=3)


def gestures(seq):
    out = []
    for i, n in enumerate(seq):
        if out and out[-1]["b"] == n["a"]:
            prev = out[-1]
            diff = pt(n) - pt(prev)
            j = n["a"]
            at = D["attack"][j]
            if not diff and at < 0.30:
                prev["b"] = n["b"]
                continue
            if (
                1 <= diff <= 3
                and (i < 2 or pt(seq[i - 2]) != pt(n))
                and "bend" not in prev
                and span(prev) <= 2
                and (span(n) >= 2 or diff == 2)
                and at < 0.35
            ):
                x = curve(prev)
                y = curve(n)
                joint = np.r_[x[1:], y[: min(10, len(y))]] - pt(prev)
                step = np.diff(joint)
                ramp = ((joint > 0.23) & (joint < diff - 0.22)).sum()
                if (
                    ramp >= 3
                    and np.max(abs(step)) < 1.25
                    and np.median(joint[:3]) < 0.65
                    and np.median(joint[-4:]) > diff - 0.5
                ) or (
                    diff == 2
                    and span(n) >= 3
                    and (abs(step) < 0.8).sum() >= len(step) - 2
                    and ramp >= 3
                    and at < 0.22
                    and np.max(abs(step)) < 1.4
                ):
                    prev["bend"] = [
                        [0, 0],
                        [
                            round(100 * (span(prev) + 0.35) / (n["b"] - prev["a"])),
                            int(50 * diff),
                        ],
                        [100, int(50 * diff)],
                    ]
                    prev["b"] = n["b"]
                    continue
            if prev.get("bend") and diff == 0 and at < 0.255 and span(n) >= 2:
                am = prev["bend"][-1][1]
                if (
                    am
                    and abs(np.median(curve(n)[:7]) - pt(n)) < 0.56
                    and np.max(abs(np.diff(np.r_[curve(prev)[-6:], curve(n)[:6]]))) < 1.1
                ):
                    frac = span(prev) / (n["b"] - prev["a"])
                    prev["bend"] = [
                        [0, 0],
                        [round(prev["bend"][1][0] * frac), am],
                        [round(100 * frac - 2), am],
                        [
                            min(
                                100,
                                round((span(prev) + 0.55) / (n["b"] - prev["a"]) * 100),
                            ),
                            0,
                        ],
                        [100, 0],
                    ]
                    prev["b"] = n["b"]
                    continue
        out.append(dict(n))
    return out


def articulate(seq):
    for i, n in enumerate(seq):
        a, b = n["a"], n["b"]
        x = curve(n)
        m = pt(n)
        # Quantize short attacks starting with a bend below the sustained note.
        if "bend" not in n and span(n) >= 2 and len(x) >= 13:
            f = x[1:5]
            plateau = x[9 : min(len(x), 27)]
            offset = m - np.median(f[:3])
            rise = x[1:12] - x[1]
            if (
                0.60 < offset < 3.35
                and abs(np.median(plateau) - m) < 0.43
                and np.max(abs(np.diff(x[1:11]))) < 1.15
                and np.max(rise) > 0.58
                and D["attack"][a] > 0.27
            ):
                amount = int(round(offset)) if offset >= 0.78 else 0.5
                n["p"] = [m - int(round(amount))]
                if amount == 0.5:
                    n["p"] = [m - 1]
                    amount = 1
                n["bend"] = [
                    [0, 0],
                    [max(4, round(100 * 0.91 / span(n))), int(amount * 50)],
                    [100, int(amount * 50)],
                ]
        if span(n) >= 3:
            region = x[6:-3]
            valid = region[(abs(region - m) < 1.2)]
            if len(valid) > 22:
                osc = ndi.gaussian_filter1d(valid, 1.25)
                peaks = ss.find_peaks(osc, prominence=0.26, distance=10)[0]
                dips = ss.find_peaks(-osc, prominence=0.26, distance=10)[0]
                if len(peaks) + len(dips) >= 3 and np.std(osc) > 0.13:
                    n["vib"] = "Wide" if np.std(osc) > 0.36 else "Slight"
                if (
                    not n.get("bend")
                    and np.quantile(osc, 0.88) > m + 0.39
                    and np.quantile(osc, 0.11) > m - 0.22
                    and np.median(osc[-5:]) > m + 0.25
                    and "vib" not in n
                    and abs(x[2] - m) < 0.29
                ):
                    n["bend"] = [[0, 0], [60, 25], [100, 25]]
        if i and seq[i - 1]["b"] == a:
            prev = seq[i - 1]
            dp = pt(n) - pt(prev)
            if 1 <= abs(dp) <= 7 and "bend" not in prev and "bend" not in n:
                k = round(grid[a] * 100)
                y = ev["f0"][max(0, k - 6) : k + 8]
                mid = (y - pt(prev)) / dp
                flow = (
                    np.sum((mid > 0.15) & (mid < 0.85)) >= 3
                    and np.max(abs(np.diff(mid))) < 0.76
                    and abs(mid[0]) < 0.24
                    and abs(mid[-1] - 1) < 0.23
                )
                if flow and abs(dp) >= 2:
                    prev["link"] = "slide"
                elif (
                    abs(dp) <= 4
                    and D["attack"][a] < 0.238
                    and (span(prev) <= 2 or span(n) <= 2)
                    and D["conf"][a] > 0.45
                    and abs(D["f0"][a] - pt(n)) < 0.65
                ):
                    prev["link"] = "hopo"
        n["vel"] = round(np.clip(92 + 17 * np.log10(np.max(D["rms"][a:b]) / 0.037), 53, 110))
        if span(n) <= 2 and (not n.get("bend")) and D["rms"][a] > 0.014:
            cut = ev["rms"][frames(a, b)]
            if (
                cut[-3:].mean() < 0.32 * np.max(cut)
                and D["attack"][a] > 0.38
                and D["conf"][a] > 0.6
            ):
                n["pm"] = True
    return seq


def decode(fix=True):
    path, p = pitches(fix)
    seq = split(cleanup(path, p))
    # Reject a single octave jump into a sustained pitch when only the
    # subharmonic changed and no new attack occurred.
    if fix:
        tmp = []
        for cur in seq:
            if (
                tmp
                and cur["a"] == tmp[-1]["b"]
                and abs(pt(tmp[-1]) - pt(cur)) in [12, 19]
                and D["attack"][cur["a"]] < 0.285
            ):
                last = tmp[-1]
                scores = [
                    np.mean(
                        (
                            D["ga"]
                            + 0.30 * D["fund"]
                            + 0.62 * D["gs"]
                            + 0.50 * D["ms"]
                            + 0.66 * D["score"]
                        )[last["a"] : cur["b"], q - 40]
                    )
                    for q in (pt(last), pt(cur))
                ]
                if scores[1] > scores[0]:
                    last["p"] = cur["p"]
                last["b"] = cur["b"]
            else:
                tmp.append(cur)
        seq = tmp
    if fix:
        # In a double stop or octave unison, follow continuous upper melody
        # only with an independent peak in either stem and contiguous support.
        for i, n in enumerate(seq[1:-1], 1):
            prev, nxt = seq[i - 1], seq[i + 1]
            lo = pt(n)
            for diff in [12, 19, -12]:
                hi = lo + diff
                if not 40 <= hi <= 88 or prev["b"] != n["a"] or nxt["a"] != n["b"]:
                    continue
                if abs(pt(prev) - lo) + abs(pt(nxt) - lo) < 22:
                    continue
                if abs(pt(prev) - hi) + abs(pt(nxt) - hi) > 10:
                    continue
                ids = np.arange(n["a"], n["b"])
                sup = np.maximum(D["ga"][ids, hi - 40], D["ha"][ids, hi - 40])
                harmonic = np.maximum(D["gs"][ids, hi - 40], D["hs"][ids, hi - 40])
                if (
                    np.mean(sup) > 0.39
                    and harmonic.mean() > 0.55
                    and np.mean(D["conf"][ids]) < 0.73
                ):
                    n["p"] = [hi]
                    break
        # Smooth register transitions only in the absence of clear reattacks.
        for i in range(1, len(seq) - 1):
            n = seq[i]
            prev = seq[i - 1]
            nxt = seq[i + 1]
            if span(n) > 2 or abs(pt(prev) - pt(n)) < 11 or abs(pt(n) - pt(nxt)) < 11:
                continue
            if abs(pt(prev) - pt(nxt)) > 8 or D["attack"][n["a"]] > 0.38:
                continue
            lo = n["a"]
            end = n["b"]
            if D["conf"][lo:end].mean() < 0.42 and D["ga"][lo:end, pt(n) - 40].mean() < 0.34:
                n["drop"] = True
        seq = [n for n in seq if not n.get("drop")]
    seq = gestures(seq)
    return articulate(seq)


def stats(seq):
    return dict(
        events=len(seq),
        techniques=dict(
            Counter(k for n in seq for k in list(n) if k in ["bend", "vib", "pm", "link"])
        ),
        pitches=dict(Counter(pt(n) for n in seq)),
    )


def conservative(initial, candidate):
    # Compare only phrases with common note boundaries. The agreement test
    # can reject a proposed change, but never invents a note.
    from .diagnose import initialize as init_metrics
    from .diagnose import mask

    init_metrics()

    p0, p1 = map(mask, [initial, candidate])
    cuts = sorted(
        (set(n["a"] for n in initial) & set(n["a"] for n in candidate)) | {0, len(grid) - 1}
    )

    def evidence(p):
        k = (p.round().astype(int) - 40).clip(0, 48)
        i = np.arange(len(k))
        w = (
            0.30 * ev["ms"][i, k]
            + 0.20 * ev["gs"][i, k]
            + 0.12 * ev["ga"][i, k]
            + 0.07 * ev["fund"][i, k]
            + 0.21 * ev["conf"] * np.exp(-(((p - ev["cre"]) / 0.72) ** 2))
            + 0.10 * ev["ha"][i, k]
        )
        return np.where(p == 0, 0, w)

    diff = evidence(p1) - evidence(p0)

    def leaps(block, prev, nxt):
        seq = ([prev] if prev else []) + block + ([nxt] if nxt else [])
        return sum(
            max(0, abs(pt(u) - pt(v)) - 10) for u, v in zip(seq, seq[1:]) if v["a"] - u["b"] <= 1
        )

    output = []
    accept = reject = 0
    for a, b in zip(cuts, cuts[1:]):
        old = [n for n in initial if a <= n["a"] < b]
        new = [n for n in candidate if a <= n["a"] < b]
        keep = old
        if old != new:
            prev = output[-1] if output else None
            nxt = next((n for n in initial if n["a"] >= b), None)
            better = leaps(old, prev, nxt) - leaps(new, prev, nxt)
            gain = diff[frames(a, b)].mean()
            if (
                gain > 0.002
                or (better >= 5 and gain > -0.18 and len(old) >= len(new))
                or (gain > -0.026 and better > 0)
            ):
                keep = new
                accept += 1
            else:
                reject += 1
        output += keep
    for ix, n in enumerate(output):
        if n.get("link") and (
            ix + 1 == len(output)
            or n["b"] != output[ix + 1]["a"]
            or pt(n) == pt(output[ix + 1])
            or output[ix + 1].get("bend")
            or abs(pt(n) - pt(output[ix + 1])) > 7
        ):
            n.pop("link")
    print("phrase corrections", accept, reject)
    write_json("decisions.json", dict(accepted=accept, rejected=reject))
    return output


if __name__ == "__main__":
    initialize()
    st = time.monotonic()
    first = decode(False)
    candidate = decode()
    write_json("candidate.events.json", candidate)
    seq = conservative(first, candidate)
    for f, x in [("initial", first), ("lead", seq)]:
        write_json(f + ".events.json", x)
    print(stats(first), stats(seq))
    write_json(
        "decode_lead.json",
        dict(seconds=round(time.monotonic() - st, 3), before=stats(first), after=stats(seq)),
    )
