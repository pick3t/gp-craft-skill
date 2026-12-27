"""Offline analysis. Load only verified local checkpoints in the audio-core interpreter."""

import os
import random
import sys
import time
from importlib.metadata import version
from pathlib import Path

import numpy as np
import soundfile as sf
import torch

from ..common import SEEDS, check_model, record, write_json
from ..guitar_plugin import separate_guitar
from .models import BEAT, DEMUCS, HASHES

PCM = "../input/input.wav"


def device():
    requested = os.environ.get("GP_DEVICE", "auto")
    if requested == "auto":
        return "cuda" if torch.cuda.is_available() else "cpu"
    if requested == "cuda" and not torch.cuda.is_available():
        raise RuntimeError("audio-core: CUDA unavailable, try --device cpu")
    return requested


def seed():
    random.seed(SEEDS["python"])
    np.random.seed(SEEDS["numpy"])
    torch.manual_seed(SEEDS["torch"])
    torch.backends.cudnn.benchmark = False
    torch.backends.cudnn.deterministic = True


def probe(checkpoints, separate):
    from importlib import import_module

    import torchcrepe

    import_module("beat_this.inference")
    import_module("scipy.signal")

    packages = ["torch", "beat-this", "torchcrepe", "numpy", "scipy", "soundfile"]
    if separate:
        import_module("demucs.pretrained")
        packages.append("demucs")
        check_model(checkpoints / DEMUCS, HASHES[DEMUCS])
    check_model(checkpoints / BEAT, HASHES[BEAT])
    check_model(
        Path(torchcrepe.__file__).parent / "assets/full.pth",
        "133225604dedd2e4005f8bbd1bd0a2ec073ba8b7a6cd31ff6d5edbbfa3539986",
    )
    torch.fft.rfft(torch.ones(1024, device=device())).cpu()
    if "FLAC" not in sf.available_formats():
        raise RuntimeError("audio-core: libsndfile must support FLAC audition output")
    write_json(
        "core.json",
        dict(device=device(), separation=separate, versions={p: version(p) for p in packages}),
    )


def stems(checkpoints, separate):
    x, sr = sf.read(PCM, dtype="float32")
    if not np.isfinite(x).all() or x.mean(axis=1).std() < 1e-7:
        raise ValueError("silent or cancelling stereo input")
    folder = Path("stems")
    folder.mkdir()
    if not separate:
        write_json("guitar_source.json", dict(backend="solo"))
        # A solo recording has no independent evidence for other instruments.
        sf.write(folder / "guitar.wav", x, sr, subtype="FLOAT")
        for part in ("drums", "bass", "vocals", "piano", "other"):
            sf.write(folder / (part + ".wav"), np.zeros_like(x), sr, subtype="FLOAT")
        return
    from demucs.apply import apply_model
    from demucs.pretrained import get_model

    source = separate_guitar(
        os.environ.get("GP_PLUGIN_FILE") or None,
        os.environ.get("GP_PLUGIN_REQUIRED") == "1",
        PCM,
        folder / "guitar.wav",
        device(),
    )
    write_json("guitar_source.json", source)
    x = torch.from_numpy(x.T.copy())
    ref = x.mean(0)
    model = get_model(DEMUCS.split("-")[0], repo=checkpoints).eval().to(device())
    if model.samplerate != sr:
        raise ValueError("separator sample rate mismatch")
    seed()
    with torch.no_grad():
        y = (
            apply_model(
                model,
                ((x - ref.mean()) / ref.std())[None],
                shifts=2,
                overlap=0.33,
                device=device(),
                progress=False,
            )[0]
            * ref.std()
            + ref.mean()
        )
    for part, samples in zip(model.sources, y):
        if part == "guitar" and source["backend"] == "external":
            continue
        sf.write(folder / (part + ".wav"), samples.cpu().numpy().T, sr, subtype="FLOAT")


def beat(checkpoints, separate):
    from beat_this.inference import File2Beats

    pred = File2Beats(checkpoint_path=str(checkpoints / BEAT), device=device(), dbn=False)
    for name in ("mix", "drums") if separate else ("mix",):
        beats, down = pred(PCM if name == "mix" else f"stems/{name}.wav")
        np.savez("beats_" + name + ".npz", beats=beats, down=down)
    if not separate:
        np.savez("beats_drums.npz", beats=np.array([]), down=np.array([]))


def pitch(separate):
    import scipy.signal as ss
    import torchcrepe

    for s, minf, maxf in [
        ("guitar", 68, 1450),
        ("bass", 56, 525),
    ]:
        seed()
        start = time.monotonic()
        x, sr = sf.read("../input/input.wav" if s == "mix" else f"stems/{s}.wav", dtype="float32")
        if not separate and s == "bass":
            # No separated bass observation. Mark every frame unsupported.
            length = 1 + len(x) * 200 // sr
            np.savez("f0_bass.npz", pitch=np.zeros(length), prob=np.zeros(length))
            continue
        sig = torch.from_numpy(ss.resample_poly(x.mean(1), 160, 441).copy())[None]
        if s == "bass":
            sig = sig[:, ::2].contiguous()
        a, b = torchcrepe.predict(
            sig,
            16000,
            40 if s == "bass" else 80,
            minf,
            maxf,
            "full",
            batch_size=1024 if device() == "cuda" else 128,
            device=device(),
            return_periodicity=True,
            pad=True,
        )
        np.savez(
            "f0_" + s + ".npz",
            pitch=(57 if s == "bass" else 69) + 12 * np.log2(a[0].cpu().numpy() / 440),
            prob=b[0].cpu().numpy(),
        )
        record("crepe_" + s, start)


if __name__ == "__main__":
    torch.set_num_threads(min(5, os.cpu_count() or 1))
    checkpoints = Path(os.environ["GP_CHECKPOINTS"])
    separate = os.environ["GP_SEPARATE"] == "1"
    seed()
    if sys.argv[1:] == ["probe"]:
        probe(checkpoints, separate)
    else:
        stems(checkpoints, separate)
        seed()
        beat(checkpoints, separate)
        pitch(separate)
