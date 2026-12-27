"""Choose a coherent pulse train from detections. No absolute BPM or bar count prior."""

import numpy as np


def fit(beats, drums):
    trains = [np.asarray(x, float) for x in (beats, drums) if len(x) >= 5]
    if not trains:
        raise ValueError("insufficient pulses to estimate tempo")
    main = trains[0]
    d = np.median(np.diff(main))
    if d <= 0:
        raise ValueError("beat detections out of order")
    aligned = []
    for x in trains:
        # Use one time origin, including when the two detectors enter at different times.
        i = np.r_[np.rint((x[0] - main[0]) / d), np.rint(np.diff(x) / d)].cumsum()
        aligned.append((i, x))
    idx, times = map(np.concatenate, zip(*aligned))
    m, b = np.polyfit(idx, times, 1)
    for _ in range(4):
        error = times - (idx * m + b)
        keep = abs(error - np.median(error)) <= max(0.08 * d, 2.5 * np.median(abs(error)))
        if keep.sum() < 4 or np.ptp(idx[keep]) < 3:
            break
        m, b = np.polyfit(idx[keep], times[keep], 1)
    if m <= 0 or abs(m / d - 1) > 0.25 or np.median(abs(times - (idx * m + b))) > 0.2 * d:
        # Nonstationary material needs a local grid, no silent fallback to a single tempo.
        raise ValueError("unstable tempo, inspect beat detections before compiling")
    return float(m), float(b)


def boundaries(first, origin, beat, phase, meter, duration, resolution=4):
    """Keep rests before a weak entry if a complete bar would fit in the actual audio."""
    firsttick = np.rint((first - origin) * resolution / beat) / resolution
    firstbar = phase + meter * np.floor((firsttick - phase) / meter)
    pickup = (phase - firsttick) % meter
    # Preserve pre-entry silence only inside the preceding metrical bar.
    if origin + firstbar * beat >= 0:
        firsttick = firstbar
        pickup = 0
    firstfull = firsttick + pickup
    if origin + firsttick * beat < 0 and pickup > 0:
        firsttick += 1 / resolution
        pickup = (firstfull - firsttick) % meter
    # Match the 20 ms detector tolerance of local_bars. Edges are clipped to PCM.
    last = (duration + 0.020 - origin) / beat
    starts = np.arange(firstfull, last + 1.0e-8, meter)
    if pickup > 0:
        starts = np.r_[firsttick, starts]
    if len(starts) < 2:
        raise ValueError("no unambiguous complete bar")
    return starts, float(pickup)


def trim_tail(edges, wave, sr):
    """Discard complete quiet tail bars using AC RMS, ignoring any DC offset."""
    y = np.asarray(wave)
    energy = []
    for a, b in zip(edges, edges[1:]):
        block = y[max(0, round(a * sr)) : round(b * sr)]
        energy.append(np.std(block.astype(float)) if len(block) else 0.0)
    floor = max(10 ** (-65 / 20), np.percentile(energy, 85) * 10 ** (-42 / 20))
    end = len(energy)
    while end > 1 and energy[end - 1] < floor:
        end -= 1
    return end + 1, float(floor)


