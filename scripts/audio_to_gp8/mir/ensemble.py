"""Attack, drum timbre and bass decoding on a pulse-relative rational grid."""

import time
from collections import Counter

import numpy as np
import scipy.ndimage as ndi
import scipy.signal as ss
import soundfile as sf

from ..common import read_json, write_json
from .features import bp, record


def initialize():
    global G, grid, bars
    G = read_json("grid.json")
    grid = np.array(G["grid"])
    bars = G["bar"]


def amplitude(y):
    return np.sqrt(ndi.uniform_filter1d(y.astype(float) ** 2, 1801)[::441].clip(1e-15))


def drum_features():
    i = np.rint(grid[:-1] * 44100).astype(int)
    y, r = sf.read("stems/drums.wav", dtype="float32")
    padded = np.pad(y, ((600, 4300), (0, 0)))
    x = np.stack([padded[j : j + 4900] for j in i])
    mag = np.linalg.norm(np.fft.rfft(x, axis=1), axis=2)
    e = np.linalg.norm(mag, axis=1)
    hi = ss.sosfilt(ss.butter(4, 7000, btype="high", output="sos", fs=r), y, axis=0)
    padded = np.pad(hi, ((600, 4300), (0, 0)))
    z = np.stack([padded[j : j + 4900] for j in i])
    stereo = np.stack(
        [np.linalg.norm(z[:, :, 0], axis=1), np.linalg.norm(z[:, :, 1], axis=1)], axis=1
    )

    def band(a, b):
        return np.linalg.norm(mag[:, a:b], axis=1)

    env = ndi.percentile_filter(e, 90, size=39)
    f = np.stack(
        [
            band(3, 11),
            band(11, 17),
            band(17, 26),
            band(26, 42),
            band(42, 92),
            band(140, 300),
            band(410, 900),
            band(900, 1300),
            band(1300, 1950),
        ],
        1,
    )
    f = 20 * np.log10(np.maximum(f, 1e-9) / env[:, None].clip(1.9))
    f = np.c_[
        f,
        20 * np.log10((stereo[:, 0] + 1e-8) / (stereo[:, 1] + 1e-8)),
        (mag[:, 3:24].argmax(1) + 3) * 9,
        20
        * np.log10(
            (np.linalg.norm(z[:, 2900:], axis=(1, 2)) + 0.00001)
            / (np.linalg.norm(z[:, :2300], axis=(1, 2)) + 0.00001)
        ),
    ]
    return f, e, env


def drums():
    f, e, env = drum_features()
    notes = []
    cym = -9
    for j, (lo, lm, md, sm, sn, h, c1, c2, c3, pan, peak, dec) in enumerate(f):
        if e[j] < 0.1 or env[j] < 0.25:
            continue
        hits = []
        if lo > -13 and (peak <= 99 or lo >= lm - 4) and (j % 2 == 0 or lo > -10):
            hits.append(36)
        if sn > -10 and sm > -13 and h > -19:
            hits.append(38)
        elif (
            max(lm, md) > -10.8
            and ((peak >= 108 and lm - lo > 2.5) or peak >= 153)
            and (
                j % 2 == 0
                or max(lm, md) > max(f[max(0, j - 1), 1:3]) + 1
                or h > f[max(0, j - 1), 5] + 3
            )
        ):
            hits.append(50 if peak >= 180 else (47 if peak >= 132 else 43))
        elif sn > -16 and sm > -19 and h > -22 and j % 2 == 0 and f[max(0, j - 1), 4] < sn - 3:
            hits.append(38)
        bright = max(c2, c3)
        if (j % 2 == 0 or c2 > -11) and bright > -23.0 and j > cym:
            if (
                c1 > -13.1
                and c2 > -16
                and dec > -5.0
                and (38 not in hits or c1 > -10)
                and f[min(j + 1, len(f) - 1), 6] > -20
            ):
                hits.append(49 if pan > -2.8 else 57)
                cym = j + 1
            elif (
                38 not in hits
                and c1 > -17
                and dec > -5
                and pan < -1.5
                and c2 > f[max(0, j - 1), 7] + 2.4
            ):
                hits.append(46)
                cym = j + 1
            elif (
                c3 > -21
                and (pan < -1.2 or c3 > c1 - 0.7)
                and (j % 2 == 0)
                and (c3 > f[max(0, j - 1), 8] + 2 or 38 in hits)
            ):
                hits.append(51 if pan > 1.3 else 42)
        if hits:
            notes.append(
                dict(
                    a=j,
                    b=j + 1,
                    p=hits,
                    vel=round(np.clip(94 + 12 * np.log2(e[j] / max(env[j], 0.1)), 58, 111)),
                )
            )
    for k, n in enumerate(notes):
        i = n["a"]
        n["b"] = min(i + (2 if i % 2 else 4), notes[k + 1]["a"] if k + 1 < len(notes) else len(f))
    return notes


