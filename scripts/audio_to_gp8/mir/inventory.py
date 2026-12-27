"""Energy, pitched occupancy and bleed tests for separated source roles."""

import json
import time
from pathlib import Path

import numpy as np
import soundfile as sf


def stats(name):
    x, r = sf.read("stems/" + name + ".wav", dtype="float32")
    w = x.mean(1)
    n = 4410
    f = w[: len(w) // n * n].reshape(-1, n)
    rms = np.sqrt(np.mean(f * f, axis=1))
    mag = abs(np.fft.rfft(f * np.hanning(n), axis=1))
    en = (mag**2).sum(0)
    activity = rms > 0.002
    tonal = np.max(mag[:, 4:300], axis=1) ** 2 / (mag[:, 4:800] ** 2).sum(1).clip(1.0e-15)
    a = float(activity.mean())
    return dict(
        rms_dbfs=round(20 * np.log10(max(1e-12, np.std(x))), 2),
        active_fraction=round(a, 5),
        stereo_correlation=round(np.corrcoef(x.T)[0, 1], 4) if np.std(x, axis=0).min() else None,
        low_band_fraction=round(en[3:24].sum() / max(en.sum(), 1e-12), 4),
        above_3khz_fraction=round(en[300:].sum() / max(en.sum(), 1e-12), 4),
        peak_power_fraction=round(float(np.median(tonal[activity])) if a else 0, 4),
        use=bool(a > 0.08 and np.std(x) > 0.002),
    )


def main():
    start = time.monotonic()
    roles = {k: stats(k) for k in ["drums", "bass", "guitar", "piano", "vocals", "other"]}
    e = dict(np.load("evidence.npz"))
    principal = e["ga"].argmax(1)
    H = e["ha"]
    cand = H > 0.44
    residual = (abs(principal[:, None] - np.arange(49)) > 1) & (e["ga"] < 0.30) & (e["hs"] > 0.55)
    independent = ((cand & residual).sum(1) > 0) & (e["hvol"] > 0.003)
    fraction = float(independent.mean())
    roles["other"]["independent_pitch_fraction"] = round(fraction, 4)
    roles["other"]["use"] = bool(roles["other"]["use"] and fraction > 0.08)
    print(roles)
    Path("inventory.json").write_text(
        json.dumps(dict(seconds=round(time.monotonic() - start, 3), roles=roles), indent=2)
    )


if __name__ == "__main__":
    main()
