"""Create private, offline A/B ballots from paired events or synchronized renders."""

import secrets
from bisect import bisect_left, bisect_right

import numpy as np

from .common import digest, read_json, write_json
from .frets import TUNING
from .media import ffmpeg
from .phrase_review import (
    SR,
    VOTES,
    card,
    excerpt,
    f0_track,
    page,
    pitch,
    soundtrack,
    window,
)


def loudness(samples):
    """FFmpeg's gated programme loudness, with no intermediate files."""
    raw = ffmpeg(
        "-f",
        "f32le",
        "-ac",
        "1" if samples.ndim == 1 else "2",
        "-ar",
        str(SR),
        "-i",
        "pipe:0",
        "-af",
        "ebur128=metadata=1,ametadata=print:key=lavfi.r128.I:file=-",
        "-f",
        "null",
        "-",
        data=np.asarray(samples, "<f4").tobytes(),
    )
    if b"lavfi.r128.I=" not in raw:
        raise ValueError("cannot measure clip loudness")
    return float(raw.rsplit(b"=", 1)[1])


def guitar_events(path):
    """Absolute seconds, one-based high-to-low string numbers, pitch in cents."""
    data = read_json(path)
    events = data["events"] if isinstance(data, dict) else data
    notes = []
    for e in events:
        if e.get("instrument", "guitar") != "guitar" or not e.get("attack", True):
            continue
        if not (
            0 <= e["onset_sec"] < e["offset_sec"]
            and e["string"] in range(1, 7)
            and e["fret"] in range(37)
            and 0 <= e["sounding_pitch"] <= 127
        ):
            raise ValueError("invalid guitar event")
        notes.append(e)
    return sorted(notes, key=lambda e: e["onset_sec"])


def questions(streams, regions, limit):
    """One audible difference per review interval, plus up to two genuine agreements."""
    matches, checks = [], []
    other = sorted(streams[1], key=lambda e: e["onset_sec"])
    onsets = [e["onset_sec"] for e in other]
    paired = set()
    for a in streams[0]:
        t = a["onset_sec"]
        candidates = [
            b
            for b in other[bisect_left(onsets, t - 0.08) : bisect_right(onsets, t + 0.08)]
            if id(b) not in paired
        ]
        if not candidates:
            continue
        b = min(
            candidates,
            key=lambda e: (
                e.get("track_id") != a.get("track_id"),
                abs(e["onset_sec"] - t),
                abs(e["sounding_pitch"] - a["sounding_pitch"]),
            ),
        )
        paired.add(id(b))
        points = np.linspace(min(t, b["onset_sec"]), max(a["offset_sec"], b["offset_sec"]), 51)
        diff = float(np.max(abs(pitch(a, points) - pitch(b, points))))
        mismatch = set(a.get("articulation", [])) != set(b.get("articulation", []))
        start = abs(b["onset_sec"] - t)
        release = abs(b["offset_sec"] - a["offset_sec"])
        if diff >= 0.5 or mismatch or start > 0.05 or release > 0.08:
            matches.append((max(diff, float(mismatch), start / 0.05, release / 0.08), [a, b]))
        elif a["string"] == b["string"] and a["fret"] == b["fret"]:
            checks.append([a, b])
    chosen = []
    for lo, hi in regions:
        eligible = [
            (score, pair)
            for score, pair in matches
            if lo <= pair[0]["onset_sec"] < hi and (pair, False) not in chosen
        ]
        if eligible:
            chosen.append((max(eligible, key=lambda m: m[0])[1], False))
    rng = secrets.SystemRandom()
    rng.shuffle(checks)
    controls = []
    quota = min(2, limit - int(bool(chosen)))
    for pair in checks:
        if len(controls) >= quota:
            break
        if all(
            abs(pair[0]["onset_sec"] - p[0]["onset_sec"]) >= 1.25
            for p, _ in chosen[:limit] + controls
        ):
            controls.append((pair, True))
    result = chosen[: limit - len(controls)] + controls
    if not result:
        raise ValueError("no aligned guitar attacks in the review intervals")
    rng.shuffle(result)
    return result


def estimate(samples, start, lo, hi):
    """Audio-only compatibility mode. Never claim an inferred position was notated."""
    events = []
    for offset, midi in f0_track(samples):
        t = start + offset
        note = round(midi)
        if not 40 <= note <= 88:
            continue
        if events and events[-1]["sounding_pitch"] == note and t - events[-1]["offset_sec"] < 0.04:
            events[-1]["offset_sec"] = t + 0.008
        else:
            string = max(i for i, base in enumerate(TUNING) if base <= note)
            events.append(
                dict(
                    onset_sec=t - 0.007,
                    offset_sec=t + 0.008,
                    sounding_pitch=note,
                    string=6 - string,
                    fret=note - TUNING[string],
                )
            )
    phrase = []
    for e in events:
        if e["offset_sec"] - e["onset_sec"] < 0.04:
            continue
        focus = e["onset_sec"] < hi and e["offset_sec"] > lo
        phrase.append((e, focus))
    target = max(
        (e for e, f in phrase if f),
        key=lambda e: min(hi, e["offset_sec"]) - max(lo, e["onset_sec"]),
        default=None,
    )
    return phrase, target


