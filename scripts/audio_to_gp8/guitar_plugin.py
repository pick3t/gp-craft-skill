"""Optional local six-stem adapter. The only accepted output is a synchronized guitar WAV."""

import os
import re
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from .common import RATE, check_model, digest, read_json, verify_pcm

STEMS = {"bass", "drums", "other", "vocals", "guitar", "piano"}


def _manifest(path):
    spec = read_json(path)
    if (
        not isinstance(spec, dict)
        or type(spec.get("version")) is not int
        or spec["version"] != 1
        or not {"entry", "assets", "stems"} <= spec.keys()
        or spec.keys() - {"version", "stems", "entry", "assets", "python"}
        or not isinstance(spec["assets"], list)
        or not isinstance(spec["stems"], list)
        or not all(isinstance(s, str) for s in spec["stems"])
        or len(spec["stems"]) != len(STEMS)
        or set(spec["stems"]) != STEMS
    ):
        raise ValueError("invalid six-stem guitar plugin manifest")

    def local(name):
        if not isinstance(name, str) or not name.strip():
            raise ValueError("invalid guitar plugin path")
        # Keep the virtual environment's interpreter symlink intact.
        return path.parent / name

    python = local(spec.get("python", sys.executable))
    files = []
    for item in [spec["entry"], *spec["assets"]]:
        if (
            not isinstance(item, dict)
            or item.keys() != {"path", "sha256"}
            or not isinstance(item["sha256"], str)
            or not re.fullmatch("[a-f0-9]{64}", item["sha256"])
        ):
            raise ValueError("expected path and SHA-256 for every plugin component")
        files.append((local(item["path"]), item["sha256"]))

    # A missing component must never mask tampering with a different one.
    missing = []
    for source, sha in files:
        if source.exists():
            check_model(source, sha)
        else:
            missing.append(source)
    if not python.exists():
        missing.append(python)
    elif not python.is_file() or not os.access(python, os.X_OK):
        raise ValueError("invalid plugin interpreter")
    if missing:
        raise FileNotFoundError(f"missing guitar plugin component {missing[0].name}")
    return python, files


def separate_guitar(config, required, pcm, destination, device):
    """Run trusted code before loading Demucs. Missing optional installs are the only fallback."""
    if config is None:
        if required:
            raise ValueError("missing required guitar plugin")
        return dict(backend="htdemucs_6s")
    path = Path(config).absolute()
    try:
        python, files = _manifest(path)
    except FileNotFoundError:
        if required:
            raise
        return dict(backend="htdemucs_6s", fallback="plugin_unavailable")

    import numpy as np
    import soundfile as sf

    pcm = Path(pcm).resolve(strict=True)
    frames = verify_pcm(pcm)
    before = digest(pcm)
    destination = Path(destination).absolute()
    with TemporaryDirectory(dir=destination.parent) as scratch:
        output = Path(scratch) / "guitar.wav"
        command = [
            python,
            "-I",
            "-B",
            files[0][0],
            "--input",
            pcm,
            "--output",
            output,
            "--device",
            device,
        ]
        for asset, _ in files[1:]:
            command.extend(["--asset", asset])
        subprocess.run(command, cwd=scratch, stdin=subprocess.DEVNULL, check=True)
        if digest(pcm) != before:
            raise ValueError("guitar plugin modified its input")
        if output.is_symlink() or not output.is_file():
            raise ValueError("missing regular guitar.wav")
        with sf.SoundFile(output) as source:
            if (
                source.format != "WAV"
                or source.channels != 2
                or source.samplerate != RATE
                or source.frames != frames
            ):
                raise ValueError("guitar plugin must preserve stereo WAV rate and frame count")
            guitar = source.read(dtype="float32")
        if len(guitar) != frames or not np.isfinite(guitar).all() or guitar.mean(1).std() < 1e-7:
            raise ValueError("invalid or silent guitar plugin output")
        sf.write(destination, guitar, RATE, subtype="FLOAT")
    return dict(
        backend="external",
        entry_sha256=files[0][1],
        asset_sha256=[sha for _, sha in files[1:]],
        guitar_sha256=digest(destination),
    )
