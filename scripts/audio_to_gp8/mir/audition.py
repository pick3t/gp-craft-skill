"""Round-trip the actual GPIF. No stems or original samples enter the synthesis path."""

import time
import zipfile
from collections import Counter
from fractions import Fraction
from xml.etree import ElementTree as ET

import numpy as np
import scipy.signal as ss
import soundfile as sf
from scipy.ndimage import gaussian_filter1d

from ...gp8_validate import duration
from ..common import SEEDS, read_json, write_json

rate = 44100
rng = np.random.default_rng(SEEDS["audition"])


def readback():
    with zipfile.ZipFile("../out/draft.gp") as z:
        g = ET.fromstring(z.read("Content/score.gpif"))
    auto = g.findall("MasterTrack/Automations/Automation")
    padding = int(g.findtext("BackingTrack/FramePadding", "0"))
    sync = [
        (int(a.findtext("Value/FrameOffset")) - padding, float(a.findtext("Value/ModifiedTempo")))
        for a in auto
        if a.findtext("Type") == "SyncPoint"
    ]
    lookup = {
        k: {e.get("id"): e for e in g.findall(k + "s/" + k)}
        for k in ("Bar", "Voice", "Beat", "Note", "Rhythm")
    }
    tr = g.findall("Tracks/Track")
    kit = [
        int(a.findtext("OutputMidiNumber")) for a in tr[-1].findall("InstrumentSet//Articulation")
    ]
    data = [[] for _ in tr]
    carry = {}
    audits = Counter()
    density = []
    for i, m in enumerate(g.findall("MasterBars/MasterBar")):
        base, tempo = sync[i]

        def stamp(q):
            return base + round(rate * float(q) * 60 / tempo)

        for ti, id in enumerate(m.findtext("Bars").split()):
            bar = lookup["Bar"][id]
            ref = bar.findtext("Voices").split()[0]
            voice = lookup["Voice"][ref]
            q = Fraction(0)
            ids = voice.findtext("Beats").split()
            density.append(len(ids))
            for idx in ids:
                beat = lookup["Beat"][idx]
                dur = duration(lookup["Rhythm"][beat.find("Rhythm").get("ref")])
                a, b = stamp(q), stamp(q + dur)
                q += dur
                dyn = beat.findtext("Dynamic", "MF")
                vel = [31, 44, 56, 69, 80, 93, 106, 118][
                    "PPP PP P MP MF F FF FFF".split().index(dyn)
                ]
                strings = set()
                wheel = {
                    prop.get("name"): prop[0].text
                    for prop in beat.findall("Properties/Property")
                    if prop.get("name", "").startswith("WhammyBar") and len(prop)
                }
                for key in beat.findtext("Notes", "").split():
                    item = lookup["Note"][key]
                    ps = {
                        p.get("name"): p[0].text if len(p) else None
                        for p in item.findall("Properties/Property")
                    }
                    p = int(ps["Midi"])
                    if tr[ti].findtext("InstrumentSet/Type") == "drumKit":
                        if kit[int(item.findtext("InstrumentArticulation"))] != p:
                            raise ValueError("GP readback failed: incorrect drum articulation")
                    if "String" in ps:
                        s = int(ps["String"])
                        tuning = (
                            tr[ti]
                            .findtext('Staves/Staff/Properties/Property[@name="Tuning"]/Pitches')
                            .split()
                        )
                        if (
                            not 0 <= s < len(tuning)
                            or int(tuning[s]) + int(ps["Fret"]) != p
                            or s in strings
                        ):
                            raise ValueError(
                                "GP readback failed: invalid string, duplicate string or pitch mismatch"
                            )
                        strings.add(s)
                    tie = item.find("Tie")
                    token = (ti, p, ps.get("String"))
                    if tie is not None and tie.get("destination") == "true":
                        note = carry.pop(token)
                        if abs(note["b"] - a) > 1:
                            raise ValueError(
                                "GP readback failed: tie does not meet its destination"
                            )
                        note["b"] = b
                        audits["ties"] += 1
                    else:
                        if token in carry:
                            raise ValueError("GP readback failed: duplicate tie origin")
                        note = dict(
                            a=a,
                            b=b,
                            p=p,
                            vel=vel,
                            string=ps.get("String"),
                            fret=ps.get("Fret"),
                            curve=[],
                            vib=item.findtext("Vibrato"),
                            pm="PalmMuted" in ps,
                            hopo="HopoDestination" in ps,
                        )
                        data[ti].append(note)
                    if "Slide" in ps:
                        note["slide"] = True
                    if tie is not None and tie.get("origin") == "true":
                        carry[token] = note
                    if "WhammyBar" in wheel:
                        for key, off in (
                            ("Origin", "OriginOffset"),
                            ("Middle", "MiddleOffset1"),
                            ("Middle", "MiddleOffset2"),
                            ("Destination", "DestinationOffset"),
                        ):
                            t = a + round((b - a) * float(wheel["WhammyBar" + off]) / 100)
                            note["curve"].append(
                                [t, float(wheel["WhammyBar" + key + "Value"]) / 50]
                            )
                    if "Bended" in ps:
                        for key, offset in [
                            ("Origin", "OriginOffset"),
                            ("Middle", "MiddleOffset1"),
                            ("Middle", "MiddleOffset2"),
                            ("Destination", "DestinationOffset"),
                        ]:
                            note["curve"].append(
                                [
                                    a + round((b - a) * float(ps["Bend" + offset]) / 100),
                                    float(ps["Bend" + key + "Value"]) / 50,
                                ]
                            )
                    audits["notes"] += 1
                audits["beats"] += 1
            if i + 1 < len(sync):
                if abs(stamp(q) - sync[i + 1][0]) > 1:
                    raise ValueError("GP readback failed: bar does not end on the next sync point")
            audits["voices"] += 1
    if carry:
        raise ValueError("GP readback failed: unclosed tie")
    for track, group in zip(tr, data):
        if track.findtext("Name") not in ("Lead Guitar", "Rhythm Guitar", "Bass"):
            continue
        free = {}
        for n in group:
            string = n["string"]
            if n["a"] < free.get(string, 0) - 1:
                raise ValueError("GP readback failed: overlapping notes on one string")
            free[string] = n["b"]
        for n, nx in zip(group, group[1:]):
            if n.get("slide"):
                n["to"] = nx["p"]
    return data, dict(
        parts=[track.findtext("Name") for track in tr],
        counts=dict(audits),
        recovered_attacks=[len(x) for x in data],
        density_max=max(density),
        tie_errors=0,
        same_string_collisions=0,
    )