def local_bars(beats, drums, down, kit_down, first, duration, resolution=4):
    """Find a *corroborated*, non-stationary quarter clock from two detectors.

    Require consecutive downbeats and consistent beat counts in both sources.
    Single dropouts, isolated fills and metrical octave ambiguity abstain.
    Return notated beat positions, sample times, per-bar meters and pickup.
    """
    x, y, a, b = [np.asarray(s, float) for s in (beats, drums, down, kit_down)]
    if any(len(s) < 5 for s in (x, y, a, b)):
        return
    if any(not np.isfinite(s).all() or np.any(np.diff(s) <= 0) for s in (x, y, a, b)):
        raise ValueError("invalid local clock")
    period = np.median(np.diff(x))
    tol = min(0.065, 0.16 * period)

    def nearest(seq, values):
        j = np.searchsorted(seq, values).clip(1, len(seq) - 1)
        return j - (abs(seq[j - 1] - values) < abs(seq[j] - values))

    # Allow a missing downbeat label when both streams preserve its actual beat.
    # Never invent a boundary from tempo alone, or repair sparse detector output.
    if len(b) > len(a):
        a, b, x, y = b, a, y, x
    j = nearest(b, a)
    agrees = abs(a - b[j]) <= tol
    if np.mean(agrees) < 0.82 or np.any(~agrees[1:] & ~agrees[:-1]):
        return
    ix, iy = nearest(x, a), nearest(y, a)
    if max(np.max(abs(x[ix] - a)), np.max(abs(y[iy] - a))) > tol:
        return
    counts = np.diff(ix)
    if not np.all((2 <= counts) & (counts <= 9)):
        return
    edges = (a + np.where(agrees, b[j], y[iy])) / 2
    lengths = np.diff(edges) / counts
    if not np.all((lengths >= 0.24) & (lengths <= 1.5)):
        return
    # Beat counts alone cannot distinguish a dropped pulse from changing meter.
    misses = 0
    for train, index in ((x, ix), (y, iy)):
        for lo, hi, step, count in zip(index, index[1:], lengths, counts):
            intervals = np.diff(train[lo : hi + 1]) / step
            units = np.rint(intervals)
            if (
                not len(units)
                or np.max(abs(intervals - units)) > 0.24
                or np.any((units < 1) | (units > 2))
                or units.sum() != count
            ):
                return
            misses += int(np.sum(units == 2))
    if misses > max(1, 0.05 * sum(counts)):
        return
    if not np.isfinite(first) or not np.isfinite(duration):
        return
    changed = any(
        abs(np.median(lengths[i - 2 : i]) / np.median(lengths[i : i + 2]) - 1) > 0.08
        for i in range(2, len(lengths) - 1)
    )
    repeated = counts[:-1][counts[:-1] == counts[1:]]
    # Binary subdivisions of a stable meter are especially prone to double counting.
    mixed = len(set(repeated)) > 1 and max(repeated) != 2 * min(repeated)
    if not (changed or mixed):
        return
    if edges[0] > first + counts[0] * lengths[0] or edges[-1] > duration:
        return
    pickup = max(0.0, round((edges[0] - first) / lengths[0] * resolution) / resolution)
    pickup = min(pickup, np.floor(edges[0] / lengths[0] * resolution) / resolution)
    if pickup >= counts[0]:
        return
    meters = counts.tolist()
    positions = np.r_[0, counts.cumsum()].astype(float)
    if pickup:
        edges = np.r_[edges[0] - pickup * lengths[0], edges]
        positions = np.r_[-pickup, positions]
        meters.insert(0, meters[0])
    # A detector generally reports the last downbeat but no terminal boundary.
    span = lengths[-1] * counts[-1]
    if duration - edges[-1] > 2.1 * span:
        return
    while edges[-1] + span <= duration + 0.02:
        edges = np.r_[edges, min(duration, edges[-1] + span)]
        positions = np.r_[positions, positions[-1] + counts[-1]]
        meters.append(meters[-1])
    return positions, edges, [f"{m}/4" for m in meters], float(pickup)


