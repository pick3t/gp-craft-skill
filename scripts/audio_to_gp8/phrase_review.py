"""Offline A/B phrase renderer. Only numeric musical data enters the diagrams."""

import base64
import io
import json
import math
import re
import subprocess
import wave
from pathlib import Path

import numpy as np

SR = 22050
RATES = (1, 0.75, 0.5)
TECH = {
    "Bend": "推弦",
    "Slide": "滑音",
    "H-P": "击勾弦",
    "Vibrato": "揉弦",
    "Harmonic": "泛音",
    "PM": "闷音",
    "DeadNote": "哑音",
    "Tremolo": "轮拨",
}
VOTES = ("A", "B", "both_right", "both_wrong", "unsure", "equal")


def pitch(event, time):
    points = event.get("pitch_curve") or [[event["onset_sec"], 0]]
    t, c = np.asarray(points, float).T
    return event["sounding_pitch"] + np.interp(time, t, c) / 100


def window(options, streams, duration):
    """Select each flank once for both sides. Keep chords and fast runs intact."""
    lo = min(e["onset_sec"] for e in options)
    hi = max(e["offset_sec"] for e in options)
    if not 0 <= lo < hi <= duration + 1 / SR or hi - lo > 12:
        raise ValueError("target outside recording or longer than 12 seconds")
    flanks = [[], []]
    for side, events in enumerate(streams):
        target = options[side]
        for event in events:
            t = event["onset_sec"]
            if not lo - 4 < t < hi + 4 or not event.get("attack", True):
                continue
            if any(
                event.get(k) != target.get(k) for k in ("track_id", "staff", "voice", "instrument")
            ):
                continue
            if event.get("string") not in range(1, 7) or event.get("fret") is None:
                continue
            if t < lo and event["offset_sec"] > t:
                flanks[0].append((side, dict(event, offset_sec=min(lo, event["offset_sec"]))))
            elif t >= hi and event["offset_sec"] > t:
                flanks[1].append((side, event))

    def flank(after, span):
        edge = hi if after else lo
        groups = [[], []]
        for side, event in flanks[after]:
            t = event["onset_sec"]
            inside = t - edge < span if after else edge - t <= span
            if inside:
                groups[side].append(event)

        # Prefer enough distinct attacks, then fewer extra notes and a smaller gap.
        # Never splice together duplicate transcriptions of the same attack.
        def rank(group):
            gaps = sorted({abs(e["onset_sec"] - edge) for e in group})
            count = len(gaps)
            return (
                min(count, 3 if after else 5),
                -max(0, count - (4 if after else 6)),
                -(gaps[0] if gaps else span),
            )

        return max(groups, key=rank)

    # Dense runs need less time than long bends and rests. Seek both edges
    # independently, keeping up to half a second on either side for the local loop.
    minimum = min(duration, max(2.5, hi - lo + 1))
    maximum = min(duration, max(4, minimum))
    preferred = min(maximum, max(minimum, 2.95 + hi - lo))

    def spans(after):
        available = duration - hi if after else lo
        limit = min(available, maximum - (hi - lo))
        values = [min(limit, 0.5)]
        while values[-1] < limit:
            values.append(min(limit, values[-1] + 0.05))
        spans = []
        for span in values:
            events = flank(after, span)
            n = len(events)
            missing = max(0, (2 if after else 3) - n)
            surplus = max(0, n - (4 if after else 6))
            # Do not cut the last attack off just as it starts.
            cut = after and any(hi + span - e["onset_sec"] < 0.045 for e in events)
            spans.append((span, 10 * missing + 0.12 * surplus + 0.3 * cut))
        return spans

    leads, tails = spans(0), spans(1)

    def cost(lead, tail):
        length = lead + hi - lo + tail
        return abs(length - preferred) + 0.6 * abs(lead - 0.55 * (lead + tail))

    choices = [
        (left + right + cost(a, b), a, b)
        for a, left in leads
        for b, right in tails
        if minimum - 1e-8 <= a + hi - lo + b <= maximum + 1e-8
    ]
    if choices:
        _, lead, tail = min(choices)
        length = min(duration, maximum, lead + hi - lo + tail)
    else:
        length = maximum
        lead = min(lo, (length - hi + lo) * 0.55)
    start = max(0, min(duration - length, lo - lead))
    context = flank(0, lo - start) + flank(1, start + length - hi)
    return start, length, lo, hi, sorted(context, key=lambda e: e["onset_sec"])


