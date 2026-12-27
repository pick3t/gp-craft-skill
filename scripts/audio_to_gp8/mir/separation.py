"""Test bilateral unison and suppress leakage across pitched parts."""

import numpy as np
from scipy import signal


def bilateral(frame, rate, pitch):
    """Both channels must have the same pitch, distinct timbre and no simple delayed copy."""
    if len(frame) < rate * 0.075:
        return None
    x = frame.astype(float) - frame.mean(0)
    energy = np.linalg.norm(x, axis=0)
    if energy.min() < 0.001 * np.sqrt(len(x)) or energy.min() < 0.48 * energy.max():
        return None
    x /= energy
    corr = float(x[:, 0] @ x[:, 1])
    lags = signal.correlate(x[:, 0], x[:, 1], method="fft")
    if np.max(abs(lags)) > 0.88:
        return None
    # Measure the same harmonic series independently on both sides.
    n = 2 ** int(np.ceil(np.log2(2 * len(x))))
    spec = abs(np.fft.rfft(np.hanning(len(x))[:, None] * x, n, axis=0))
    f = 440 * 2 ** ((pitch - 69) / 12)
    partials = []
    for k in range(1, 7):
        center = f * k * n / rate
        radius = max(2, int(0.025 * center))
        start = max(1, round(center) - radius)
        partials.append(spec[start : round(center) + radius + 1].max(0, initial=0))
    z = np.array(partials) / np.maximum(spec.max(0), 1e-9)
    if (z[0] < 0.14).any() or ((z > 0.10).sum(0) < 2).any():
        return None
    similar = float(z[:, 0] @ z[:, 1] / np.prod(np.linalg.norm(z, axis=0)))
    return corr, similar


def doubled(notes, grid, audio, rate):
    """Require a recurring bilateral pattern. Do not duplicate gestures or infer player count."""
    obs = []
    for n in notes:
        a, b = grid[n["a"]], grid[n["b"]]
        x = audio[round((a + 0.012) * rate) : round(min(a + 0.30, b) * rate)]
        obs.append(bilateral(x, rate, n["p"][0]))
    times = np.array([grid[n["a"]] for n in notes])
    indices = []
    for i, pair in enumerate(obs):
        if pair is None or pair[0] > 0.54 or pair[1] < 0.35:
            continue
        lo, hi = np.searchsorted(times, [times[i] - 4, times[i] + 4])
        valid = [u for u in obs[lo:hi] if u is not None]
        if len(valid) < max(5, 0.44 * (hi - lo)):
            continue
        median = np.median(valid, axis=0)
        if abs(median[0]) < 0.19 and 0.45 < median[1] < 0.93:
            indices.append(i)
    out = []
    for i in indices:
        n = notes[i]
        if "bend" in n:
            continue
        out.append(dict(a=n["a"], b=n["b"], p=n["p"], bilateral=True, vel=max(35, n["vel"] - 6)))
    return out if len(out) >= 8 else []


def regroup(seq, grid, q, lead, attack):
    """Estimate local strum subdivision from observed attacks. Reject weak off-pulse tails."""
    if not seq:
        return []
    step = q // 4
    if step < 2:
        return seq
    ticks = np.array([n["a"] for n in lead])
    out = []
    for i, n in enumerate(seq):
        a, b = n["a"], n["b"]
        nearby = ticks[abs(ticks - a) <= 4 * q]
        steady = len(nearby) >= 4 and np.mean(nearby % step == 0) >= 0.72
        if not steady:
            out.append(n)
            continue
        strength = max(attack[a, p - 40] for p in n["p"])
        if a % step and b - a < step and strength < 0.60:
            continue
        if a % step == 0 and b - a < step:
            next_a = seq[i + 1]["a"] if i + 1 < len(seq) else len(grid) - 1
            b = min(a + step, next_a)
        out.append(dict(n, b=b))
    return out


def keyboard_mask(lead, occupied, guitar, other, direct):
    """An occupied pitch cannot be reintroduced by filling a keyboard gap."""
    notes = np.arange(40, 89)
    distance = notes[None] - lead[:, None]
    harmonics = np.isin(distance, (12, 19, 24, 28))
    for gap in (12, 19, 24, 28):
        harmonics[:, gap:] |= occupied[:, :-gap]
    bleed = harmonics & (guitar > other) & (direct < 0.5)
    return occupied | ((distance == 0) & (guitar > 0.32)) | bleed