def supported_clock(beats, drums, down, kit_down, first, duration):
    """Recover a nonstationary clock only if a reliable span survives in both sources.

    Use mutual downbeat matches with matching *pulse counts*. An isolated short
    measure needs full beat support and a sustained change of pulse afterwards.
    A noisy ending may use one remaining coherent train for a bounded distance.
    """
    x, y, a, b = [np.asarray(s, float) for s in (beats, drums, down, kit_down)]
    if any(len(s) < 6 for s in (x, y, a, b)):
        return
    if any(not np.all(np.isfinite(s)) or np.any(np.diff(s) <= 0) for s in (x, y, a, b)):
        raise ValueError("invalid local clock")
    d = float(np.median(np.diff(y)))
    tol = min(0.06, 0.17 * d)

    def nearest(v, z):
        k = np.searchsorted(v, z).clip(1, len(v) - 1)
        return k - (abs(v[k - 1] - z) < abs(v[k] - z))

    j = nearest(b, a)
    ok = (abs(a - b[j]) <= tol) & (nearest(a, b[j]) == np.arange(len(a)))
    anchors = (a[ok] + b[j[ok]]) / 2
    if len(anchors) < 6 or anchors[0] < 0 or abs(first - anchors[0]) > d * 0.45:
        return
    ix, iy = nearest(x, anchors), nearest(y, anchors)
    valid = (abs(x[ix] - anchors) <= tol) & (abs(y[iy] - anchors) <= tol)
    counts = np.diff(ix)
    spans = np.diff(anchors)
    trusted = valid[:-1] & valid[1:] & (counts == np.diff(iy)) & (counts >= 2) & (counts <= 9)
    for i in np.flatnonzero(trusted):
        step = spans[i] / counts[i]
        for train, ids in ((x, ix), (y, iy)):
            intervals = np.diff(train[ids[i] : ids[i + 1] + 1])
            if not 0.21 <= step <= 1.5 or np.max(abs(intervals / step - 1)) > 0.28:
                trusted[i] = False
    n = next((i for i, z in enumerate(trusted) if not z), len(trusted))
    if n < 5 or spans[:n].sum() < 0.6 * (duration - first):
        return
    meters = counts[:n].tolist()
    steps = spans[:n] / counts[:n]
    for i in range(1, n - 1):
        if meters[i - 1] == meters[i + 1] != meters[i]:
            if i < 2 or i + 2 >= n:
                return
            before, after = np.median(steps[i - 2 : i]), np.median(steps[i + 1 : i + 3])
            if abs(after / before - 1) < 0.1 or abs(steps[i] / after - 1) > 0.15:
                return
    edges = anchors[: n + 1].tolist()
    meter = meters[-1]
    period = np.median(steps[-4:])
    # Extrapolation is bounded. Never carry a short or incomplete terminal pulse
    # through an extended passage which the detectors cannot follow.
    k = int(iy[n])
    while k + meter < len(y):
        u = y[k : k + meter + 1]
        dt = (u[-1] - edges[-1]) / meter
        if (
            not 0.21 <= dt <= 1.5
            or abs(dt / period - 1) > 0.22
            or np.max(abs(np.diff(u) / dt - 1)) > 0.32
        ):
            break
        if u[-1] > duration:
            break
        edges.append(float(u[-1]))
        meters.append(meter)
        k += meter
        period = 0.65 * period + 0.35 * dt
    span = period * meter
    if edges[-1] > duration or duration - edges[-1] > 4 * span:
        return
    while duration - edges[-1] >= 0.95 * span:
        edges.append(min(duration, edges[-1] + span))
        meters.append(meter)
    return (
        np.r_[0, np.cumsum(meters)],
        np.asarray(edges),
        [f"{m}/4" for m in meters],
        0.0,
    )


def fade_extension(edges, wave, sr, end, floor):
    """Extend a measured fade only over tonal, changing bars above the local noise.

    Return the edge count and per-bar evidence. A stationary hum, DC and silence
    must not manufacture extra measures. No evidence is propagated across a gap.
    """
    if end >= len(edges) or end < 5:
        return end, []
    y = np.asarray(wave)
    edges = np.clip(np.rint(np.asarray(edges) * sr).astype(int), 0, len(y))

    def section(k):
        return y[edges[k] : edges[k + 1]]

    levels = np.array([np.std(section(k)) for k in range(end - 5, end - 1)])
    if (
        np.any(levels <= 0)
        or levels[-1] > 0.45 * levels[0]
        or np.any(levels[1:] > 1.2 * levels[:-1])
    ):
        return end, []
    width = int(0.10 * sr)
    tail = y[edges[-1] :]
    noise = np.std(tail) if len(tail) >= width else 0
    minimum = max(0.12 * floor, 10 ** (-78 / 20), min(0.6 * floor, 2.5 * noise))
    log = []
    while end < len(edges):
        x = section(end - 1)
        if len(x) < 5 * width:
            break
        frames = x[: len(x) // width * width].reshape(-1, width).astype(float)
        z = (frames - frames.mean(1, keepdims=True)) * np.hanning(width)
        mag = abs(np.fft.rfft(z, axis=1))[:, 7:180] ** 2
        tonal = mag.max(1) / mag.sum(1).clip(1e-14)
        peaks = mag.argmax(1)
        ok = (tonal > 0.35) & (np.std(frames, axis=1) > minimum)
        # Require independent pitch movement and at least two neighboring tonal pairs.
        pairs = ok[1:] & ok[:-1] & (abs(np.diff(peaks)) <= 1)
        distinct = np.ptp(peaks[ok]) if ok.any() else 0
        accept = ok.mean() >= 0.4 and pairs.sum() >= 2 and distinct >= 3
        log.append(
            dict(
                bar=end,
                active=float(ok.mean()),
                stable_pairs=int(pairs.sum()),
                range_bins=int(distinct),
                minimum=float(minimum),
                accepted=bool(accept),
            )
        )
        if not accept:
            break
        end += 1
    return end, log