def ffmpeg(args, raw=None):
    result = subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-xerror",
            *args,
            "-map_metadata",
            "-1",
            "-ac",
            "1",
            "-ar",
            str(SR),
            "-f",
            "f32le",
            "pipe:1",
        ],
        input=raw,
        capture_output=True,
        check=True,
    )
    x = np.frombuffer(result.stdout, "<f4").astype(float)
    if not x.size or not np.isfinite(x).all():
        raise ValueError("empty or invalid clip")
    return x


def excerpt(path, start, length, channel=None):
    pan = [] if channel is None else ["-af", f"pan=mono|c0=c{int(channel)}"]
    data = ffmpeg(
        [
            "-protocol_whitelist",
            "file",
            "-ss",
            str(start),
            "-i",
            str(Path(path).resolve()),
            "-t",
            str(length),
            "-map",
            "0:a:0",
            *pan,
        ]
    )
    if abs(len(data) - round(length * SR)) > 2:
        raise ValueError("recording does not cover the selected phrase")
    return data


def stretch(x, rate):
    if rate == 1:
        return x
    return ffmpeg(
        ["-f", "f32le", "-ar", str(SR), "-ac", "1", "-i", "pipe:0", "-af", f"atempo={rate}"],
        np.asarray(x, "<f4").tobytes(),
    )


def render(event, time):
    """Use real sample time for phase, score time for envelope and pitch."""
    dt = time - event["onset_sec"]
    tags = event.get("articulation", [])
    midi = pitch(event, time)
    if "Vibrato" in tags:
        midi += 0.14 * np.sin(2 * np.pi * 5.8 * dt) * np.clip((dt - 0.07) * 5, 0, 1)
    phase = 2 * np.pi * np.cumsum(440 * np.exp2((midi - 69) / 12)) / SR
    env = np.clip(dt / (0.012 if "H-P" in tags else 0.004), 0, 1)
    env *= np.clip((event["offset_sec"] - time) / 0.018, 0, 1)
    env *= np.exp(-(12 if "PM" in tags else 1.6) * np.maximum(dt, 0))
    return env * (np.sin(phase) + 0.24 * np.sin(2 * phase) + 0.1 * np.sin(3 * phase))


def synth(events, time):
    out = np.zeros_like(time)
    for event in events:
        a, b = np.searchsorted(time, [event["onset_sec"], event["offset_sec"]])
        out[a:b] += render(event, time[a:b])
    return out


def normalize(clips, meter):
    """Match integrated level with common peak headroom, including stereo modes."""
    levels = [meter(x) for x in clips]
    if not np.isfinite(levels).all() or min(levels) <= -70:
        raise ValueError("silent or too short for loudness matching")
    matched = [x * 10 ** ((-20 - lu) / 20) for x, lu in zip(clips, levels)]
    gain = min(1, 0.88 / max(np.max(abs(c)) for c in matched))
    return [x * gain for x in matched]


def encoded(x):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as f:
        f.setparams((1 if x.ndim == 1 else x.shape[1], 2, SR, 0, "NONE", ""))
        f.writeframes(np.round(x * 32767).astype("<i2").tobytes())
    return "data:audio/wav;base64," + base64.b64encode(buf.getvalue()).decode()


def fit(clip, speed, n):
    samples = stretch(clip, speed)[:n].copy()
    if abs(len(samples) - n) > 0.1 * SR:
        raise ValueError("invalid stretched audio length")
    samples[:110] *= np.linspace(0, 1, 110)
    samples[-110:] *= np.linspace(1, 0, 110)
    return np.pad(samples, (0, n - len(samples)))


