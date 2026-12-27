"""Choose phrase-level subdivision from recorded attack evidence on the detected beat grid."""

import numpy as np
from scipy.ndimage import binary_dilation
from .contours import islands, mono, flux


def proposals(folder):
    audio = mono(folder / "stems/guitar.wav")
    attacks = flux(audio)
    track = dict(np.load(folder / "f0_guitar.npz"))
    raw = islands(track, attacks, audio)
    # Native Basic Pitch windows are at a lower rate than CREPE. Let polyphonic
    # support break ties within one F0 island, never let it generate an extra pitch.
    with np.load(folder / "bp_guitar/activations.npz") as z:
        notes = z["note"]
    times = np.load(folder / "bp_guitar/time.npy")
    if len(times) != len(notes):
        raise ValueError("Basic Pitch clock mismatch")
    for n in raw:
        i, j = np.searchsorted(times, [n["t"] - 0.015, n["end"] + 0.015])
        bp = float(notes[i:j, n["p"] - 21].max(initial=0.0))
        n.update(bp=bp, quality=n["quality"] + 0.39 + 0.10 * bp)
    keep = {}
    for n in sorted(raw, key=lambda n: -n["quality"]):
        prev = keep.setdefault(n["p"], [])
        if not any(abs(x["t"] - n["t"]) < 0.066 for x in prev):
            prev.append(n)
    return sorted([n for seq in keep.values() for n in seq], key=lambda n: n["t"]), track, attacks


def statistics(rows, beats):
    q = np.interp([n["t"] for n in rows], beats, np.arange(len(beats)))
    phase = (q * 2) % 1
    late = abs(phase - 2 / 3) < 0.093
    middle = abs(phase - 0.5) < 0.093
    short = np.array([n["end"] - n["t"] <= 0.115 for n in rows], bool)
    corroborated = np.array([n["bp"] >= 0.15 or n["attack"] >= 0.22 for n in rows], bool)
    bins = np.arange(len(beats))

    def counts(m):
        return np.histogram(q[m], bins=bins)[0]

    vals = np.stack(
        [counts(x) for x in (np.ones(len(q), bool), short, late, middle, corroborated)], axis=1
    )
    return q, vals


def phrase_mask(rows, beats, bars):
    """Use local 16-quarter windows and a one-bar shoulder for contiguous runs."""
    phase, z = statistics(rows, beats)
    count, short, late, middle, support = map(int, z.sum(axis=0))
    seconds = float(beats[-1] - beats[0])
    swing = late >= 24 and late > 1.32 * middle
    sustained = swing and count >= 4 * seconds and short >= 0.40 * count and count >= 2 * len(z)
    decisions = []
    for a, b in zip(bars, bars[1:]):
        mid = (a + b) // 2
        l = max(0, mid - 8)
        h = min(len(z), mid + 8)
        n, r, u, v, s = map(int, z[l:h].sum(axis=0))
        span = beats[h] - beats[l]
        # Distinguish straight rapid picking from delayed sixteenths. Do not
        # treat a handful of arpeggio or vibrato crossings as a sustained run.
        rapid = n >= 2 * (h - l) and n >= 6 * span and r >= 0.55 * n
        shuffle = u >= 6 and u > 1.5 * v and r >= 0.4 * n and n >= 4 * span and n >= 2 * (h - l)
        continuity = sustained and n >= 1.5 * (h - l) and (u > v or r >= 0.40 * n)
        active = bool((rapid or shuffle or continuity) and n >= 16 and s >= max(2, 0.10 * n))
        decisions.append(
            dict(
                a=int(a),
                b=int(b),
                attacks=n,
                short=r,
                late=u,
                middle=v,
                supported=s,
                trigger=active,
                straight=bool(rapid),
                swing=bool(shuffle or continuity),
            )
        )
    mask = np.zeros(len(z), bool)
    selected = binary_dilation([s["trigger"] for s in decisions], iterations=1)
    for enabled, block in zip(selected, decisions):
        a, b = block["a"], block["b"]
        # Keep quiet bars, including long held gestures, on the native clock.
        n, s, u, v, support_here = z[a:b].sum(axis=0)
        use = bool(enabled and n >= b - a and (s >= 2 or u >= 2 or n >= 2 * (b - a)))
        block["selected"] = use
        mask[a:b] = use
    return (
        mask,
        phase,
        dict(
            attacks=count,
            short=short,
            late=late,
            middle=middle,
            supported=support,
            prefer_swing=bool(swing),
            sustained=bool(sustained),
            active_quarters=int(mask.sum()),
            total_quarters=len(z),
            windows=decisions,
        ),
    )


def divisions(phase, mask, base, swing, chords):
    """Exact 1/24-quarter representation. Preserve chord positions on every beat."""
    result = []
    offsets = {}
    for tick in chords:
        k, r = divmod(int(tick), base)
        offsets.setdefault(k, []).append(r)
    for k, on in enumerate(mask):
        if not on:
            result.append(base)
            continue
        rel = phase[(phase > k + 0.075) & (phase < k + 0.925)] - k
        prior = {4: 0.005, 6: 0.0, 8: 0.016} if swing else {4: 0.0, 6: 0.014, 8: 0.011}

        def cost(d):
            err = np.abs(np.round(rel * d) / d - rel)
            return np.sum(np.minimum(err, 0.14) ** 2) + prior[d]

        allowed = [d for d in (4, 6, 8) if all(r * d % base == 0 for r in offsets.get(k, []))]
        result.append(min(allowed, key=cost))
    return result
