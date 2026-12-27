"""Meter evidence for the guitar lattice. Never changes the percussion plan."""

import numpy as np
from .subdivisions import pulses, islands, fit_attacks


def phase_votes(times, beats):
    return np.interp(times, beats, np.arange(len(beats)))


def evidence(phases, n):
    """Compare equal-width bands around binary and ternary offbeats."""
    z = phases[(phases % 1 > 0.125) & (phases % 1 < 0.875)]

    def votes(t, minimum, coverage, threshold, margin):
        if len(t) < minimum:
            return False
        thirds, straight = [abs(t - np.round(t * d) / d) < 0.06 for d in (3, 4)]
        return bool(
            thirds.mean() >= threshold
            and thirds.mean() - straight.mean() > margin
            and len(np.unique(t[thirds].astype(int))) >= coverage
        )

    whole = votes(z, 12, min(n, 8), 0.55, 0.16)
    mask = np.full(n, whole, bool)
    if not whole:
        for i in range(0, max(1, n - 11), 4):
            t = z[(z >= i) & (z < i + 16)]
            if votes(t, 10, 7, 0.65, 0.26):
                # Limit shoulders to beats with offbeat support.
                third = t[abs(t - np.round(t * 3) / 3) < 0.06]
                mask[int(third.min()) : int(third.max()) + 1] = True
    # Repeated complete sextuplets contain straight midpoints too. Require
    # both flanks and a third in the same beat, across a sustained phrase.
    if not whole:

        def at(phase):
            return set(z[abs(z % 1 - phase) < 0.036].astype(int))

        complete = sorted(at(1 / 6) & at(5 / 6) & (at(1 / 3) | at(2 / 3)))
        for first, last in zip(complete, complete[4:]):
            if last - first < 8:
                mask[first : last + 1] = True
    return whole, mask


def detect(beats, drums, guitar):
    a, m = evidence(phase_votes(drums, beats), len(beats) - 1)
    b, n = evidence(phase_votes(guitar, beats), len(beats) - 1)
    return a or b, m | n


def local_divisions(phase, enabled, divs):
    """Do not force straight or empty beats into a triplet group."""
    result = list(divs)
    for k in np.flatnonzero(enabled):
        t = phase[(phase > k + 0.074) & (phase < k + 0.926)] - k
        if not len(t):
            continue

        def cost(d):
            return np.sum(np.minimum(0.14, abs(t - np.round(t * d) / d)) ** 2)

        # Three slots explain ordinary triplets. Six require a finer attack.
        d = min((3, 6), key=lambda a: cost(a) + (0.005 if a == 6 else 0))
        if cost(d) + 0.001 < min(cost(4), cost(8) + 0.008):
            result[k] = d
    return result


def dense_observations(beats, audio, sr, e):
    """Obtain monotone acoustic anchors before any melody path is chosen."""
    from .rapid import ridge, segments, glides, ornaments, onset_times

    path, flux = ridge(audio, sr, e)
    candidates = [
        x for x in segments(path, flux, e) if beats[0] <= x["start"] * 0.01 < beats[-1] - 0.03
    ]
    dips = glides(candidates, audio, sr, flux)
    candidates = ornaments(candidates, path, flux, e, dips)
    times = onset_times(candidates, flux, e)
    fit = fit_attacks(times, beats, True)
    if fit is None:
        return
    ticks, divs = fit
    if sum(d % 3 == 0 for d in divs) < max(2, 0.1 * len(divs)):
        return
    divs = [4 if d <= 2 else d for d in divs]
    ids = np.array(
        [k * 24 + j * 24 // d for k, d in enumerate(divs) for j in range(d)] + [24 * len(divs)]
    )
    sec = np.interp(ids / 24, np.arange(len(beats)), beats)
    pos = np.searchsorted(ids, ticks)
    if not np.array_equal(ids[pos], ticks):
        raise ValueError("Inexact attack lattice")
    anchors = []
    for a, b, n in zip(pos, np.r_[pos[1:], len(ids) - 1], candidates):
        end = n["stop"] * 0.01
        if sec[a] < end < sec[b] - 0.1 and not n.get("link"):
            b = min(b, max(a + 1, int(np.argmin(abs(sec - end)))))
        anchors.append(
            dict(
                a=int(a),
                b=int(b),
                p=n["p"][0],
                quality=1.2,
                att=float(flux[n["start"]]),
                **{v: n[v] for v in ("bend", "whammy", "link") if v in n},
            )
        )
    return divs, anchors


def compound_plan(beats, track, phase, mask, divs, stats):
    """Detect compound phrases independently of the rapid-run density gate."""
    import soundfile as sf

    drums, sr = sf.read("stems/drums.wav", dtype="float32")
    guitar, rate = sf.read("stems/guitar.wav", dtype="float32")
    whole, selected = detect(beats, pulses(drums.mean(1), sr), pulses(guitar.mean(1), rate))
    stats.update(compound_global=whole, compound_support=int(selected.sum()))
    if whole and islands(track["pitch"], track["prob"])["rapid"]:
        result = dense_observations(beats, guitar.mean(1), rate, dict(np.load("evidence.npz")))
        if result:
            divs, anchors = result
            stats.update(compound_anchors=len(anchors))
            return np.ones(len(mask), bool), divs, anchors
    # Preserve a continuously supported fast swing pulse over isolated local votes.
    if not whole and stats["sustained"]:
        return mask, divs, None
    revised = local_divisions(phase, selected, divs)
    return mask, revised, None
