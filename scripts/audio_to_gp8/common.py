"""Job data shared by the host, analysis interpreters and score compiler."""

import hashlib
import json
import time
from pathlib import Path

RATE = 44100
SEEDS = dict(python=37, numpy=0, torch=0, onnxruntime=0, hash=0, audition=2026)
SOURCES = ("guitar", "other", "bass", "mix")


def digest(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_json(path, data):
    Path(path).write_text(
        json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2) + "\n", encoding="utf-8"
    )


def record(part, start, **details):
    write_json(part + ".json", dict(seconds=round(time.monotonic() - start, 3), **details))


def check_model(path, expected):
    if not path.is_file() or digest(path) != expected:
        raise ValueError(
            f"missing or changed offline model {path.name} (expected SHA-256 {expected})"
        )
    return path


def verify_pcm(wav):
    import struct

    size = wav.stat().st_size - 44
    with wav.open("rb") as stream:
        header = stream.read(44)
    if (
        size <= 0
        or size % 4
        or size > 0xFFFFFFFF - 36
        or header
        != struct.pack(
            "<4sI8sIHHIIHH4sI",
            b"RIFF",
            size + 36,
            b"WAVEfmt ",
            16,
            1,
            2,
            RATE,
            RATE * 4,
            4,
            16,
            b"data",
            size,
        )
    ):
        raise ValueError("expected nonempty, metadata-free stereo PCM16 WAV")
    return size // 4


def verify_job(job):
    for name in ("input", "work", "out"):
        if not (job / name).is_dir() or (job / name).is_symlink():
            raise ValueError(
                "expected a prepared job with input, work and out directories. Run prepare on the host"
            )
    base = job / "input"
    if {p.name for p in base.iterdir()} != {"input.wav", "backing.mp3", "timeline.json"} or any(
        p.is_symlink() or not p.is_file() for p in base.iterdir()
    ):
        raise ValueError("unexpected contents of the anonymous input directory")
    info = read_json(base / "timeline.json")
    frames = verify_pcm(base / "input.wav")
    if (
        info["sample_rate"] != RATE
        or info["frames"] != frames
        or info["duration_s"] != frames / RATE
        or info["pcm_sha256"] != digest(base / "input.wav")
        or info["backing_sha256"] != digest(base / "backing.mp3")
    ):
        raise ValueError("anonymous input or timeline has changed")
    return info
