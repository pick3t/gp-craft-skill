"""Exact duration splits and tonal spelling for the standard-library compiler."""

import math


def split_segments(a, b, divisions, q=24):
    """Represent exact subdivisions, including imported 5:4 and 6:4 groups."""
    while a < b:
        d = divisions[a // q]
        if d not in (1, 2, 3, 4, 5, 6, 8) or q % d:
            raise ValueError("incompatible subdivision")
        end = min(b, (a // q + 1) * q)
        unit = q // d
        if a % unit or end % unit:
            raise ValueError("off lattice")
        if end - a == q:
            yield a, end, 4, 1
            a = end
            continue
        count = (end - a) // unit
        size = next(i for i in (4, 3, 2, 1) if i <= count and (i != 3 or d != 5))
        ratio = 3 if d in (3, 6) else 5 if d == 5 else 1
        written = size * 4 / d * (ratio / (ratio - 1) if ratio != 1 else 1)
        yield a, a + size * unit, written, ratio
        a += size * unit


def between_peaks(note, divisions, q):
    """A note segment can encode only one bend crest. Split at a usable interior grid point."""
    curve = note["bend"]
    peaks = [t for j, (t, v) in enumerate(curve[1:-1], 1) if curve[j - 1][1] < v >= curve[j + 1][1]]
    for l, r in zip(peaks, peaks[1:]):
        t = note["a"] + (note["b"] - note["a"]) * (l + r) / 200
        index = int(t // q)
        if divisions[index] == 1 and abs(t / q - round(t / q)) > 0.18:
            divisions[index] = 2
        step = q // divisions[index]
        yield round(t / step) * step


def signature(parts):
    """Estimate key by profile correlation. Neutral accidentals when inconclusive."""
    hist = [0.0] * 12
    for k in ("lead", "bass", "keys", "rhythm"):
        for note in parts.get(k, []):
            for m in note["p"]:
                hist[m % 12] += math.sqrt(note["b"] - note["a"]) / len(note["p"])

    def center(x):
        d = [v - sum(x) / len(x) for v in x]
        length = math.sqrt(sum(v * v for v in d))
        return [v / length for v in d] if length else []

    hist = center(hist)
    if not hist:
        return 0, "Major"
    ranked = []
    for mode, profile, relative in [
        (
            "Major",
            [6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88],
            0,
        ),
        (
            "Minor",
            [6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17],
            3,
        ),
    ]:
        for tonic in range(12):
            n = ((tonic + relative) * 7 + 6) % 12 - 6
            ranked.append(
                (
                    sum(a * b for a, b in zip(hist, center(profile[-tonic:] + profile[:-tonic]))),
                    n,
                    mode,
                )
            )
    strength, n, mode = max(ranked)
    return (int(n), mode) if strength >= 0.4 else (0, "Major")