def noise(t, lo, hi):
    f = ss.butter(2, [lo, hi], fs=rate, btype="bandpass", output="sos")
    z = ss.sosfilt(f, rng.standard_normal(len(t)))
    return z / (np.std(z) + 1.0e-7)


def drum(p):
    decay = {36: 0.067, 38: 0.081, 42: 0.035, 46: 0.125, 49: 0.45, 57: 0.37, 51: 0.21}
    tau = decay.get(p, 0.122)
    t = np.arange(round(rate * tau * 6)) / rate
    env = (1 - np.exp(-t * 2600)) * np.exp(-t / tau)
    if p == 36:
        y = np.sin(2 * np.pi * (58 * t + 1.7 * (1 - np.exp(-53 * t)))) + 0.20 * noise(
            t, 600, 2700
        ) * np.exp(-190 * t)
        return 0.81 * env * y
    if p == 38:
        y = 0.77 * noise(t, 240, 12700) + 0.73 * np.sin(
            2 * np.pi * (201 * t + 0.84 * (1 - np.exp(-60 * t)))
        ) * np.exp(-16 * t)
        return 0.42 * env * y
    if p in [43, 47, 50]:
        return (
            0.73
            * env
            * (
                np.sin(2 * np.pi * ((98 + 10 * (p - 43)) * t + 0.84 * (1 - np.exp(-60 * t))))
                + 0.27 * noise(t, 220, 5500) * np.exp(-20 * t)
            )
        )
    return (
        (0.105 if p in (42, 46) else 0.125)
        * env
        * (0.75 * noise(t, 6300, 15000) + 0.31 * noise(t, 2300, 9100))
    )


def synth(n, ti):
    if ti == 4:
        return drum(n["p"])
    p = n["p"]
    hold = (n["b"] - n["a"]) / rate
    release = [0.029, 0.018, 0.115, 0.024][ti]
    t = np.arange(round((hold + release * 5) * rate)) / rate
    cents = np.zeros_like(t)
    if n["curve"]:
        a, b = zip(*n["curve"])
        cents = np.interp(t * rate + n["a"], a, b)
    if n["vib"]:
        cents += (
            (0.24 if n["vib"] == "Wide" else 0.135)
            * np.sin(2 * np.pi * 5.8 * t)
            * np.clip((t - 0.072) * 5, 0, 1)
        )
    if "to" in n:
        cents += (n["to"] - p) * np.clip(1 - (hold - t) / 0.074, 0, 1)
    phi = 2 * np.pi * np.cumsum(440 * np.exp2((p + cents - 69) / 12)) / rate
    env = np.exp(-np.maximum(0, t - hold) / release) * np.minimum(
        1, t / [0.003, 0.003, 0.016, 0.003][ti]
    )
    if ti == 0:
        wave = (
            np.sin(phi)
            + 0.34 * np.sin(2 * phi + 0.2)
            + 0.215 * np.sin(3 * phi + 0.41)
            + 0.11 * np.sin(4 * phi)
            + 0.11 * np.sin(5 * phi)
        )
        y = 0.36 * np.tanh(1.9 * wave) * (0.63 + 0.37 * np.exp(-4.4 * t))
        if n["pm"]:
            y *= np.exp(-t * 12)
        if not n["hopo"]:
            y += 0.038 * rng.standard_normal(len(t)) * np.exp(-125 * t)
    elif ti == 1:
        a = (
            np.sin(phi)
            + 0.55 * np.sin(2 * phi)
            + 0.41 * np.sin(3 * phi)
            + 0.23 * np.sin(4 * phi)
            + 0.16 * np.sin(5 * phi)
            + 0.11 * np.sin(7 * phi)
        )
        y = 0.18 * np.tanh(2.1 * a) * (0.68 + 0.32 * np.exp(-5 * t))
        if n["pm"]:
            y *= np.exp(-13 * t)
    elif ti == 2:
        y = 0.172 * np.sin(phi + 0.64 * np.sin(2 * phi) * np.exp(-4 * t)) * np.exp(-0.6 * t)
    else:
        y = (
            0.56
            * (
                0.64 * np.sin(phi)
                + 0.58 * np.sin(2 * phi)
                + 0.4 * np.sin(3 * phi)
                + 0.28 * np.sin(4 * phi)
            )
            * np.exp(-1.32 * t)
        )
    return env * y


