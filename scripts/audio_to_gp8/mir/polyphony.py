"""Residual guitar hypotheses and joint fretting of simultaneous notes.

Keep independent evidence in the guitar stem, separate from the keyboard
residual. A partial shared with the melody is insufficient for a second part.
"""

import json
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy import signal

from ..frets import positions


def stereo_peaks(audio, sr, grid, pitches):
    """Strength of direct and odd harmonics and their pan at each grid cell."""
    x = signal.resample_poly(audio, 1, 4, axis=0)
    sr = sr / 4
    n = round(sr * 0.145)
    x = np.pad(x, ((n, n), (0, 0)))
    fft = 4096
    f = 440 * 2 ** ((pitches - 69) / 12)
    bins = np.rint(f[:, None] * [1, 3, 5] * fft / sr).astype(int)
    offsets = np.arange(-5, 6)
    windows = (bins[:, :, None] + offsets).clip(1, fft // 2 - 1)
    allowed = abs(offsets) <= np.maximum(1, bins[:, :, None] * 0.016)
    centers = np.rint((grid[:-1] + np.minimum(0.10, np.diff(grid) * 0.52)) * sr).astype(int)
    result = []
    for batch in np.array_split(centers, max(1, len(centers) // 96)):
        frames = x[batch[:, None] + n // 2 + np.arange(n)]
        z = abs(np.fft.rfft(frames * np.hanning(n)[None, :, None], n=fft, axis=1))
        mag = np.linalg.norm(z, axis=2)
        peaks = (
            (mag[:, windows] > mag[:, windows - 1])
            & (mag[:, windows] >= mag[:, windows + 1])
            & allowed
        )
        power = mag[:, windows] * peaks
        direct = power.max(-1) / np.maximum(mag.max(1)[:, None, None], 1e-6)
        j = np.take_along_axis(
            np.broadcast_to(windows[:, 0], power[:, :, 0].shape),
            power[:, :, 0].argmax(-1)[..., None],
            axis=-1,
        )
        lr = z[np.arange(len(batch))[:, None], j[..., 0]]
        pan = (lr[:, :, 1] - lr[:, :, 0]) / (lr.sum(-1) + 1e-7)
        result.append(np.dstack((direct, pan)))
    return np.concatenate(result)


def residual(lead, activation, mix, onset, peaks, pitches):
    """Require a fundamental peak plus independent recognition or harmonic structure."""
    direct, third, fifth, pan = np.moveaxis(peaks, -1, 0)
    odds = np.maximum(third, fifth)
    score = 0.35 * activation + 0.18 * mix + 0.23 * direct + 0.15 * odds + 0.09 * onset
    leadbin = (lead - pitches[0]).clip(0, len(pitches) - 1)
    spread = abs(pan - pan[np.arange(len(lead)), leadbin, None])
    interval = pitches[None] - lead[:, None]
    alias = np.isin(abs(interval), [12, 19, 24, 28, 31])
    independent = (spread > 0.3) & (activation > 0.4) & (odds > 0.07) & (direct > 0.23)
    valid = (activation > 0.28) & (direct > 0.11) & ((odds > 0.045) | (mix > 0.4))
    valid &= (abs(interval) > 1) & (~alias | independent | (lead[:, None] == 0))
    # Never turn a solitary harmonic peak into a new line.
    valid &= (interval < 0) | (lead[:, None] == 0) | independent | (activation > 0.56)
    return np.where(valid, score, 0)


def decode(score, attack, pitches, lead, grid):
    rows = []
    last = ()
    for i, row in enumerate(score):
        chosen = ()
        for j in np.argsort(-row):
            p = int(pitches[j])
            if row[j] < (0.26 if p in last else 0.34):
                continue
            if any(abs(p - q) < 3 or abs(p - q) in (12, 19, 24) for q in chosen):
                continue
            trial = tuple(sorted((*chosen, p)))
            if positions(trial):
                chosen = trial
            if len(chosen) == 4:
                break
        last = chosen
        rows.append(chosen)
    out = []
    for i, ch in enumerate(rows):
        if not ch:
            continue
        keep = tuple(
            p
            for p in ch
            if (i and p in rows[i - 1])
            or (i + 1 < len(rows) and p in rows[i + 1])
            or (score[i, p - pitches[0]] > 0.5 and attack[i, p - pitches[0]] > 0.38)
        )
        if not keep:
            continue
        strength = max(attack[i, p - pitches[0]] for p in keep)
        if out and out[-1]["b"] == i and list(keep) == out[-1]["p"] and strength < 0.56:
            out[-1]["b"] = i + 1
        else:
            out.append(dict(a=i, b=i + 1, p=list(keep), vel=int(68 + min(1.0, strength) * 23)))
    support = sum(np.sum(lead[n["a"] : n["b"]] > 0) for n in out)
    poly = sum(len(n["p"]) >= 2 for n in out)
    # Local evidence must recur over the recording. Omit a speculative staff.
    duration = np.diff(grid)
    both = np.zeros(len(lead), bool)
    chords = both.copy()
    for n in out:
        part = slice(n["a"], n["b"])
        both[part] = lead[part] > 0
        chords[part] = len(n["p"]) >= 2
    ratio = float(duration[both].sum() / max(1e-6, duration.sum()))
    chord_ratio = float(duration[chords].sum() / max(1e-6, duration.sum()))
    # Sparse isolated partials frequently come from reverb or the keys stem.
    # Insufficient coverage leaves a review queue, not a new instrument.
    valid = len(out) >= 4 and (ratio >= 0.25 or chord_ratio >= 0.125)
    return (out if valid else []), dict(
        review=[] if valid else out,
        strokes=len(out),
        polyphonic=poly,
        overlap_cells=int(support),
        overlap_fraction=ratio,
        chord_fraction=chord_ratio,
        enabled=bool(valid),
    )


def main():
    meta = json.loads(Path("grid.json").read_text())
    grid = np.array(meta["grid"])
    ev = np.load("evidence.npz")
    lead = np.zeros(len(grid) - 1, int)
    for n in json.loads(Path("lead.events.json").read_text()):
        a, b = n["a"], n["b"]
        curve = n.get("bend", [[0, 0], [100, 0]])
        offsets = np.interp((np.arange(b - a) + 0.5) * 100 / (b - a), *zip(*curve))
        lead[a:b] = np.rint(n["p"][0] + offsets / 50)
    pitches = np.arange(40, 89)
    x, r = sf.read("stems/guitar.wav", dtype="float32")
    peaks = stereo_peaks(x, r, grid, pitches)
    ix = np.rint(
        100 * (grid[:-1, None] + np.diff(grid)[:, None] * np.linspace(0.14, 0.81, 7))
    ).astype(int)
    ix = ix.clip(0, len(ev["time"]) - 1)
    activation, mix = [ev[k][ix].mean(1) for k in ("ga", "ma")]
    on = np.rint(grid[:-1, None] * 100 + np.arange(-4, 6)).astype(int).clip(0, len(ev["time"]) - 1)
    attack = ev["go"][on].max(1)
    score = residual(lead, activation, mix, attack, peaks, pitches)
    seq, stats = decode(score, attack, pitches, lead, grid)
    from .separation import doubled, regroup

    melody = json.loads(Path("lead.events.json").read_text())
    # A residual predominantly explained by keyboards needs a direct guitar peak.
    keys = ev["ha"][ix].mean(1)
    weak = (keys > activation + 0.15) & (peaks[:, :, 0] < 0.32)
    if seq:
        masked = np.where(weak, 0, score)
        seq, stats = decode(masked, attack, pitches, lead, grid)
    if seq:
        seq = regroup(seq, grid, meta["cells_per_quarter"], melody, attack)
    unison = doubled(melody, grid, x, r)
    used = np.zeros(len(lead), bool)
    for n in seq:
        used[n["a"] : n["b"]] = True
    extra = [n for n in unison if not used[n["a"] : n["b"]].any()]
    seq = sorted(seq + extra, key=lambda n: n["a"])
    stats.update(
        enabled=bool(seq),
        bilateral=len(extra),
        emitted=len(seq),
        blocked_keyboard_cells=int(weak.sum()),
    )
    Path("rhythm.events.json").write_text(json.dumps(seq))
    Path("polyphony.json").write_text(json.dumps(stats, indent=2))
    print({k: v for k, v in stats.items() if k != "review"})


if __name__ == "__main__":
    main()
