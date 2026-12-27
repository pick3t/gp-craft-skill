"""Consensus pulse, downbeat evidence, and transient-locked bar grid."""

import json
import time
from pathlib import Path

import numpy as np
import scipy.ndimage as ndi
import scipy.signal as ss
import soundfile as sf


def analyse():
    start = time.monotonic()
    beat = np.load("beats_mix.npz")
    drum = np.load("beats_drums.npz")
    b = beat["beats"]
    u = drum["beats"]
    from .rhythm import boundaries, fit, local_bars, trim_tail

    # Detect anacruses, align to leading edge of kit transients
    x, r = sf.read("stems/drums.wav", dtype="float32")
    dur = len(x) / r
    y = x.mean(1)
    mix = sf.read("../input/input.wav", dtype="float32")[0].mean(1)

    def entry(v):
        if not np.any(v):
            return np.inf
        return np.argmax(abs(v) > np.max(abs(v)) * 0.017) / r

    first = min(entry(y), entry(mix))
    local = local_bars(b, u, beat["down"], drum["down"], first, dur)
    recovery = None
    recovered = False
    if local is None:
        try:
            d, t = fit(b, u)
        except ValueError:
            from .rhythm import supported_clock

            local = supported_clock(b, u, beat["down"], drum["down"], first, dur)
            if local is None:
                from .recovery import stationary_clock

                fallback = stationary_clock(b, u)
                if fallback is None:
                    raise
                d, t, recovery = fallback
            else:
                recovered = True
    if local is not None:
        starts, edges, meters, pickup = local
        if recovered:
            from .subdivisions import lock, pulses

            edges = lock(edges, starts, pulses(y, r))
        d = float(np.median(np.diff(edges) / np.diff(starts)))
        t = float(edges[0])
    z = ss.sosfilt(ss.butter(2, (150, 4100), fs=r, btype="band", output="sos"), y)
    hop = 44
    en = (z[: len(z) // hop * hop].reshape(-1, hop) ** 2).mean(1) ** 0.5
    gate = ndi.maximum_filter1d(en, 2800)
    attack = np.diff(np.log1p(en / (0.023 * gate + 0.000025)), prepend=0)
    attack = ndi.gaussian_filter1d(attack, 1)
    peaks = ss.find_peaks(attack, distance=70, height=0.18)[0]
    times = peaks * hop / r
    ticks = np.rint((times - t) * 2 / d) / 2
    aligned = (abs(times - (t + ticks * d)) < 0.035) & (times < dur - 1)
    ticks, times = ticks[aligned], times[aligned]
    delta = times - (t + ticks * d)
    shift = np.median(delta) if len(delta) else 0.0
    # Estimate meter by downbeat intervals (submultiples are tested via backbeat).
    ds = np.concatenate([np.rint(np.diff(p["down"]) / d).astype(int) for p in [beat, drum]])
    counts = {j: int((ds == j).sum()) for j in (2, 3, 4, 5, 6, 7)}
    if local is None and max(counts.values()) < 2:
        raise ValueError("insufficient meter evidence")
    meter = max(counts, key=counts.get) if local is None else int(meters[0].split("/")[0])
    pts = np.rint((t + shift + np.arange(0, int((dur - t) / d) - 1) * d) * r).astype(int)
    pulse_index = np.flatnonzero((pts >= 0) & (pts + int(0.18 * r) <= len(x)))
    if not len(pulse_index):
        raise ValueError("no complete transient windows")
    g = np.array([x[i : i + int(0.18 * r)].mean(1) for i in pts[pulse_index]])
    F = abs(np.fft.rfft(g * np.hanning(g.shape[-1]), axis=1))

    def band(lo, hi):
        return np.linalg.norm(F[:, round(lo * 0.18) : round(hi * 0.18)], axis=1)

    # Snare backbeats discriminate between pulse levels, cymbal accents disambiguate 1 and 3.
    sn = band(260, 920)
    cy = band(4000, 9800)
    low = band(36, 105)
    sn = sn > np.percentile(sn, 90) * 0.5
    crash = (cy > np.percentile(cy, 97) * 0.82) & ~sn
    down = np.rint((np.r_[beat["down"], drum["down"]] - t) / d).astype(int)
    strength = []
    for ph in range(meter):
        idx = pulse_index % meter == ph
        strength.append(
            int(
                5 * crash[idx].sum()
                + 0.5 * (low[idx] > np.percentile(low, 80)).sum()
                - 0.8 * sn[idx].sum()
                + 0.22 * (down % meter == ph).sum()
            )
        )
    phase = int(np.argmax(strength))
    if not len(u) and len(down):
        # With no isolated kit, trust the detected downbeats instead of a silent stem.
        phase = int(np.bincount(down % meter, minlength=meter).argmax())
    # Choose notation *before* constructing bars. Keep the fine lattice when
    # switching to slower quarters, so attacks do not collapse into one note.
    from .pulse import infer

    pitched = sf.read("stems/guitar.wav", dtype="float32")[0].mean(1)
    choice = (
        infer(y, pitched, r, t + shift + phase * d, d, meter)
        if local is None
        else dict(
            factor=1.0,
            offset=0,
            decision="supported_clock" if recovered else "local_consensus",
            alternatives=[],
        )
    )
    if recovery is not None:
        choice["stationary_support"] = recovery
        if meter == 4 and recovery["kit"]["half"] >= 0.1:
            from .recovery import subdivision_choice
            from .subdivisions import pulses

            votes = np.bincount(
                np.rint((beat["down"] - t) / d).astype(int) % meter, minlength=meter
            )
            if votes.max() >= max(6, 0.75 * votes.sum()):
                phase = int(votes.argmax())
                choice.update(factor=1.0, offset=0, decision="stable_mix")
                if d / 2 >= 0.21:
                    detail = subdivision_choice(pulses(y, r), pulses(pitched, r), t + shift, d)
                    choice["subdivision"] = detail
                    # Preserve a genuine fractional pickup at its original rate.
                    _, candidate_pickup = boundaries(
                        first, t + shift + phase * d, d / 2, 0, meter, dur, 3
                    )
                    detail["pickup_veto"] = bool(candidate_pickup)
                    if detail["promote"] and not candidate_pickup:
                        choice.update(factor=2.0, decision="swing_eighths", slower_bpm=60 / d)
    factor = choice["factor"]
    resolution = 8 if factor == 0.5 else 4
    if choice["decision"] == "swing_eighths":
        resolution = 3
    detector_phase = phase
    if factor != 1:
        origin = phase + choice["offset"] / 2
        t += origin * d
        ticks = (ticks - origin) * factor
        d /= factor
        phase = 0
    if local is None:
        starts, pickup = boundaries(first, t + shift, d, phase, meter, dur, resolution)
        # A clipped, near-zero first downbeat may precede a rest at the start.
        if (
            recovery is not None
            and pickup
            and first > 0.25 * d
            and -min(0.06, 0.15 * d) < (starts[1] - meter) * d + t + shift <= 0
        ):
            starts[0] = starts[1] - meter
            pickup = 0.0
        curve = np.array(
            [
                np.median(delta[abs(ticks - i) < 6]) if any(abs(ticks - i) < 6) else shift
                for i in starts
            ]
        )
        edges = (
            starts * d
            + t
            + ndi.gaussian_filter1d(np.clip(curve, shift - 0.012, shift + 0.012), 0.8)
        )
        edges = np.clip(edges, 0, dur)
        meters = [f"{meter}/4"] * (len(edges) - 1)
    else:
        meter = int(meters[0].split("/")[0])
        phase = 0
        local_pulses = np.interp(np.arange(0, starts[-1], 0.5), starts, edges)
        times = peaks * hop / r
        loc = np.searchsorted(local_pulses, times).clip(1, len(local_pulses) - 1)
        delta = np.minimum(abs(local_pulses[loc] - times), abs(local_pulses[loc - 1] - times))
        delta, shift = delta[delta < 0.035], 0.0
    end, noise_floor = trim_tail(edges, mix, r)
    from .rhythm import fade_extension

    end, tail_check = fade_extension(edges, mix, r, end, noise_floor)
    removed = len(edges) - end
    edges, starts = edges[:end], starts[:end]
    frames = np.rint(edges * r).astype(int)
    bpm = 60 * r * np.diff(starts) / np.diff(frames)
    steps = np.rint(np.diff(starts) * resolution).astype(int)
    bar = np.r_[0, np.cumsum(steps)]
    grid = np.interp(np.arange(bar[-1] + 1), bar, frames) / r
    levels = np.array([np.std(mix[a:b]) for a, b in zip(frames, frames[1:])])
    drop = 20 * np.log10(np.maximum(levels, 1e-9) / max(1e-9, np.median(levels)))
    fade = np.zeros_like(drop)
    for i in reversed(range(len(fade))):
        if drop[i] > -3:
            break
        fade[i] = max(-50, drop[i])
    obj = dict(
        fade_db=np.minimum.accumulate(fade).round(2).tolist(),
        cells_per_quarter=resolution,
        detector_phase=detector_phase,
        pulse_choice=choice,
        quiet_bars_removed=removed,
        tail_check=tail_check,
        quiet_rms_threshold=noise_floor,
        n_bars=len(bpm),
        meters=meters[: len(bpm)],
        local_grid=local is not None,
        first_transient_s=first,
        duration=dur,
        phase_scores=strength,
        phase=phase,
        nominal_beat_s=d,
        tempo=60 / d,
        pickup_q=pickup,
        meter=f"{meter}/4",
        pulses=[len(b), len(u)],
        downbeat_spacings={str(j): int((ds == j).sum()) for j in range(1, 9)},
        median_grid_error_ms=(1000 * np.median(abs(delta - shift)) if len(delta) else None),
        snare_counts=[int(sn[pulse_index % meter == k].sum()) for k in range(meter)],
        crashes=[int(crash[pulse_index % meter == k].sum()) for k in range(meter)],
        seconds=round(time.monotonic() - start, 3),
    )
    if resolution == 3:
        # Every quarter has three cells; never impose an implicit swing twice.
        if pickup or bar[-1] % resolution:
            raise ValueError("fractional pickup incompatible with ternary grid")
        obj["divisions"] = {
            part: [3] * int(bar[-1] // 3)
            for part in ("lead", "rhythm", "bass", "drums", "keys", "initial")
        }
    print(obj, edges[[0, 1, -2, -1]], bpm.min(), bpm.max())
    obj.update(frames=frames.tolist(), bpm=bpm.tolist(), bar=bar.tolist(), grid=grid.tolist())
    Path("grid.json").write_text(json.dumps(obj))
    Path("frames.json").write_text(json.dumps(frames.tolist()))


if __name__ == "__main__":
    analyse()