def guitar_events(data, parts):
    """Export attacks after GPIF tie merging on the same clock as the audition."""
    events = []
    for track, notes in zip(parts, data):
        if track not in ("Lead Guitar", "Rhythm Guitar"):
            continue
        for n in notes:
            tags = [
                tag
                for field, tag in (
                    ("vib", "Vibrato"),
                    ("pm", "PM"),
                    ("hopo", "H-P"),
                    ("slide", "Slide"),
                    ("curve", "Bend"),
                )
                if n.get(field)
            ]
            curve = [[t / rate, semitones * 100] for t, semitones in n["curve"]]
            if "to" in n:
                curve.extend(
                    [
                        [max(n["a"] / rate, n["b"] / rate - 0.074), 0],
                        [n["b"] / rate, 100 * (n["to"] - n["p"])],
                    ]
                )
                curve.sort()
            events.append(
                dict(
                    track_id=track,
                    instrument="guitar",
                    onset_sec=n["a"] / rate,
                    offset_sec=n["b"] / rate,
                    sounding_pitch=n["p"],
                    pitch_curve=curve,
                    articulation=tags,
                    string=6 - int(n["string"]),
                    fret=int(n["fret"]),
                )
            )
    return dict(events=events)


def main():
    st = time.monotonic()
    data, audit = readback()
    write_json("../out/guitar_events.json", guitar_events(data, audit["parts"]))
    print(audit)
    x, r = sf.read("../input/input.wav", dtype="float32")
    if r != rate:
        raise ValueError("GP readback failed: unexpected sample rate")
    left = x.mean(1)
    left *= min(1, 0.995 / max(abs(left)))
    right = np.zeros(len(x), dtype="float32")
    for i, group in enumerate(data):
        voice = ["Lead Guitar", "Rhythm Guitar", "Keyboard", "Bass", "Drums"].index(
            audit["parts"][i]
        )
        buf = np.zeros_like(right)
        for n in group:
            a = n["a"]
            if a >= len(buf):
                continue
            w = synth(n, voice) * ((n["vel"] / 90) ** 1.34)
            d = min(len(w), len(buf) - a)
            buf[a : a + d] += w[:d]
        right += buf
    # Slow dynamics only, preserve the recording's final fade in all parts.
    seconds = np.arange(len(x) // 4410) * 0.1
    vol = np.array([np.std(left[i * 4410 : (i + 1) * 4410]) for i in range(len(seconds))])
    slow = gaussian_filter1d(vol, 9)
    # GP velocity includes part of the final fade. Apply only the residual.
    grid = read_json("grid.json")
    edges = np.array(grid["frames"]) / rate
    macro = np.interp(seconds, (edges[1:] + edges[:-1]) / 2, grid["fade_db"])
    realized = 10 ** (np.maximum(macro, -23) * 1.34 / 58)
    tail = np.minimum(1, slow / max(1e-8, np.median(slow)) * 1.38 / realized)
    right = np.tanh(right * 0.97) * np.interp(np.arange(len(right)), seconds * 44100, tail)
    if not right.any() or not np.std(left):
        raise ValueError("empty synthesis or silent input")
    right *= min(np.std(left) / np.std(right), 0.93 / max(abs(right)))
    result = np.column_stack((left, right))
    sf.write("../out/audition.flac", result, rate, subtype="PCM_16")
    audit["seconds"] = round(time.monotonic() - st, 3)
    write_json("roundtrip.json", audit)


if __name__ == "__main__":
    main()
