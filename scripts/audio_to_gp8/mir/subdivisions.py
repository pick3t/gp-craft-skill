"""Estimate attack density and fit a monotone mixture of binary and ternary beats."""

from itertools import combinations

import numpy as np
from scipy.ndimage import median_filter
from scipy.signal import find_peaks


def islands(pitch, confidence, hop_ms=5):
    f, p = np.asarray(pitch), np.asarray(confidence)
    if f.shape != p.shape or f.ndim != 1 or hop_ms <= 0 or not np.isfinite([f, p]).all():
        raise ValueError("invalid pitch track")
    x = np.rint(median_filter(f, 5))
    bounds = np.r_[0, np.flatnonzero(np.diff(x)) + 1, len(f)]
    spans = [
        (j - i) * hop_ms
        for i, j in zip(bounds, bounds[1:])
        if (j - i) * hop_ms >= 35 and p[i:j].mean() > 0.5
    ]
    active = (
        len(spans) >= 24 and np.median(spans) <= 100 and len(spans) * 1000 >= 4 * len(f) * hop_ms
    )
    return dict(
        count=len(spans),
        median_ms=float(np.median(spans)) if spans else None,
        rapid=bool(active),
        minimum_ms=int(np.clip(np.percentile(spans, 10) - hop_ms, 35, 60)) if active else 46,
    )


def pulses(audio, rate):
    """Half-wave spectral flux at reduced rate, local frequency tolerance."""
    from scipy.ndimage import gaussian_filter1d, maximum_filter1d
    from scipy.signal import resample_poly, stft

    sig = resample_poly(audio, 11025, rate)
    if len(sig) < 512:
        return np.array([])
    _, t, z = stft(sig, 11025, nperseg=256, noverlap=228)
    z = abs(z) ** 0.55
    rise = np.maximum(z[:, 4:] - maximum_filter1d(z[:, :-4], 3, axis=0), 0)
    flux = gaussian_filter1d(rise.sum(0), 1)
    peaks = find_peaks(flux, distance=15, prominence=max(1.0e-5, 0.5 * np.percentile(flux, 90)))[0]
    # A positive difference starts when the leading side of a Hann frame
    # reaches the transient. Date it at the energy rise, not the frame start.
    return t[peaks + 4]


def lock(edges, counts, hits):
    """Use a transient only within the local detector's uncertainty."""
    if not len(hits):
        return edges
    d = np.diff(edges) / np.diff(counts)
    result = edges.copy()
    for i, t in enumerate(edges):
        near = hits[np.argmin(abs(hits - t))]
        if abs(near - t) < min(0.045, 0.13 * d[min(i, len(d) - 1)]):
            result[i] = near
    return result if np.all(np.diff(result) / np.diff(counts) > 0.2) else edges


def ternary(times, quarters):
    """Count off-beat attacks explained by thirds or quarters with equal tolerances."""
    t = np.interp(times, quarters, np.arange(len(quarters)))
    phases = t - np.floor(t)
    phases = phases[(phases > 0.125) & (phases < 0.875)]
    if len(phases) < 12:
        return False
    hits = [np.mean(abs(phases - np.round(phases * q) / q) < 0.065) for q in (3, 4)]
    return bool(hits[0] > 0.5 and hits[0] > hits[1] + 0.13)


def fit_attacks(times, quarters, prefer_thirds):
    """DP over adjacent quarter boundaries, with at most six ordered attacks per beat."""
    t = np.interp(times, quarters, np.arange(len(quarters)))
    if len(t) == 0 or np.any(np.diff(t) <= 0):
        return
    paths = {0: (0, None)}
    for k in range(len(quarters) - 1):
        choices = {}
        left, right = np.searchsorted(t, [k + 1 - 0.19, k + 1 + 0.07])
        for i, (score, history) in paths.items():
            for j in range(max(i, left), min(right, i + 6) + 1):
                for div in (1, 2, 3, 4, 6):
                    if j - i > div or (i == j and div > 1):
                        continue
                    slots = np.array(list(combinations(range(div), j - i)), int)
                    delta = abs(slots / div + k - t[i:j])
                    cost = (delta**2 + 3 * np.maximum(delta - 0.125, 0) ** 2).sum(axis=1)
                    if j > i:
                        offset = slots / div + k - t[i:j]
                        if i and history:
                            node = history
                            while node and not node[1]:
                                node = node[0]
                            if node:
                                offset = np.column_stack(
                                    [
                                        np.full(len(slots), node[1][-1] / 24 - t[i - 1]),
                                        offset,
                                    ]
                                )
                        cost += 0.26 * (np.diff(offset, axis=1) ** 2).sum(1)
                    best = cost.argmin()
                    if delta[best].max(initial=0) > 0.245:
                        continue
                    complexity = {1: 0, 2: 0.003, 3: 0.004, 4: 0.009, 6: 0.032}[div]
                    penalty = 0.012 if div > 1 and (div % 3 == 0) != prefer_thirds else 0
                    if history and history[2] in (3, 4) and div > 1 and div != history[2]:
                        penalty += 0.004
                    total = score + cost[best] + complexity + penalty
                    if total < choices.get(j, (np.inf,))[0]:
                        choices[j] = (
                            total,
                            (
                                history,
                                (k * 24 + slots[best] * (24 // div)).tolist(),
                                div,
                            ),
                        )
        paths = choices
        if not paths:
            return
    if len(t) not in paths:
        return
    h = paths[len(t)][1]
    ticks, divs = [], []
    while h is not None:
        h, ids, div = h
        ticks.extend(reversed(ids))
        divs.append(div)
    return ticks[::-1], divs[::-1]


def kit_thirds(rows, hits, quarters, resolution):
    """Retain only corroborated metrical changes. No new drum instruments."""
    result = []
    divisions = [resolution] * (len(quarters) - 1)
    by_beat = {}
    for row in rows:
        by_beat.setdefault(row["a"] // resolution, []).append(row)
    scale = 24 // resolution
    for k, group in by_beat.items():
        a, b = quarters[k : k + 2]
        phases = (hits - a) / (b - a)
        # Demand both internal thirds. Do not turn a single swing offbeat into a triplet.
        triplet = all(np.min(abs(phases - f), initial=1) < 0.065 for f in (1 / 3, 2 / 3))
        binary = any(np.min(abs(phases - f), initial=1) < 0.05 for f in (0.25, 0.5, 0.75))
        if triplet and not binary:
            attacks = {}
            for note in group:
                pos = (note["a"] % resolution) / resolution
                index = round(pos * 3)
                if index == 3 or abs(index / 3 - pos) > 0.125 or index in attacks:
                    break
                attacks[index] = note
            else:
                if 1 in attacks and 2 in attacks:
                    divisions[k] = 3
                    result.extend(
                        dict(n, a=k * 24 + i * 8, b=k * 24 + (i + 1) * 8)
                        for i, n in attacks.items()
                    )
                    continue
        for n in group:
            result.append(dict(n, a=n["a"] * scale, b=min((k + 1) * 24, n["b"] * scale)))
    return result, divisions