def soundtrack(mix, stem, context, options, start, meter, supplied=None):
    groups = []
    for speed in RATES:
        n = round(len(mix) / speed)

        original, isolated = fit(mix, speed, n), fit(stem, speed, n)
        if supplied is None:
            time = start + np.arange(n) * speed / SR
            common = synth(context, time)
            choices = [common + synth([event], time) for event in options]
            for x in choices:
                x[-110:] *= np.linspace(1, 0, 110)
        else:
            choices = [fit(x, speed, n) for x in supplied]
        groups.append([original, isolated, *choices])
    mono = normalize([x for group in groups for x in group], meter)
    clips = []
    for i in range(0, len(mono), 4):
        group = mono[i : i + 4]
        clips.extend(group)
        clips.extend(np.column_stack((group[0], choice)) for choice in group[2:])
    # The meter gates quiet blocks relative to the programme. Remeasure after matching.
    matched = normalize(clips, meter)
    return [[encoded(x) for x in matched[i : i + 6]] for i in range(0, len(matched), 6)]


def f0_track(stem):
    """Local normalized autocorrelation. Low periodicity is intentionally blank."""
    points = []
    taper = np.hanning(1536)
    for start in range(0, len(stem) - len(taper), 330):
        frame = stem[start : start + len(taper)]
        if np.max(abs(frame)) < 0.001:
            continue
        y = (frame - frame.mean()) * taper
        ac = np.fft.irfft(abs(np.fft.rfft(y, 4096)) ** 2)[:321]
        peaks = np.where((ac[1:-1] > ac[:-2]) & (ac[1:-1] > ac[2:]))[0] + 1
        peaks = peaks[(peaks >= 16) & (ac[peaks] > 0.45 * ac[0])]
        if peaks.size:
            lag = peaks[np.argmax(ac[peaks])]
            left, mid, right = ac[lag - 1 : lag + 2]
            lag += 0.5 * (left - right) / (left - 2 * mid + right)
            points.append(((start + 768) / SR, 69 + 12 * math.log2(SR / lag / 440)))
    return points


def caption(event):
    if event is None:
        return "音高未检出"
    midi = float(event["sounding_pitch"])
    note = round(midi)
    name = "C C♯ D D♯ E F F♯ G G♯ A A♯ B".split()[note % 12]
    label = f"{name}{note // 12 - 1} ({440 * 2 ** ((midi - 69) / 12):.1f} Hz)"
    for tag, text in TECH.items():
        if tag in event.get("articulation", []):
            label += " · " + text
            if tag == "Bend" and event.get("pitch_curve"):
                cents = [c for _, c in event["pitch_curve"]]
                label += f" {max(cents, key=abs) / 100:+.2g} 半音" if any(cents) else ""
    return label


def figure(phrase, start, length, lo, hi, f0, bounds, width):
    low, high = bounds

    def x(t):
        return 48 + (t - start) / length * width

    def y(m):
        return 71 - 62 * (m - low) / (high - low)

    def row(s):
        return 93 + (s - 1) * 17

    svg = [
        f'<svg viewBox="0 0 {width + 68} 203" aria-label="TAB / F0" data-width="{width}">',
        f'<rect class="band" x="{x(lo):.3f}" y="2" width="{x(hi) - x(lo):.3f}" height="188" rx="3"/>',
        '<text x="6" y="20">F0</text><text x="6" y="81">TAB</text>',
    ]
    for tick in range(0, int(length * 2) + 1):
        p = x(start + tick / 2)
        svg.append(
            f'<path class="grid" d="M{p:.2f} 3V189"/>'
            f'<text class="tick" x="{p:.2f}" y="201">{tick / 2:g}s</text>'
        )
    for string in range(1, 7):
        svg.append(
            f'<path class="string" d="M48 {row(string)}h{width}"/>'
            f'<text x="27" y="{row(string) + 4}">{string}</text>'
        )
    svg.extend(
        f'<circle cx="{x(start + t):.2f}" cy="{y(m):.2f}" r="2"/>'
        for t, m in f0
        if low <= m <= high
    )
    marks = []
    for event, focus in phrase:
        a = max(start, event["onset_sec"])
        b = min(start + length, event["offset_sec"])
        if b <= a:
            continue
        t = (
            np.linspace(a, b, max(2, math.ceil((b - a) * 75)))
            if event.get("pitch_curve")
            else [a, b]
        )
        points = " ".join(f"{x(u):.2f},{y(v):.2f}" for u, v in zip(t, pitch(event, t)))
        kind = "focus" if focus else "context"
        svg.append(f'<polyline class="{kind}" points="{points}"/>')
        if event.get("string") in range(1, 7) and event.get("fret") is not None:
            fret = int(event["fret"])
            pos = x(a)
            marks.append(
                f'<g class="fret {kind}" transform="translate({pos:.2f} {row(event["string"])})">'
            )
            if focus:
                marks.append('<rect x="-14" y="-9" width="28" height="18" rx="5"/>')
            marks.append(f'<text y="5">{fret}</text></g>')
    svg.append(
        '<g class="playhead" transform="translate(48 0)"><path d="M0 3V189"/>'
        '<path d="M-5 2H5L0 9Z"/></g>'
    )
    svg.extend(marks)
    svg.append("</svg>")
    return "".join(svg)


