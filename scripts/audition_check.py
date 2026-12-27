#!/usr/bin/env python3
"""Verify stereo audition audio (L=original, R=synth): channels, correlation, activity and levels.

Pure Python 3.9+ standard library + ffprobe and ffmpeg CLI.
"""
import argparse
import array
import csv
import json
import math
import subprocess
import sys
from pathlib import Path


def input_channels(path):
    raw = subprocess.check_output([
        "ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
        "stream=channels", "-of", "json", str(path),
    ])
    streams = json.loads(raw).get("streams", [])
    return int(streams[0].get("channels", 0)) if streams else 0


def stereo_activity(left, right, sample_rate, min_rms_db):
    """Pearson r over all frames and duration-weighted RMS activity in 100 ms windows."""
    n = len(left)
    if not n:
        return None, (0.0, 0.0)
    threshold = 10 ** (min_rms_db / 10)
    step = max(1, sample_rate // 10)
    active = [0, 0]
    sums, powers = [0.0, 0.0], [0.0, 0.0]
    for j, buf in enumerate((left, right)):
        for i in range(0, n, step):
            frame = buf[i:i + step]
            sums[j] += sum(frame)
            energy = sum(x*x for x in frame)
            powers[j] += energy
            if energy >= threshold * len(frame):
                active[j] += len(frame)
    variance = [max(0.0, p - s*s/n) for p, s in zip(powers, sums)]
    denom = math.sqrt(variance[0] * variance[1])
    r = None
    if denom:
        cov = sum(x*y for x, y in zip(left, right)) - sums[0] * sums[1] / n
        r = max(-1.0, min(1.0, cov / denom))
    return r, (active[0] / n, active[1] / n)


def decode_stereo_f32(path: Path, sample_rate: int = 44100):
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-i",
        str(path),
        "-map",
        "0:a:0",
        "-f",
        "f32le",
        "-ar",
        str(sample_rate),
        "-",
    ]
    raw = subprocess.check_output(cmd)
    samples = array.array("f")
    samples.frombytes(raw)
    if sys.byteorder != "little":
        samples.byteswap()
    if len(samples) % 2:
        raise ValueError("incomplete stereo frame")
    n = len(samples) // 2
    left = samples[0::2]
    right = samples[1::2]
    return left, right, n


def channel_stats(buf, clip_threshold: float = 0.9999):
    n = len(buf)
    if not n:
        return {"samples": 0, "peak": 0.0, "peak_dbfs": -180.0, "rms_dbfs": -180.0, "clipped": 0}
    peak = 0.0
    sq = 0.0
    clipped = 0
    for x in buf:
        if not math.isfinite(x):
            raise ValueError("non-finite sample")
        ax = abs(x)
        if ax > peak:
            peak = ax
        if ax >= clip_threshold:
            clipped += 1
        sq += x * x
    rms = math.sqrt(sq / n)
    return {
        "samples": n,
        "peak": round(peak, 6),
        "peak_dbfs": round(20.0 * math.log10(max(peak, 1e-9)), 2),
        "rms_dbfs": round(20.0 * math.log10(max(rms, 1e-9)), 2),
        "clipped": clipped,
    }


def load_bar_times(sync_csv: Path = None, frames_json: Path = None, sample_rate: int = 44100):
    if frames_json is not None:
        frames = json.loads(frames_json.read_text(encoding="utf-8"))
        return [float(f) / sample_rate for f in frames]
    if sync_csv is not None:
        times = []
        with sync_csv.open(encoding="utf-8") as f:
            for row in csv.DictReader(f):
                for key in ("start_s", "start", "sec", "seconds", "time"):
                    if key in row and row[key]:
                        times.append(float(row[key]))
                        break
                else:
                    if "frame" in row and row["frame"]:
                        times.append(float(row["frame"]) / sample_rate)
        return times
    return None