def bass():
    if not read_json("inventory.json")["roles"]["bass"]["use"]:
        return []
    data = np.load("f0_bass.npz")
    p = data["pitch"]
    conf = data["prob"]
    x, r = sf.read("stems/bass.wav", dtype="float32")
    y = x.mean(1)
    v = amplitude(y)
    vref = ndi.percentile_filter(v, 92, size=345)
    hi = amplitude(ss.sosfilt(ss.butter(3, 650, "high", fs=r, output="sos"), y))
    act, on, _ = bp("bass", np.arange(len(v)) * 0.01)
    notes = []
    for j in range(0, len(grid) - 2, 2):
        k = round(grid[j] * 100)
        # Avoid assigning pitches to the terminal release of a plucked string.
        if k + 17 > len(v):
            continue
        ix = slice(2 * k + 8, 2 * k + 33)
        tones = p[ix]
        weights = conf[ix] ** 2
        pitches = np.arange(23, 52)
        evidence = (np.exp(-(((pitches[:, None] - tones) / 0.48) ** 2)) * weights).mean(1)
        basic = act[k + 3 : k + 17, pitches - 21].mean(0)
        midi = int(pitches[np.argmax(evidence + 0.21 * basic)])
        ratio = v[k + 3 : k + 17].mean() / max(vref[k], 0.0004)
        attack = np.max(v[k + 1 : k + 10]) / max(0.00003, np.min(v[max(0, k - 5) : k + 1]))
        pick = hi[max(0, k - 2) : k + 6].max() / max(
            0.00002, np.median(hi[max(0, k - 10) : max(1, k - 4)])
        )
        strength = on[max(0, k - 4) : k + 7, midi - 21].max()
        if (
            v[k + 3 : k + 15].mean() < 0.00039
            or ratio < 0.145
            or (evidence.max() < 0.24 and basic.max() < 0.35)
        ):
            continue
        if midi > 46 and basic.max() < 0.53:
            continue
        if notes and notes[-1]["b"] == j:
            prev = notes[-1]
            if (
                abs(prev["p"][0] - midi) <= 1
                and (attack < 1.68 and pick < 2.4 and (strength < 0.52 or j % 4 != 2 or pick < 1.4))
                and (prev["p"][0] == midi or ratio < 0.56 or evidence.max() < 0.4)
            ):
                prev["b"] += 2
                continue
            if ratio < 0.44 and attack < 1.22 and pick < 1.9 and strength < 0.46:
                if ratio > 0.29:
                    prev["b"] += 2
                continue
        if ratio < 0.32 and attack < 1.12 and pick < 1.8:
            continue
        notes.append(
            dict(
                a=j,
                b=j + 2,
                p=[midi],
                vel=round(np.clip(80 + 13 * np.log2(ratio + 0.4), 51, 103)),
            )
        )
    return notes


if __name__ == "__main__":
    initialize()
    for name, fn in [("drums", drums), ("bass", bass)]:
        start = time.monotonic()
        notes = fn()
        write_json(name + ".events.json", notes)
        record(
            "decode_" + name,
            start,
            attacks=len(notes),
            histogram=dict(Counter(q for n in notes for q in n["p"])),
        )
