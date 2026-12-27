"""Distinguish a repeated late eighth from binary playing or a full triplet."""

import numpy as np

from .refine import read, write


def swing_beats(beats, hits, accents):
    """Require independent guitar and drum attacks on both sides of the middle."""
    beats = np.asarray(beats, float)
    if len(beats) < 9 or not np.all(np.diff(beats) > 0):
        return {}

    def detect(x):
        x = np.asarray(x, float)
        t = np.interp(x[(x >= beats[0]) & (x < beats[-1])], beats, np.arange(len(beats)))
        slots = {}
        for u in t:
            phase = float(u % 1)
            if 0.15 < phase < 0.86:
                slots.setdefault(int(u), []).append(phase)
        return slots

    drum, guitar = detect(hits), detect(accents)
    late = {k: v[0] for k, v in drum.items() if len(v) == 1 and 0.605 <= v[0] <= 0.70}
    if len(late) < 8 or len(late) < 0.6 * len(drum):
        return {}
    center = np.median(list(late.values()))
    stable = {k: v for k, v in late.items() if abs(v - center) <= 0.038}
    both = [
        k for k, v in stable.items() if len(guitar.get(k, ())) == 1 and abs(v - guitar[k][0]) < 0.05
    ]
    if len(stable) < 8 or len(both) < max(4, 0.25 * len(stable)):
        return {}
    return stable


def align(meta, parts, chords, supported):
    """Convert only eligible drum pairs to native triplets, keeping the other parts exact."""
    q = meta["cells_per_quarter"]
    if q not in (4, 8) or any(a % q for a in meta["bar"]) or "divisions" in meta:
        return None
    beats = meta["bar"][-1] // q
    drum = parts["drums"]
    attacks = {n["a"] for n in drum}
    cuts = attacks | {n["b"] for n in drum}
    convert = {}
    for k, phase in supported.items():
        if not 0 <= k < beats:
            continue
        a = k * q
        inside = [t for t in range(a + 1, a + q) if t in cuts]
        if len(inside) != 1 or inside[0] not in attacks or a not in attacks:
            continue
        old = inside[0]
        if abs((old - a) / q - phase) > 0.18:
            continue
        if abs((old - a) / q - phase) <= abs(2 / 3 - phase):
            continue
        convert[old] = k * 24 + 16
    if len(convert) < 4:
        return None
    scale = 24 // q
    divisions = {k: [q] * beats for k in parts}
    for old in convert:
        divisions["drums"][old // q] = 3
    changed = {}
    for name, rows in parts.items():

        def tick(i):
            return convert.get(i, i * scale) if name == "drums" else i * scale

        changed[name] = [dict(n, a=tick(n["a"]), b=tick(n["b"])) for n in rows]
    old = np.asarray(meta["grid"])
    grid = np.interp(np.arange(beats * 24 + 1) / scale, np.arange(len(old)), old)
    new = dict(
        meta,
        cells_per_quarter=24,
        divisions=divisions,
        bar=[i * scale for i in meta["bar"]],
        grid=grid.tolist(),
    )
    return new, changed, {int(t) * scale: v for t, v in chords.items()}, len(convert)


def apply(meta):
    import soundfile as sf

    from .subdivisions import pulses

    q = meta["cells_per_quarter"]
    if q not in (4, 8) or any(i % q for i in meta["bar"]) or "divisions" in meta:
        return dict(reason="mixed subdivisions or fractional pickup")

    def attacks(name):
        y, sr = sf.read(f"stems/{name}.wav", dtype="float32")
        return pulses(y.mean(1), sr)

    supported = swing_beats(meta["grid"][::q], attacks("drums"), attacks("guitar"))
    if not supported:
        return dict(reason="no stable cross-source swing")
    parts = {
        name: read(name + ".events")
        for name in ("initial", "lead", "rhythm", "bass", "keys", "drums")
    }
    result = align(meta, parts, read("chords"), supported)
    details = dict(
        supported=len(supported), offbeat=float(np.median(list(supported.values()))), converted=0
    )
    if result:
        new, rows, chords, details["converted"] = result
        for part, seq in rows.items():
            write(part + ".events", seq)
        write("chords", chords)
        write("grid", new)
    return details