def cards(job, alternate, destination, *, right=False, limit=10, events=None, stem=None):
    """JSON pairs use one common phrase. An audio alternate retains the supplied renders."""
    regions = read_json(job / "out/uncertain_regions.json")["regions"]
    if limit < 1 or not regions:
        raise ValueError("select at least one review region")
    intervals = [(float(r["start_s"]), float(r["end_s"])) for r in regions]
    duration = read_json(job / "input/timeline.json")["duration_s"]
    if any(not 0 <= lo < hi <= duration + 1 / SR for lo, hi in intervals):
        raise ValueError("invalid review interval")
    first = job / "out/audition.flac"
    if stem is None:
        default = job / "work/stems/guitar.wav"
        core = job / "work/core.json"
        separated = not core.exists() or read_json(core).get("separation", True)
        stem = default if default.is_file() and separated else None
    streams = None
    if alternate.suffix.lower() == ".json":
        if right:
            raise ValueError("--right requires an audio alternate")
        streams = [
            guitar_events(events or job / "out/guitar_events.json"),
            guitar_events(alternate),
        ]
        selected = questions(streams, intervals, limit)
    else:
        if events:
            raise ValueError("--events requires a JSON alternate")
        selected = [([dict(onset_sec=a, offset_sec=b)] * 2, False) for a, b in intervals[:limit]]
    rows, assets, mapping, answers = [], [], {}, {}
    for idx, (options, control) in enumerate(selected):
        swap = secrets.randbelow(2)
        mapping[idx + 1] = "B" if swap else "A"
        names = ["初稿", "备选"][:: (-1 if swap else 1)]
        answers[idx] = dict(A=names[0], B=names[1], agreement=control)
        if streams:
            start, length, lo, hi, context = window(options, streams, duration)
            if not context:
                raise ValueError("no surrounding guitar notes for this target")
        else:
            lo, hi = intervals[idx]
            length = min(duration, max(hi - lo + 1, min(4, hi - lo + 2.95)))
            start = max(0, min(duration - length, lo - 0.55 * (length - hi + lo)))
            context = []
        original = excerpt(first, start, length, 0)
        isolated = excerpt(stem, start, length) if stem else original
        supplied = None
        if streams:
            targets = options[:: (-1 if swap else 1)]
            phrases = [[(e, False) for e in context] + [(target, True)] for target in targets]
        else:
            supplied = [
                excerpt(first, start, length, 1),
                excerpt(alternate, start, length, 1 if right else None),
            ]
            if swap:
                supplied.reverse()
            phrases, targets = zip(*(estimate(x, start, lo, hi) for x in supplied))
        n = min(len(original), len(isolated))
        rows.append(
            card(
                idx,
                len(selected),
                start,
                n / SR,
                lo,
                hi,
                isolated[:n],
                phrases,
                targets,
                estimated=not streams,
            )
        )
        assets.append(
            soundtrack(original[:n], isolated[:n], context, targets, start, loudness, supplied)
        )
    token = secrets.token_hex(12)
    destination.mkdir(mode=0o700, parents=True, exist_ok=False)
    html = destination / "review.html"
    html.write_text(
        page(
            token,
            rows,
            assets,
            legacy=True,
            controls=any(c for _, c in selected),
            estimated=not streams,
            stem=stem is not None,
        ),
        encoding="utf-8",
    )
    key = dict(id=token, draft=mapping, review_id=token, cards=answers, review_sha256=digest(html))
    private = destination / "private.json"
    write_json(private, key)
    private.chmod(0o400)


def reveal(key, ballot):
    """Accept the existing one-based mapping and the original array ballot format."""
    votes = ballot.get("votes")
    if (
        key["id"] != ballot.get("id")
        or not isinstance(votes, list)
        or len(votes) != len(key["draft"])
    ):
        raise ValueError("missing votes or incorrect review")
    aliases = {"相同": "equal", "无法判断": "unsure"}
    out = []
    for idx, value in enumerate(votes, 1):
        if not isinstance(value, str):
            raise ValueError("invalid vote")
        vote = aliases.get(value, value)
        if vote not in VOTES:
            raise ValueError("invalid vote")
        original = key["draft"][str(idx)]
        out.append(
            dict(
                card=idx,
                vote=vote,
                draft=original,
                chosen=(
                    ("draft" if vote == original else "alternate") if vote in ("A", "B") else None
                ),
            )
        )
    return out