def card(index, total, start, length, lo, hi, stem, phrases, targets, *, estimated=False):
    f0 = f0_track(stem)
    pitches = []
    width = 960
    for phrase in phrases:
        last = {}
        for e, focus in sorted(phrase, key=lambda p: p[0]["onset_sec"]):
            pitches.extend(pitch(e, [t for t, _ in e.get("pitch_curve", [])] or [e["onset_sec"]]))
            s, t = e.get("string"), e["onset_sec"]
            if s in last:
                gap = t - last[s][0]
                if gap > 0:
                    width = max(
                        width, math.ceil(length * (25 if focus or last[s][1] else 20) / gap)
                    )
            last[s] = t, focus
    if not pitches:
        pitches = [m for _, m in f0] or [60]
    bounds = min(pitches) - 3, max(pitches) + 3
    width = min(width, 4000)
    graphs = "".join(figure(group, start, length, lo, hi, f0, bounds, width) for group in phrases)
    tags = []
    for name, e in zip("AB", targets):
        duration = (
            f" · {(e['offset_sec'] - e['onset_sec']) * 1000:.0f} ms" if e and not estimated else ""
        )
        tags.append(f"<span><b>{name}</b> {caption(e)}{duration}</span>")
    a, b = lo - start, hi - start
    return f'''<section data-card="{index}" data-start="{a:.8f}" data-end="{b:.8f}" data-length="{length:.8f}">
<div class="heading"><h2>{index + 1:02d} / {total:02d}</h2>
<strong>目标对比区　{a:.2f}–{b:.2f} s</strong><span>全段 {length:.2f} s</span></div>
<div class="pitches">{"".join(tags)}</div>
<div class="players" role="group" aria-label="音源"></div>
<div class="transport"><button class="play">播放</button><output>0.00 s</output>
<div class="rates" role="group" aria-label="保调变速"></div><div class="loops" role="group" aria-label="循环"></div></div>
<div class="panels"><div class="labels"><b>A</b><b>B</b></div>
<div class="scroll"><div class="graphs" style="--min:{round(width * 0.85)}px">{"".join(graphs)}</div></div></div>
<div class="vote" role="group" aria-label="投票"></div><p class="result"></p><p class="error" role="alert"></p></section>'''


def page(review_id, cards, assets, *, legacy=False, controls=True, estimated=False, stem=True):
    if not re.fullmatch("[a-f0-9]{24,32}", review_id):
        raise ValueError("invalid review id")
    template = Path(__file__).with_name("review.html").read_text(encoding="utf-8")
    rule = (
        "每页除争议题外，另含 1–2 道 A/B 相同的一致抽查题（用于检验双源是否<strong>共同出错</strong>）。"
        if controls
        else "A/B 也可能相同。请留意两个版本是否共同出错。"
    )
    note = "音频模式按复核区间标记，音高与 TAB 为单声部估计。" if estimated else ""
    if not stem:
        note += "未提供独立分轨，灰点取自原曲。"
        template = template.replace("分轨 F0 估计", "原曲 F0 估计")
    return (
        template.replace("@@ID@@", review_id)
        .replace("@@LEGACY@@", json.dumps(legacy))
        .replace("@@STEM@@", json.dumps(stem))
        .replace("@@RULE@@", rule)
        .replace("@@NOTE@@", note)
        .replace("@@CARDS@@", "\n".join(cards))
        .replace("@@DATA@@", json.dumps(assets))
    )
