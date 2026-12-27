"""Compare duple pulse levels on the detector's half-beat lattice.

Keep the detector when there is too little kit activity or the alternatives
do not agree with either pitched changes or the kick accent cycle.
"""

import numpy as np
from scipy import signal


def compare(kick, snare, changes, meter=4):
    """Input index zero is a putative downbeat. Scores never use absolute tempo."""
    k, s, h = [np.asarray(x, float) for x in (kick, snare, changes)]
    if not (len(k) == len(s) == len(h)) or not np.isfinite([k, s, h]).all():
        raise ValueError("inconsistent pulse observations")
    if min(k.min(initial=0), s.min(initial=0), h.min(initial=0)) < 0:
        raise ValueError("negative pulse strength")
    result = dict(factor=1.0, offset=0, decision="insufficient", alternatives=[])
    if meter != 4 or len(s) < 64 or np.sum(s) < 6 or np.sum(k) < 4:
        return result
    idx = np.arange(len(k))

    def share(x, mask):
        return float(x[mask].sum() / max(x.sum(), 1e-8))

    for factor, step in [(1.0, 2), (0.5, 4), (2.0, 1)]:
        # Preserve the observed bar phase. At half tempo two bars are pooled.
        for offset in range(0, 4 * step, 8):
            slots = (idx - offset) % (4 * step)
            back = (slots == step) | (slots == 3 * step)
            first = slots == 0
            strong = slots % (2 * step) == 0
            purity = share(s, back)
            coverage = float(np.mean(s[back]))
            kfit = share(k, strong) - share(k, back)
            harmonic = share(h, first) - share(h, slots == 2 * step)
            accent = share(k, first) - share(k, slots == 2 * step)
            score = 0.44 * purity + 0.25 * coverage + 0.17 * kfit + 0.08 * harmonic + 0.06 * accent
            result["alternatives"].append(
                dict(
                    factor=factor,
                    offset=offset,
                    score=score,
                    snare_purity=purity,
                    snare_coverage=coverage,
                    kick_contrast=kfit,
                    bar_kick=accent,
                    bar_change=harmonic,
                    changes_per_bar=float(h.mean() * 4 * step),
                )
            )
    base = result["alternatives"][0]
    best = max(result["alternatives"], key=lambda x: x["score"])
    result["margin"] = best["score"] - base["score"]
    result["decision"] = "retain"
    if best["factor"] == 1:
        return result
    # Half-time drumming alone is ambiguous. Require a separate bar-level cue.
    confirmed = best["bar_change"] > 0.04 or best["bar_kick"] > 0.12
    if (
        result["margin"] > 0.16
        and best["snare_purity"] > 0.55
        and best["snare_coverage"] > 0.28
        and best["kick_contrast"] > 0.10
        and confirmed
    ):
        result.update(factor=best["factor"], offset=best["offset"], decision="change")
    else:
        result["decision"] = "ambiguous"
    return result


def observations(drums, pitched, rate, origin, beat):
    """Band-limited transients and cosine distance between adjacent chroma vectors."""
    times = np.arange(origin, min(len(drums), len(pitched)) / rate - beat / 2, beat / 2)
    times = times[times >= 0]
    if len(times) < 2:
        return [np.zeros(0)] * 3

    def spectrum(x, lead, width, fft):
        x = signal.resample_poly(x, 1, 4)
        n = round(width * rate / 4)
        ii = np.rint((times + lead) * rate / 4).astype(int)[:, None] + np.arange(n)
        y = x[ii.clip(0, len(x) - 1)] * np.hanning(n)
        return abs(np.fft.rfft(y, n=fft, axis=1)), np.fft.rfftfreq(fft, 4 / rate)

    width = min(0.15, 0.42 * beat)
    spec, f = spectrum(drums, -0.023, width, 2048)
    prior, _ = spectrum(drums, -width - 0.023, width, 2048)

    def band(lo, hi):
        ix = (f >= lo) & (f < hi)
        v = np.maximum(
            0,
            np.linalg.norm(spec[:, ix], axis=1) - 0.65 * np.linalg.norm(prior[:, ix], axis=1),
        )
        return np.clip(v / max(1e-6, np.percentile(v, 94)), 0, 1)

    kick = band(36, 108)
    snare = (band(185, 360) * band(360, 1050) * band(1300, 4100)) ** (1 / 3)
    kick = np.clip((kick - 0.28) / 0.72, 0, 1)
    snare = np.clip((snare - 0.4) / 0.60, 0, 1)
    x, f = spectrum(pitched, 0.013, min(0.30, 0.44 * beat), 4096)
    ix = (f > 50) & (f < 1200)
    pc = np.rint(69 + 12 * np.log2(f[ix] / 440)).astype(int) % 12
    chroma = np.sqrt(
        np.stack([np.sum(x[:, ix][:, pc == i] ** 2, axis=1) for i in range(12)], axis=1)
    )
    chroma /= np.maximum(np.linalg.norm(chroma, axis=1, keepdims=True), 1e-6)
    novelty = np.r_[0.0, np.clip(1 - (chroma[:-1] * chroma[1:]).sum(1), 0, 1)]
    return kick, snare, novelty


def infer(drums, pitched, rate, origin, beat, meter):
    # Shift by complete pairs of detector bars without changing either possible parity.
    origin = origin % (8 * beat)
    k, s, h = observations(drums, pitched, rate, origin, beat)
    result = compare(k, s, h, meter)
    result.update(
        samples=len(s),
        beat_seconds=beat,
        anchor_sec=origin,
        kit=[
            np.round(x.reshape(-1, 16).sum(0), 3).tolist()
            for x in (v[: len(v) // 16 * 16] for v in (k, s, h))
        ],
    )
    return result
