"""Continuous lead candidates and gestures from the isolated guitar only."""

import numpy as np
import scipy.signal as sig
import scipy.ndimage as nd
import soundfile as sf


def mono(p):
    y, r = sf.read(p, dtype="float32")
    if r != 44100:
        raise ValueError("Expected 44100 Hz")
    return sig.resample_poly(y.mean(1), 1, 4)


def flux(y):
    # 5 ms clock, local spectral flux with a one-bin vibrato tolerance.
    t = np.arange(round(len(y) / 11025 * 200))
    y = np.pad(y, 256)
    seq = []
    for chunk in np.array_split(t, 1 + len(t) // 2048):
        ix = np.rint(chunk * 11025 / 200).astype(int)
        st = y[ix[:, None] + np.arange(384) + 64] * np.hanning(384)
        seq.append(abs(np.fft.rfft(st, 512)).astype("float32") ** 0.65)
    x = np.concatenate(seq)
    rises = np.maximum(0, x[3:] - nd.maximum_filter1d(x[:-3], 3, axis=1))
    return np.r_[0, 0, 0, nd.gaussian_filter1d(rises.sum(1) / np.maximum(x[3:].sum(1), 1e-5), 1)]


def islands(track, att, y):
    pitch = nd.median_filter(track["pitch"], size=5)
    conf = track["prob"]
    m = np.rint(pitch)
    # Hysteresis when vibrato crosses a semitone boundary.
    for i in range(1, len(m)):
        if abs(pitch[i] - m[i - 1]) < 0.64:
            m[i] = m[i - 1]
    cuts = np.r_[0, np.flatnonzero(np.diff(m)) + 1, len(pitch)]
    floor = max(0.00055, 0.048 * np.std(y))
    seq = []
    for i, j in zip(cuts, cuts[1:]):
        p = int(m[i])
        if j - i < 8 or not 40 <= p <= 88:
            continue
        q = float(np.mean(conf[i + 1 : j - 1]))
        region = y[round(i * 55.125) : round(j * 55.125)]
        if q < 0.47 or np.std(region) < floor:
            continue
        attack = float(np.max(att[max(0, i - 6) : i + 5], initial=0.0))
        if j - i < 14 and (q < 0.68 or (attack < 0.19 and j - i < 11)):
            continue
        t = i / 200
        if seq:
            last = seq[-1]
            gap = t - last["end"]
            if p == last["p"] and gap < 0.076 and attack < 0.33:
                last["end"] = j / 200
                continue
            if gap < 0.09 and 0 < abs(p - last["p"]) <= 2 and attack < 0.21:
                lo = max(0, round(last["end"] * 200) - 5)
                path = pitch[lo : i + 5]
                if len(path) > 3 and np.max(abs(np.diff(path))) < 0.34:
                    if j - i < 19 or (p > last["p"] and t - last["t"] > 0.09):
                        last["end"] = j / 200
                        continue
        seq.append(dict(p=p, t=t, end=j / 200, src="f0", quality=q, attack=attack))
    return seq