def inspect_audition(
    audio_path: Path,
    sample_rate: int = 44100,
    min_rms_db: float = -55.0,
    clip_threshold: float = 0.9999,
    bar_times=None,
    end_sec: float = None,
    max_right_tail_db: float = None,
    min_coverage: float = 0.05,
    max_correlation: float = 0.999,
):
    if not (0 <= min_coverage <= 1 and 0 < max_correlation <= 1
            and sample_rate > 0 and -180 < min_rms_db <= 0):
        raise ValueError("invalid coverage, correlation, sample rate or RMS limit")
    channels = input_channels(audio_path)
    if channels != 2:
        return {"file": audio_path.name, "input_channels": channels, "ok": False,
                "issues": [f"expected stereo input, found {channels} channels"]}
    left, right, n = decode_stereo_f32(audio_path, sample_rate)
    duration = n / sample_rate
    l_stat = channel_stats(left, clip_threshold)
    r_stat = channel_stats(right, clip_threshold)
    issues = []
    correlation, coverage = stereo_activity(left, right, sample_rate, min_rms_db)
    l_stat["coverage"], r_stat["coverage"] = coverage
    if correlation is None:
        issues.append("undefined correlation (empty or constant channel)")
    elif abs(correlation) >= max_correlation:
        issues.append(f"possible duplicated/inverted audio (correlation={correlation:.6f})")

    for label, st in (("left", l_stat), ("right", r_stat)):
        if st["coverage"] < min_coverage:
            issues.append(f"{label}: active coverage {st['coverage']:.2%} < {min_coverage:.2%}")
        if st["samples"] == 0:
            issues.append(f"{label}: empty audio")
        if st["clipped"] > 0 or st["peak"] >= 1.0:
            issues.append(f"{label}: clipping detected ({st['clipped']} samples, peak={st['peak']})")
        if st["rms_dbfs"] < min_rms_db:
            issues.append(f"{label}: silent or too quiet ({st['rms_dbfs']} dBFS < {min_rms_db} dBFS)")

    silent_bars = []
    if bar_times and len(bar_times) >= 2:
        for idx, (t0, t1) in enumerate(zip(bar_times, bar_times[1:]), 1):
            i0 = max(0, min(n, round(t0 * sample_rate)))
            i1 = max(i0, min(n, round(t1 * sample_rate)))
            if i1 <= i0:
                continue
            ls = channel_stats(left[i0:i1], clip_threshold)
            rs = channel_stats(right[i0:i1], clip_threshold)
            if ls["rms_dbfs"] < -80.0 and rs["rms_dbfs"] < -80.0:
                silent_bars.append(idx)

    tail = None
    if end_sec is not None:
        cut = min(n, round(end_sec * sample_rate) + 512)
        if cut < n:
            r_tail = channel_stats(right[cut:], clip_threshold)["rms_dbfs"]
            tail = {
                "left_tail_rms_dbfs": channel_stats(left[cut:], clip_threshold)["rms_dbfs"],
                "right_tail_rms_dbfs": r_tail,
            }
            if max_right_tail_db is not None and r_tail > max_right_tail_db:
                issues.append(
                    f"right tail active past end_sec ({r_tail} dBFS > {max_right_tail_db} dBFS)"
                )

    return {
        "file": audio_path.name,
        "input_channels": channels,
        "correlation": correlation,
        "duration_s": round(duration, 4),
        "sample_rate": sample_rate,
        "left": l_stat,
        "right": r_stat,
        "silent_bars": silent_bars,
        "tail": tail,
        "issues": issues,
        "ok": not issues,
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("audio", type=Path, help="stereo audition audio (FLAC/WAV/MP3)")
    ap.add_argument("--sample-rate", type=int, default=44100)
    ap.add_argument("--min-rms-db", type=float, default=-55.0)
    ap.add_argument("--min-coverage", type=float, default=0.05, help="minimum active fraction per channel")
    ap.add_argument("--max-correlation", type=float, default=0.999, help="reject |Pearson r| at or above this limit")
    ap.add_argument("--sync-csv", type=Path)
    ap.add_argument("--frames-json", type=Path)
    ap.add_argument("--end-sec", type=float, help="optional projected score end for tail check")
    ap.add_argument("--max-right-tail-db", type=float, default=None, help="fail if right channel exceeds dBFS after end-sec")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    try:
        times = load_bar_times(args.sync_csv, args.frames_json, args.sample_rate)
        res = inspect_audition(
            args.audio, sample_rate=args.sample_rate, min_rms_db=args.min_rms_db,
            min_coverage=args.min_coverage, max_correlation=args.max_correlation,
            bar_times=times, end_sec=args.end_sec, max_right_tail_db=args.max_right_tail_db,
        )
    except (OSError, ValueError, subprocess.CalledProcessError, ArithmeticError) as e:
        res = {"file": args.audio.name, "ok": False, "issues": [str(e)]}
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2, allow_nan=False))
    else:
        status = "PASS" if res["ok"] else "FAIL"
        print(f"[{status}] {res['file']} channels={res.get('input_channels', '?')}")
        if "left" in res:
            print(f"  duration={res['duration_s']}s correlation={res['correlation']}")
            for key in ("left", "right"):
                st = res[key]
                print(f"  {key} peak={st['peak_dbfs']}dB rms={st['rms_dbfs']}dB "
                      f"clip={st['clipped']} coverage={st['coverage']:.2%}")
        for msg in res["issues"]:
            print("  ERROR:", msg)
    sys.exit(0 if res["ok"] else 1)


if __name__ == "__main__":
    main()
