#!/usr/bin/env python3
"""Verify stereo audition audio (L=original, R=synth): peak/clipping, RMS, and bar activity.

Pure Python 3.9+ standard library + ffmpeg CLI.
"""
import argparse
import array
import csv
import json
import math
import subprocess
import sys
from pathlib import Path


def decode_stereo_f32(path: Path, sample_rate: int = 44100):
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-i",
        str(path),
        "-f",
        "f32le",
        "-ac",
        "2",
        "-ar",
        str(sample_rate),
        "-",
    ]
    raw = subprocess.check_output(cmd)
    samples = array.array("f")
    samples.frombytes(raw)
    if sys.byteorder != "little":
        samples.byteswap()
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
):
    left, right, n = decode_stereo_f32(audio_path, sample_rate)
    duration = n / sample_rate
    l_stat = channel_stats(left, clip_threshold)
    r_stat = channel_stats(right, clip_threshold)
    issues = []

    for label, st in (("left", l_stat), ("right", r_stat)):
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
    ap.add_argument("--sync-csv", type=Path)
    ap.add_argument("--frames-json", type=Path)
    ap.add_argument("--end-sec", type=float, help="optional projected score end for tail check")
    ap.add_argument("--max-right-tail-db", type=float, default=None, help="fail if right channel exceeds dBFS after end-sec")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    times = load_bar_times(args.sync_csv, args.frames_json, args.sample_rate)
    res = inspect_audition(
        args.audio,
        sample_rate=args.sample_rate,
        min_rms_db=args.min_rms_db,
        bar_times=times,
        end_sec=args.end_sec,
        max_right_tail_db=args.max_right_tail_db,
    )
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        status = "PASS" if res["ok"] else "FAIL"
        print(
            f"[{status}] {res['file']} dur={res['duration_s']}s "
            f"L(peak={res['left']['peak_dbfs']}dB rms={res['left']['rms_dbfs']}dB clip={res['left']['clipped']}) "
            f"R(peak={res['right']['peak_dbfs']}dB rms={res['right']['rms_dbfs']}dB clip={res['right']['clipped']})"
        )
        for msg in res["issues"]:
            print("  ERROR:", msg)
    sys.exit(0 if res["ok"] else 1)


if __name__ == "__main__":
    main()
