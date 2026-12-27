"""Host checks and review queue. Acoustic agreement is not ground-truth accuracy."""

import hashlib
import json
from bisect import bisect_right
from pathlib import Path
from zipfile import ZipFile

from ..audition_check import inspect_audition
from ..gp8_validate import Audit, parser
from .common import RATE, SEEDS, digest, read_json, verify_job, write_json
from .media import command


def uncertain_regions(grid, diagnostics, expression, refinement, adaptation, roles):
    frames = grid["frames"]
    rows = {}

    def flag(index, reason, **details):
        if 0 <= index < len(frames) - 1:
            item = rows.setdefault(
                index,
                dict(
                    first_bar=index + 1,
                    start_s=frames[index] / RATE,
                    end_s=frames[index + 1] / RATE,
                    reasons=[],
                ),
            )
            if reason not in item["reasons"]:
                item["reasons"].append(reason)
            item.update(details)

    flag(0, "downbeat_phase")
    if grid["pickup_q"]:
        flag(0, "pickup")
    for i, _, value, prob in diagnostics["lowest"][:10]:
        flag(i, "low_relative_support", mean_support=value, periodicity=prob)
    for name in (
        "thin_tone_candidates",
        "unpitched_candidates",
        "triplet_candidates",
        "ornament_cues",
    ):
        for event in expression[name]:
            t = event["time"] if isinstance(event, dict) else event
            flag(bisect_right(frames, round(t * RATE)) - 1, name)
    for entry in refinement["octaves"]:
        flag(bisect_right(grid["bar"], entry["tick"]) - 1, "octave")
    if grid["duration"] - frames[-1] / RATE > 0.05:
        flag(len(frames) - 2, "check_tail", end_s=grid["duration"])
    checks = ["instrument_roles", "string_positions", "palm_mutes", "pitch_curves"]
    if not roles["bass"]["use"]:
        checks.append("weak_or_absent_bass")
    if not roles["guitar"]["use"]:
        checks.append("weak_or_absent_guitar")
    if adaptation["density"]["rapid"]:
        checks.append("rapid_legato_and_swing")
    if grid["pulse_choice"]["decision"] in ("ambiguous", "insufficient"):
        checks.append("half_double_tempo")
    return dict(
        regions=list(rows.values()),
        checks=checks,
        ornaments=expression["ornament_cues"],
        possible_harmonics=expression["thin_tone_candidates"],
        tuplets=expression["triplet_candidates"],
        octave_review=refinement["octaves"],
        fade_review=grid["tail_check"],
    )


def readback(path):
    return json.loads(command(["node", str(Path(__file__).with_name("readback.cjs")), str(path)]))


def finish(job, codecs, code):
    timeline = verify_job(job)
    if (
        digest(job / "input/timeline.json") != read_json(job / "receipt.json")["timeline_sha256"]
        or read_json(job / "code.json") != code
    ):
        raise ValueError("input receipt or code changed since preparation")
    work, out = job / "work", job / "out"

    def read(name):
        return read_json(work / (name + ".json"))

    gp = out / "draft.gp"
    grid = read("grid")
    opts = parser().parse_args(
        [
            "--strict",
            "--linear",
            "--independent",
            "--audio-seconds",
            str(timeline["duration_s"]),
            str(gp),
        ]
    )
    audit = Audit(gp, opts).run(gp)
    if audit["status"] != "PASS":
        raise ValueError(f"strict host validation failed: {audit['issues']}")
    with ZipFile(gp) as archive:
        if (
            hashlib.sha256(archive.read("Content/Assets/backing.mp3")).hexdigest()
            != timeline["backing_sha256"]
        ):
            raise ValueError("embedded recording differs from the prepared backing")
    actual = readback(gp)
    rt = read("roundtrip")
    expected = [dict(name=k, attacks=n) for k, n in zip(rt["parts"], rt["recovered_attacks"])]
    if (
        len(expected) != len(rt["parts"])
        or actual["tracks"] != expected
        or actual["bars"] != audit["bars"]
        or audit["bars"] != len(grid["frames"]) - 1
    ):
        raise ValueError(f"alphaTab and GPIF disagree: {actual}, expected {expected}")
    listen = inspect_audition(
        out / "audition.flac",
        bar_times=[x / RATE for x in grid["frames"]],
        end_sec=grid["frames"][-1] / RATE,
    )
    if not listen["ok"] or listen["left"]["samples"] != timeline["frames"]:
        raise ValueError(f"audition check failed: {listen}")
    analysis = {
        k: read(k) for k in ("polyphony", "refinement", "adaptation", "expression", "diagnostics")
    }
    roles = read("inventory")["roles"]
    review = uncertain_regions(
        grid,
        analysis["diagnostics"],
        analysis["expression"],
        analysis["refinement"],
        analysis["adaptation"],
        roles,
    )
    write_json(out / "uncertain_regions.json", review)
    write_json(
        out / "timeline.json",
        dict(
            timeline,
            bar_frames=grid["frames"],
            bar_bpm=grid["bpm"],
            meters=grid["meters"],
            pickup_quarters=grid["pickup_q"],
        ),
    )
    write_json(
        out / "pipeline_manifest.json",
        dict(
            input=timeline,
            output=gp.name,
            sha256=digest(gp),
            code=code,
            seeds=SEEDS,
            models=dict(core=read("core"), basicpitch=read("basicpitch"), density=read("density")),
            activity=roles,
            tracks=expected,
            timings=read("elapsed"),
            analysis=analysis,
            rhythm={k: v for k, v in grid.items() if k != "grid"},
            fingering=read("score")["fingering"],
            validation=dict(
                structure=audit,
                readback=rt,
                alphaTab=actual,
                audition=listen,
                codec_frames=codecs,
                native_gp8_ui_tested=False,
            ),
        ),
    )
