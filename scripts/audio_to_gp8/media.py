"""Host-only codecs and canonical, untagged PCM preparation."""

import json
import math
import struct
import subprocess
from pathlib import Path

from .common import RATE, digest, verify_pcm, write_json


def command(argv, data=None, *, timeout=None):
    try:
        proc = subprocess.run(
            argv,
            input=data,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            check=True,
        )
    except subprocess.CalledProcessError as exc:
        detail = exc.stderr.decode(errors="replace").strip()
        raise RuntimeError(f"host {argv[0]} failed ({exc.returncode}): {detail}") from exc
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"host {argv[0]} unavailable: {exc}") from exc
    return proc.stdout


def ffmpeg(*args, data=None, timeout=None):
    return command(
        ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-n", *args], data, timeout=timeout
    )


def preflight():
    """Exercise the loader, encoders and decoders, including MP3 encoder delay."""
    pcm = b"".join(
        struct.pack("<hh", v, -v)
        for v in (round(8192 * math.sin(2 * math.pi * 440 * i / RATE)) for i in range(RATE // 4))
    )
    raw = ["-f", "s16le", "-ar", str(RATE), "-ac", "2"]
    results = {}
    for fmt, codec in (("wav", "pcm_s16le"), ("flac", "flac"), ("mp3", "libmp3lame")):
        try:
            encoded = ffmpeg(
                *raw,
                "-i",
                "pipe:0",
                "-c:a",
                codec,
                "-fflags",
                "+bitexact",
                "-f",
                fmt,
                "pipe:1",
                data=pcm,
                timeout=15,
            )
            if fmt == "wav":
                # On a non-seekable pipe the muxer writes unknown lengths. Fill in the
                # two RIFF sizes so strict decoders can distinguish a truncated packet.
                if encoded[36:40] != b"data":
                    raise ValueError("unexpected bitexact WAV header")
                encoded = bytearray(encoded)
                struct.pack_into("<I", encoded, 4, len(encoded) - 8)
                struct.pack_into("<I", encoded, 40, len(encoded) - 44)
            info = json.loads(
                command(
                    [
                        "ffprobe",
                        "-v",
                        "error",
                        "-show_entries",
                        "stream=channels,sample_rate",
                        "-of",
                        "json",
                        "pipe:0",
                    ],
                    encoded,
                    timeout=15,
                )
            )
            stream = info["streams"][0]
            if stream["channels"] != 2 or int(stream["sample_rate"]) != RATE:
                raise ValueError("wrong channel count or sample rate")
            decoded = ffmpeg("-i", "pipe:0", *raw, "pipe:1", data=encoded, timeout=15)
            if fmt != "mp3" and decoded != pcm:
                raise ValueError("lossless PCM mismatch")
            if not len(pcm) - 4 * 1152 <= len(decoded) <= len(pcm) + 4 * 2304 or len(decoded) % 4:
                raise ValueError("unexpected frame count")
            if max((abs(x[0]) for x in struct.iter_unpack("<hh", decoded)), default=0) < 1024:
                raise ValueError("silent audio")
            results[fmt] = len(decoded) // 4
        except (RuntimeError, ValueError, IndexError, KeyError) as exc:
            raise RuntimeError(
                f"host codec preflight ({fmt}) failed before inference: {exc}"
            ) from exc
    return results


def prepare(source, job):
    source = Path(source).resolve(strict=True)
    if not source.is_file():
        raise ValueError("expected a local recording")
    original = digest(source)
    job = Path(job)
    job.mkdir(mode=0o700, parents=True, exist_ok=False)
    for sub in ("input", "work", "out"):
        (job / sub).mkdir(mode=0o700)
    wav = job / "input/input.wav"
    mp3 = job / "input/backing.mp3"
    ffmpeg(
        "-protocol_whitelist",
        "file",
        "-i",
        str(source),
        "-map",
        "0:a:0",
        "-map_metadata",
        "-1",
        "-map_chapters",
        "-1",
        "-ar",
        str(RATE),
        "-ac",
        "2",
        "-c:a",
        "pcm_s16le",
        "-fflags",
        "+bitexact",
        "-flags:a",
        "+bitexact",
        str(wav),
    )
    frames = verify_pcm(wav)
    ffmpeg(
        "-i",
        str(wav),
        "-map_metadata",
        "-1",
        "-c:a",
        "libmp3lame",
        "-b:a",
        "224k",
        "-fflags",
        "+bitexact",
        str(mp3),
    )
    if digest(source) != original:
        raise ValueError("recording changed during preparation")
    write_json(
        job / "input/timeline.json",
        dict(
            sample_rate=RATE,
            frames=frames,
            duration_s=frames / RATE,
            pcm_sha256=digest(wav),
            backing_sha256=digest(mp3),
        ),
    )
    # Private receipt stays on the host. The worker has no need for source identity.
    write_json(
        job / "receipt.json",
        dict(source_sha256=original, timeline_sha256=digest(job / "input/timeline.json")),
    )
