"""Multi-resolution lead F0 fusion and independent harmony evidence."""

import time

import numpy as np
import scipy.ndimage as ndi

from .features import bp, record


def norm(a):
    return a / np.maximum(1e-7, a.max(1)[:, None])


def smooth(x, n=1):
    return ndi.gaussian_filter1d(x, n, axis=0)


def get(src):
    return dict(np.load("features_" + src + ".npz"))


def crepe(src):
    f = np.load("f0_" + src + ".npz")
    return f["pitch"][::2], f["prob"][::2]


def decode():
    st = time.monotonic()
    g, m, h = [get(n) for n in ("guitar", "mix", "other")]
    t = g["time"]
    notes = np.arange(40, 89)
    P = 39 + np.arange(g["sal"].shape[1]) / 6
    pitch, conf = crepe("guitar")
    pitch, conf = pitch[: len(t)], conf[: len(t)]
    mn, mo, mc = bp("mix", t)
    gn, go, gc = bp("guitar", t)
    hn, ho, hc = bp("other", t)

    def expand(a):
        return a[:, np.rint((P - 21) * 3).astype(int).clip(0, 263)]

    def fund(src):
        return np.sqrt(norm(src["fund"]))

    def rel(src):
        return 0.74 * norm(src["sal"]) + 0.16 * norm(src["short"]) + 0.10 * norm(src["long"])

    G, M, H = map(rel, (g, m, h))
    cre = np.exp(-(((P[None] - pitch[:, None]) / 0.55) ** 2)) * conf[:, None]
    fil = lambda a: ndi.maximum_filter1d(a, 5, axis=1)[:, 6:295:6]
    sn = gn[:, notes - 21]
    hot = hn[:, notes - 21]
    # Track each fundamental at 1/6 semitone, but use some tolerance for bends.
    spec = (
        0.42 * G
        + 0.16 * M
        + 0.10 * fund(g)
        + 0.05 * fund(m)
        + 0.27 * cre
        + 0.07 * expand(gc)
        + 0.03 * expand(mc)
    )
    base = fil(spec) + 0.18 * sn + 0.036 * mn[:, notes - 21]
    # Downweight subharmonics from reverberant, or very low-energy, frames.
    base -= np.clip((54 - notes) * 0.007, 0, 0.08)[None]
    base += 0.04 * fil(norm(g["odd"]))
    f = g["flux"]
    att = 0.22 * f[:, 0] + 0.36 * f[:, 2] + 0.42 * f[:, 4]
    relmag = g["rms"] / (ndi.maximum_filter1d(g["rms"], 151) + 1e-8)
    # Viterbi with attack-dependent jumps. A glide is decoded frame by frame first.
    delta = abs(notes[:, None] - notes)
    jump = np.where(
        delta == 1,
        0.42,
        np.where(delta == 2, 0.68, 1.18 + np.minimum(delta, 12) * 0.067),
    )
    jump[delta == 0] = 0
    jump[delta >= 11] += 0.7
    prior = np.zeros(len(notes))
    back = []
    for i, row in enumerate(base):
        tr = prior[:, None] - jump * (1.1 - min(0.72, att[i] * 1.35))
        back.append(tr.argmax(0))
        prior = tr.max(0) + row
    path = [prior.argmax()]
    for choice in back[:0:-1]:
        path.append(choice[path[-1]])
    path = np.array(path[::-1])
    midi = notes[path]
    ix = np.arange(len(path))
    near = (midi[:, None] - 39) * 6 + np.arange(-4, 5)
    peak = near[ix, spec[ix[:, None], near].argmax(1)]
    f0 = P[peak]
    trust = (abs(pitch - f0) < 0.65) * conf**2
    f0 = f0 * (1 - trust) + pitch * trust
    # Keep the harmonically supported alternatives for diagnostics and counterpoint.
    np.savez(
        "evidence.npz",
        time=t,
        f0=f0,
        cre=pitch,
        conf=conf,
        path=midi,
        score=base,
        att=att,
        ga=gn[:, notes - 21],
        go=go[:, notes - 21],
        gc=fil(expand(gc)),
        ma=mn[:, notes - 21],
        ha=hot,
        ho=ho[:, notes - 21],
        hs=fil(H),
        gs=fil(G),
        ms=fil(M),
        fund=fil(fund(g)),
        otherfund=fil(fund(h)),
        rms=g["rms"],
        hvol=h["rms"],
        flux=f,
        rel=relmag,
    )
    record("fusion", st)


if __name__ == "__main__":
    decode()
