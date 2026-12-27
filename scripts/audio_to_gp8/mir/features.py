"""Time aligned spectral evidence at 100 frames/sec. Pitches are concert MIDI."""

import time

import numpy as np
import scipy.ndimage as ndi
import scipy.signal as ss
import soundfile as sf
import torch

from ..common import record
from .extract import device


def wave(n):
    x, r = sf.read("../input/input.wav" if n == "mix" else f"stems/{n}.wav", dtype="float32")
    return x


def bp(n, t):
    # Keep the exporter's own frame clock, without a hand-entered latency.
    data = np.load("bp_" + n + "/activations.npz")
    sec = np.load("bp_" + n + "/time.npy")
    frames = np.arange(len(data["note"]))
    if len(sec) != len(frames) or np.any(np.diff(sec) <= 0):
        raise ValueError("invalid activation clock")
    i = np.interp(t, sec, frames).round().astype(int)
    return [data[k][i] for k in ["note", "onset", "contour"]]


def audio_features(sig):
    # downsample to 22.05k, keep integer frame indices w.r.t. input
    w = torch.tensor(ss.resample_poly(sig, 1, 2, axis=0).copy().T, device=device())
    T = np.arange(0, len(sig), 441) / 44100
    k = torch.tensor(np.rint(T * 22050).astype(int), device=w.device)
    w = torch.nn.functional.pad(w, (4096, 4096))
    bins = torch.arange(39, 90 + 1 / 6, 1 / 6, device=w.device)
    fr = (440 * 2 ** ((bins - 69) / 12))[:, None] * torch.arange(1, 11, device=w.device)[None]
    res = []
    for window in [1024, 2304, 4096]:
        win = torch.hann_window(window, device=w.device)
        fft = 8192
        ii = torch.round(fr * fft / 22050).long()
        valid = ii.lt(fft // 2)
        ii = ii.clamp(1, fft // 2 - 1)
        pad = torch.arange(window, device=w.device) + 4096 - window // 2
        feat = []
        attacks = []
        rms = []
        for chunk in torch.split(k, 1024):
            frame = w[:, chunk[:, None] + pad[None]]
            spec = torch.fft.rfft(frame * win, n=fft, dim=-1)
            mag = spec.abs().square().mean(0).sqrt() * (4 / window)
            zv = mag[:, ii] * valid
            # Harmonic weights, separate incoherent accidental partials
            part = zv**0.79
            p = (
                part[:, :, :6] * torch.tensor([1, 0.77, 0.68, 0.53, 0.46, 0.42], device=w.device)
            ).sum(2) + 0.30 * part[:, :, 6:].sum(2)
            p += 0.85 * part[:, :, :4].topk(2, dim=2).values[:, :, 1]
            odd = part[:, :, 2::2].sum(2)
            p *= 0.67 + 0.33 * ((part[:, :, 0] + odd) / (p + 0.000001) * 2.6).clip(0, 1)
            feat.append(torch.stack((p, zv[:, :, 0], part.sum(2), odd), axis=1).cpu().numpy())
            if window == 1024:
                attacks.append(mag[:, 2:3074].reshape(len(chunk), 192, 16).amax(2).cpu().numpy())
                rms.append(frame.square().mean((0, 2)).sqrt().cpu().numpy())
        res.append(np.vstack(feat))
        if window == 1024:
            sp = np.vstack(attacks)
            env = np.concatenate(rms)
    flux = []
    for a, b in [(0, 16), (16, 75), (75, 190)]:
        s = sp[:, a:b]
        last = ndi.maximum_filter1d(np.roll(s, 3, axis=0), 3, axis=1)
        flux.append(np.maximum(0, s - 0.95 * last).sum(1) / (s.sum(1) + 0.002))
        flux.append(s.sum(1))
    p = res[0][:, 0] * 0.28 + res[1][:, 0] * 0.47 + res[2][:, 0] * 0.25
    fundamental = res[1][:, 1] * 0.5 + res[2][:, 1] * 0.5
    return dict(
        time=T,
        sal=p,
        fund=fundamental,
        short=res[0][:, 0],
        long=res[2][:, 0],
        odd=res[1][:, 3],
        rms=env,
        flux=np.stack(flux, axis=1),
    )


def run():
    for n in ("guitar", "mix", "other"):
        start = time.monotonic()
        x = wave(n)
        if n == "other":
            x += wave("piano")
        a = audio_features(x)
        np.savez("features_" + n + ".npz", **a)
        record("features_" + n, start)


if __name__ == "__main__":
    run()
