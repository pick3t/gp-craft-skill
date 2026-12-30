"""Self-contained GPIF writer. The lattice can keep 32nd notes at slower pulse levels.
Integer rhythm lattice, ties across metric boundaries, one Voice 1 per staff.
"""

import re
import struct
import zipfile
from collections import Counter
from copy import deepcopy
from pathlib import Path
from xml.etree import ElementTree as ET
from xml.sax.saxutils import unescape

from ..gp8_validate import CONTAINER_VERSION, Audit, parser
from ..gpsv_views import build_views_from_gpif
from .common import RATE
from .factory_sounds import KIT, VOICES, Hit
from .frets import finger
from .notation import between_peaks, signature, split_segments


def add(parent, tag, val=None, **attrs):
    el = ET.SubElement(parent, tag, {k: str(v) for k, v in attrs.items()})
    if val is not None:
        el.text = str(val)
    return el


def fields(obj, **kwargs):
    for k, v in kwargs.items():
        add(obj, k, v)


def prop(obj, name, tag="Enable", value=None):
    return add(add(obj, "Property", name=name), tag, value)


def nums(v):
    return " ".join(map(str, v))


def booltxt(x):
    return "true" if x else "false"


def dyn(v):
    return ("PPP", "PP", "P", "MP", "MF", "F", "FF", "FFF")[
        sum(v >= t for t in (39, 49, 60, 73, 87, 99, 112))
    ]


ART = {hit.midi: i for i, hit in enumerate(KIT)}
PARTS = [
    ("lead", "Lead Guitar", "Gtr.", "electricGuitar", 29, 0, 1, "200 67 45", "G2"),
    ("rhythm", "Rhythm Guitar", "Rhy.", "electricGuitar", 27, 6, 7, "214 136 38", "G2"),
    ("keys", "Keyboard", "Keys", "electricPiano", 4, 2, 3, "46 136 120", "G2"),
    ("bass", "Bass", "Bs.", "electricBass", 33, 4, 5, "45 99 174", "F4"),
    ("drums", "Drums", "Dr.", "drumKit", 0, 9, 9, "133 83 161", "Neutral"),
]


def automation(parent, kind, value, visible=False):
    fields(
        add(parent, "Automation"), Type=kind, Linear="false", Bar=0, Position=0,
        Visible=booltxt(visible), Value=value,
    )


def channel_params(level):
    # E56 stores pan and level at zero-based slots 11 and 12. GP8 also
    # reads the bar-zero automations, so both representations must agree.
    params = [0.5] * 16
    params[9] = 0
    params[12] = level
    return params


def sound(track, sid, gm, c1, c2):
    voice = VOICES[sid]
    name = voice.path.rsplit("/", 1)[-1]
    strip = add(add(track, "RSE"), "ChannelStrip", version="E56")
    params = channel_params(voice.gain)
    add(strip, "Parameters", nums(params))
    autos = add(strip, "Automations")
    for index in (11, 12):
        automation(autos, f"DSPParam_{index}", params[index], visible=True)
    add(track, "ForcedSound", -1)
    con = add(track, "MidiConnection")
    fields(
        con,
        Port=1,
        PrimaryChannel=c1,
        SecondaryChannel=c2,
        ForceOneChannelPerString="false",
    )
    add(track, "AudioEngineState", "RSE")
    preset = add(add(track, "Sounds"), "Sound")
    fields(preset, Name=name, Label=name, Path=voice.path, Role="Factory")
    fields(add(preset, "MIDI"), LSB=0, MSB=0, Program=gm)
    rse = add(preset, "RSE")
    add(rse, "SoundbankPatch", voice.patch)
    add(rse, "ElementsSettings")
    fields(add(rse, "Pickups"), OverloudPosition=voice.pickup, Volumes="1 1", Tones="1 1")
    chain = add(rse, "EffectChain")
    for effect, parameters in voice.effects:
        add(add(chain, "Effect", id=effect), "Parameters", parameters)
    automation(add(track, "Automations"), "Sound", f"{voice.path};{name};Factory")


def instrument(track, kind):
    ins = add(track, "InstrumentSet")
    title = {
        "electricGuitar": "Electric Guitar",
        "electricPiano": "Electric Piano",
        "electricBass": "Electric Bass",
        "drumKit": "Drumkit",
    }[kind]
    fields(ins, Name=title, Type=kind, LineCount=5)
    elems = add(ins, "Elements")
    drum = kind == "drumKit"
    previous = None
    pitched = Hit(0, "Pitched", "pitched", "", "", 0, "Black")
    for hit in KIT if drum else (pitched,):
        if previous != hit.element:
            em = add(elems, "Element")
            fields(em, Name=hit.element, Type=hit.kind, SoundbankName=hit.bank)
            arts = add(em, "Articulations")
            previous = hit.element
        art = add(arts, "Articulation")
        label = {42: "Closed hi-hat", 46: "Open hi-hat"}.get(hit.midi, hit.element)
        fields(
            art,
            Name=label if drum else None,
            StaffLine=hit.line,
            Noteheads={
                "Black": "noteheadBlack noteheadHalf noteheadWhole",
                "X": "noteheadXBlack noteheadXHalf noteheadXWhole",
                "CircleX": "noteheadCircleX noteheadCircleX noteheadCircleX",
            }[hit.head],
            TechniquePlacement="outside",
            TechniqueSymbol=None,
            InputMidiNumbers=hit.midi if drum else None,
            OutputRSESound=hit.stroke,
            OutputMidiNumber=hit.midi,
        )


def fret_props(st, board):
    if not board:
        return
    tu = add(st, "Property", name="Tuning")
    fields(
        tu,
        Pitches=nums(board["tuning"]),
        Label="Standard",
        LabelVisible="true",
        Flat="false",
    )
    prop(st, "FretCount", "Number", board["max_fret"])
    prop(st, "CapoFret", "Fret", 0)
    prop(st, "PartialCapoFret", "Fret", 0)
    prop(st, "PartialCapoStringFlags", "Bitset", "0" * len(board["tuning"]))


def make_track(parent, i, data, board, labels):
    sid, name, short, kind, gm, c1, c2, color, clef = data
    tr = add(parent, "Track", id=i)
    fields(
        tr,
        Name=name,
        ShortName=short,
        Color=color,
        IconId={"electricGuitar": 4, "electricPiano": 10, "electricBass": 5, "drumKit": 18}[kind],
        PlayingStyle={"electricGuitar": "StringedPick", "electricBass": "StringedFinger"}.get(
            kind, "Default"
        ),
        PlaybackState="Default",
    )
    fields(add(tr, "Transpose"), Chromatic=0, Octave=-1 if board else 0)
    instrument(tr, kind)
    st = add(add(add(tr, "Staves"), "Staff"), "Properties")
    fret_props(st, board)
    if sid == "lead":
        items = add(add(st, "Property", name="DiagramCollection"), "Items")
        for display, idx in labels.items():
            item = add(items, "Item", id=idx, name=display)
            d = add(
                item,
                "Diagram",
                stringCount=6,
                fretCount=5,
                baseFret=0,
                barStates="1 1 1 1 1 1",
            )
            for k, v in [
                ("ShowName", "true"),
                ("ShowDiagram", "false"),
                ("ShowFingering", "false"),
            ]:
                add(d, "Property", name=k, value=v)
    sound(tr, sid, gm, c1, c2)
    return tr


def bendvalue(curve, pos):
    if pos <= 0:
        return curve[0][1]
    for (x, v), (y, w) in zip(curve, curve[1:]):
        if x < pos <= y:
            return v + (w - v) * (pos - x) / (y - x)
    return curve[-1][1]


def bend_props(ps, n, a, b):
    if "bend" not in n:
        return
    curve = n["bend"]
    span = n["b"] - n["a"]
    lo, hi = [100 * (k - n["a"]) / span for k in (a, b)]
    start, end = [round(bendvalue(curve, k), 3) for k in (lo, hi)]
    inside = [(round((k - lo) * 100 / (hi - lo), 3), v) for k, v in curve if lo < k < hi]
    if not start and not end and not any(v for _, v in inside):
        return
    if inside:
        mv = max(v for k, v in inside)
        times = [k for k, v in inside if v == mv]
        m1, m2 = times[0], times[-1]
    else:
        mv = (start + end) / 2
        m1 = m2 = 50
    # Preserve the real start of a delayed bend and the point at which a return ends.
    o1 = next((k for k, v in inside if v == start and k < m1), 0)
    o2 = next((k for k, v in inside if v == end and k > m2), 100)
    if inside and end > start and all(v == start for k, v in inside):
        mv = start
        m1 = m2 = inside[-1][0]
    prop(ps, "Bended")
    for key, val in [
        ("OriginValue", start),
        ("OriginOffset", o1),
        ("MiddleValue", mv),
        ("MiddleOffset1", m1),
        ("MiddleOffset2", m2),
        ("DestinationValue", end),
        ("DestinationOffset", o2),
    ]:
        prop(ps, "Bend" + key, "Float", val)


def note_pitch(ps, p, shift, sharps):
    step = ("C C D D E F F G G A A B" if sharps else "C D D E E F G G A A B B").split()[p % 12]
    acc = ("#" if sharps else "b") if p % 12 in [1, 3, 6, 8, 10] else ""
    for name, amount in [("ConcertPitch", 0), ("TransposedPitch", shift)]:
        pitch = prop(ps, name, "Pitch")
        fields(pitch, Step=step, Accidental=acc, Octave=p // 12 + amount)


def note_xml(parent, n, p, a, b, src, previous, following, sharps):
    num = len(parent)
    obj = add(parent, "Note", id=num)
    drum = src == "drums"
    tab = src in ("lead", "rhythm", "bass")
    # The desktop importer applies articulation defaults as it reads the note.
    # Serialize explicit pitch and string properties last, after tie flags.
    add(obj, "InstrumentArticulation", ART[p] if drum else 0)
    ps = ET.Element("Properties")
    if src == "rhythm" or "strings" in n:
        i = n["p"].index(p)
        prop(ps, "String", "String", n["strings"][i])
        prop(ps, "Fret", "Fret", n["frets"][i])
        if n.get("pm"):
            prop(ps, "PalmMuted")
    elif tab:
        prop(ps, "String", "String", n["string"])
        prop(ps, "Fret", "Fret", n["fret"])
    if src == "keys":
        prop(ps, "Octave", "Number", p // 12)
        prop(ps, "Tone", "Step", p % 12)
    prop(ps, "Midi", "Number", p)
    if not drum:
        note_pitch(ps, p, int(tab), sharps)
    if src == "lead":
        bend_props(ps, n, a, b)
        if n.get("dead") and a == n["a"]:
            prop(ps, "Muted")
        # A 12th-fret natural harmonic has exactly the written sounding pitch.
        if (
            n.get("thin_tone")
            and n["fret"] == 12
            and not any(k in n for k in ("bend", "whammy", "link", "tremolo"))
        ):
            prop(ps, "HarmonicType", "HType", "Natural")
            prop(ps, "HarmonicFret", "HFret", 12)
        if a == n["a"] and previous and previous.get("link") == "hopo":
            prop(ps, "HopoDestination")
        if b == n["b"]:
            if n.get("link") == "hopo":
                prop(ps, "HopoOrigin")
            if n.get("link") == "slide":
                prop(ps, "Slide", "Flags", 2)
        if n.get("vib"):
            add(obj, "Vibrato", n["vib"])
        if n.get("pm"):
            prop(ps, "PalmMuted")
    if not drum:
        dest = a > n["a"] or (
            ((src == "keys" and p not in n.get("restrike", [])) or p in n.get("hold", []))
            and previous is not None
            and previous["b"] == a
            and p in previous["p"]
        )
        origin = b < n["b"] or (
            (
                following
                and (
                    (src == "keys" and p not in following.get("restrike", []))
                    or p in following.get("hold", [])
                )
            )
            and following is not None
            and following["a"] == b
            and p in following["p"]
        )
        if origin or dest:
            add(obj, "Tie", origin=booltxt(origin), destination=booltxt(dest))
    obj.append(ps)
    return num


VALUES = {0.5: "32nd", 16: "Whole", 8: "Half", 4: "Quarter", 2: "Eighth", 1: "16th"}


def chunks(start, end, bar_start, pickup, q=4):
    while start < end:
        local = start - bar_start + pickup
        length = end - start
        for units in ([32, 24] if q == 8 else []) + [16, 12, 8, 6, 4, 3, 2, 1]:
            if length < units:
                continue
            if local % q and units > q // 2:
                continue
            if local % 2 and units > 1 or q == 8 and local % 4 and units > 2:
                continue
            if units >= 2 * q and local % (2 * q):
                continue
            if units == 6 and (local % 4 or q == 8 and local % 8):
                continue
            break
        yield start, start + units
        start += units


def make_rhythm(parent, duration, cache):
    if isinstance(duration, tuple):
        units, ratio = duration
        if ratio == 1:
            return make_rhythm(parent, units, cache)
        if duration not in cache:
            idx = len(parent)
            r = add(parent, "Rhythm", id=idx)
            if units not in VALUES:
                add(r, "NoteValue", VALUES[units * 2 / 3])
                add(r, "AugmentationDot", count=1)
            else:
                add(r, "NoteValue", VALUES[units])
            add(r, "PrimaryTuplet", num=ratio, den=ratio - 1)
            cache[duration] = idx
        return cache[duration]
    if duration not in cache:
        idx = len(parent)
        r = add(parent, "Rhythm", id=idx)
        if duration not in VALUES:
            add(r, "NoteValue", VALUES[duration * 2 / 3])
            add(r, "AugmentationDot", count=1)
        else:
            add(r, "NoteValue", VALUES[duration])
        cache[duration] = idx
    return cache[duration]


def wheel(beat, n, a, b):
    curve = n["whammy"]
    lo, hi = [100 * (u - n["a"]) / (n["b"] - n["a"]) for u in (a, b)]
    ends = [round(bendvalue(curve, k), 3) for k in [lo, hi]]
    interior = [(round(100 * (k - lo) / (hi - lo), 3), v) for k, v in curve if lo < k < hi]
    if not any(ends) and not any(v for _, v in interior):
        return
    ps = add(beat, "Properties")
    prop(ps, "WhammyBar")
    if interior:
        m1, v = max(
            interior,
            key=lambda z: abs(z[1] - (ends[0] + (ends[1] - ends[0]) * z[0] / 100)),
        )
    else:
        m1, v = 50, round(sum(ends) * 0.5, 3)
    origin = max([k for k, z in interior if z == ends[0] and k <= m1] + [0])
    for k, val in [
        ("OriginOffset", origin),
        ("OriginValue", ends[0]),
        ("MiddleOffset1", m1),
        ("MiddleOffset2", m1),
        ("MiddleValue", v),
        ("DestinationOffset", 100),
        ("DestinationValue", ends[1]),
    ]:
        prop(ps, "WhammyBar" + k, "Float", val)


def view_layout(starts, data):
    # Greedy width estimate from all simultaneous onsets, with extra room for ornaments
    count = []
    row = 0
    w = 0
    for a, b in zip(starts, starts[1:]):
        segs = {n["a"] for tr in data.values() for n in tr if a <= n["a"] < b}
        width = 4 + len(segs) + 1.5 * sum("bend" in n for n in data["lead"] if a <= n["a"] < b)
        if row and (w + width > 43 or row >= 4):
            count.append(row)
            row = w = 0
        row += 1
        w += width
    if row:
        count.append(row)
    if len(count) > 1 and count[-1] == 1 and count[-2] > 2:
        count[-1] += 1
        count[-2] -= 1
    return count


def sync(master, meta, TRACKS):
    add(master, "Tracks", nums(range(len(TRACKS))))
    if meta["pickup_q"]:
        add(master, "Anacrusis")
    autos = add(master, "Automations")
    for i, (frame, bpm) in enumerate(zip(meta["frames"], meta["bpm"])):
        # Quarter tempo and SyncPoint share the sample-exact local slope
        a = add(autos, "Automation")
        fields(
            a,
            Type="Tempo",
            Linear="false",
            Bar=i,
            Position=0,
            Visible=booltxt(i == 0),
            Value=f"{bpm:.6f} 2",
        )
        a = add(autos, "Automation")
        fields(a, Type="SyncPoint", Linear="false", Bar=i, Position=0, Visible="false")
        fields(
            add(a, "Value"),
            BarIndex=i,
            BarOccurrence=0,
            # GP8 anchors its first sync point at zero. The source lead-in
            # lives in BackingTrack/FramePadding, including fractional pickups.
            FrameOffset=frame - meta["frames"][0],
            OriginalTempo=f"{bpm:.6f}",
            ModifiedTempo=f"{bpm:.6f}",
        )


def percussion(l, h, a, b, bar, kit, meter):
    """Split on the kit's original clock even when the guitar uses tuplets."""
    if kit == 3:
        for u, w, unit, ratio in split_segments(l, h, [kit] * ((b + kit - 1) // kit), kit):
            yield u, w, (unit, ratio)
    else:
        pickup = int(meter.split("/")[0]) * kit - (b - a) if bar == 0 else 0
        for u, w in chunks(l, h, a, pickup, kit):
            yield u, w, (w - u) * 4 / kit


def chord_style():
    """Hide the empty chord grids in the header while retaining beat labels."""
    keys = (b"Global/DrawChords", b"System/drawChordInScore")
    # Big-endian entry count, byte-prefixed ASCII key, boolean type and false.
    return struct.pack(">I", len(keys)) + b"".join(
        bytes([len(k)]) + k + bytes([0, 0]) for k in keys
    )


def serialize(root):
    """Write the text fields GP8 reads as CDATA, including the embedded asset URI."""
    xml = ET.tostring(root, encoding="utf-8", xml_declaration=True)

    def cdata(match):
        value = unescape(match[2].decode("utf-8")).replace("]]>", "]]]]><![CDATA[>")
        return match[1] + b"<![CDATA[" + value.encode("utf-8") + b"]]>" + match[3]

    # Match only leaf element text. A sound selector is distinct from tempo
    # values and the structured values of sync points.
    # Display names use CDATA. InstrumentSet/Element/Name is a plain-text
    # soundbank lookup key. GP8 drops a CDATA "Pitched" and renders silence.
    xml = re.sub(rb"(<(?:Track|Sound|ScoreView)\b[^>]*><Name>)([^<>]+)(</Name>)", cdata, xml)
    fields = rb"Title|SubTitle|ShortName|Label|Chord|OriginalFilePath|EmbeddedFilePath"
    xml = re.sub(rb"(<(?:" + fields + rb")>)([^<>]+)(</[^>]+>)", cdata, xml)
    return re.sub(rb"(<Value>)([^<>;]+;[^<>;]+;Factory)(</Value>)", cdata, xml)


def assemble(meta, data, boards, chords, backing):
    starts = meta["bar"]
    q = meta["cells_per_quarter"]

    def segments(src, l, h, a, b, i):
        if src == "drums" and "kit_resolution" in meta:
            kit = meta["kit_resolution"]
            if kit not in (3, 4, 8) or q % kit:
                raise ValueError("invalid kit clock")
            scale = q // kit
            if any(t % scale for t in (l, h, a, b)):
                raise ValueError("drum event off its native grid")
            for u, w, written in percussion(
                l // scale, h // scale, a // scale, b // scale, i, kit, meta["meter"]
            ):
                yield u * scale, w * scale, written
        elif "divisions" in meta:
            for u, w, unit, ratio in split_segments(l, h, meta["divisions"][src], q):
                yield u, w, (unit, ratio)
        else:
            pickup = int(meta["meter"].split("/")[0]) * q - (b - a) if not i else 0
            for u, w in chunks(l, h, a, pickup, q):
                yield u, w, (w - u) * 4 / q

    TRACKS = [tr for tr in PARTS if data.get(tr[0]) or tr[0] == "lead"]
    data = {tr[0]: data.get(tr[0], []) for tr in TRACKS}
    symbols = {int(k): v for k, v in chords.items()}
    lookup = {v: str(j) for j, v in enumerate(sorted(set(symbols.values())))}
    counts = view_layout(starts, data)
    root = ET.Element("GPIF")
    add(root, "GPVersion", "8.0.0")
    add(root, "GPRevision", 12024, required=12019, recommended=12024)
    add(root, "Encoding").append(ET.Element("EncodingDescription"))
    root.find("Encoding/EncodingDescription").text = "GP8"
    score = add(root, "Score")
    fields(
        score,
        Title="Transcription Draft",
        SubTitle="Electric guitar and ensemble",
        Artist="",
        Album="",
        Words="",
        Music="",
        WordsAndMusic="",
        Copyright="",
        Tabber="",
        Instructions="",
        Notices="",
        FirstPageHeader="",
        FirstPageFooter="",
        PageHeader="",
        PageFooter="",
        ScoreSystemsDefaultLayout=3,
        ScoreSystemsLayout=nums(counts),
    )
    sync(add(root, "MasterTrack"), meta, TRACKS)
    assetpath = "Content/Assets/backing.mp3"
    fields(
        add(add(root, "Assets"), "Asset", id=0),
        OriginalFilePath="backing.mp3",
        EmbeddedFilePath=assetpath,
    )
    # Keep the recording available without covering the synthesized instruments.
    audio = add(root, "BackingTrack")
    add(add(audio, "ChannelStrip"), "Parameters", nums(channel_params(0.60)))
    fields(
        audio,
        Enabled="true",
        Source="Local",
        AssetId=0,
        FramePadding=-meta["frames"][0],
    )
    tr = add(root, "Tracks")
    for i, spec in enumerate(TRACKS):
        make_track(tr, i, spec, boards.get(spec[0]), lookup)
    masters, bb, vv, beats, nn, rr = [
        add(root, k) for k in ["MasterBars", "Bars", "Voices", "Beats", "Notes", "Rhythms"]
    ]
    fifths, mode = signature(data)
    cache = {}
    dense = []
    attack = Counter()
    for i, (a, b) in enumerate(zip(starts, starts[1:])):
        master = add(masters, "MasterBar")
        fields(add(master, "Key"), AccidentalCount=fifths, Mode=mode)
        add(master, "Time", meta["meters"][i] if "meters" in meta else meta["meter"])
        if i == len(starts) - 2:
            add(master, "DoubleBar")
        add(master, "Bars", nums(range(len(bb), len(bb) + len(TRACKS))))
        for ti, (src, *info) in enumerate(TRACKS):
            bar = add(bb, "Bar", id=len(bb))
            fields(bar, Clef=info[-1], Voices=nums([len(vv), -1, -1, -1]))
            v = add(vv, "Voice", id=len(vv))
            refs = []
            seq = data[src]
            inside = [(j, n) for j, n in enumerate(seq) if n["a"] < b and n["b"] > a]
            cuts = {a, b}
            if src == "lead":
                cuts.update(k for k in symbols if a <= k < b)
            for j, n in inside:
                cuts.update((max(a, n["a"]), min(b, n["b"])))
                # A GP bend segment holds one plateau. Split repeated rises at
                # the intervening valley and use a tie, never a new attack.
                if src == "lead" and n.get("bend"):
                    if "divisions" in meta:
                        cuts.update(
                            t
                            for t in between_peaks(n, meta["divisions"][src], q)
                            if max(a, n["a"]) < t < min(b, n["b"])
                        )
                        continue
                    curve = n["bend"]
                    for index, (offset, value) in enumerate(curve[1:-1], 1):
                        if value < curve[index - 1][1] and any(
                            v > value for _, v in curve[index + 1 :]
                        ):
                            valley = round(n["a"] + (n["b"] - n["a"]) * offset / 100)
                            if max(a, n["a"]) < valley < min(b, n["b"]):
                                cuts.add(valley)
            cuts = sorted(cuts)
            for l, h in zip(cuts, cuts[1:]):
                found = [(ix, n) for ix, n in inside if n["a"] <= l < n["b"]]
                if len(found) > 1:
                    raise ValueError(f"overlapping events in {src} at cell {l}")
                for u, w, written in segments(src, l, h, a, b, i):
                    refs.append(len(beats))
                    beat = add(beats, "Beat", id=len(beats))
                    add(beat, "Rhythm", ref=make_rhythm(rr, written, cache))
                    if src == "lead" and u in symbols:
                        add(beat, "Chord", lookup[symbols[u]])
                    if found:
                        j, n = found[0]
                        if n.get("tremolo"):
                            add(beat, "Tremolo", n["tremolo"])
                        if n.get("whammy"):
                            wheel(beat, n, u, w)
                        # Percussion attacks never re-trigger on notational continuation.
                        if src != "drums" or u == n["a"]:
                            prev = seq[j - 1] if j else None
                            nxt = seq[j + 1] if j + 1 < len(seq) else None
                            ids = [
                                note_xml(nn, n, p, u, w, src, prev, nxt, fifths > 0) for p in n["p"]
                            ]
                            add(beat, "Notes", nums(ids))
                            add(
                                beat,
                                "Dynamic",
                                dyn(n["vel"] * 10 ** (max(-25, meta["fade_db"][i]) / 58)),
                            )
                            if u == n["a"]:
                                attack[src] += 1
            add(v, "Beats", nums(refs))
            dense.append(len(refs))
    views = add(root, "ScoreViews")
    for i, name in enumerate(["Full score"] + [tr[1] for tr in TRACKS], 1):
        view = add(views, "ScoreView", id=i)
        add(view, "Name", name)
    xml = serialize(root)
    files = {
        "VERSION": CONTAINER_VERSION,
        "meta.json": b'{"hasAudio":true,"version":"1.0.0"}',
        "Content/Preferences.json": b'{"view":{"backingTrackVisible":true,"backingTrackHeight":240}}',
        "Content/BinaryStylesheet": chord_style(),
        "Content/score.gpif": xml,
        assetpath: backing,
    }
    masks = [3 if tr[0] in ("lead", "bass", "rhythm") else 1 for tr in TRACKS]
    files.update(build_views_from_gpif(xml, view_masks=[masks] + [[f] for f in masks]))
    if any(attack[k] != len(v) for k, v in data.items()):
        raise ValueError("lost attacks during notation")
    return files, dict(
        systems=counts,
        beats_per_staff_max=max(dense),
        note_objects=len(nn),
        events=attack,
    )


def check_events(meta, parts):
    bars, frames, q = meta["bar"], meta["frames"], meta["cells_per_quarter"]
    if (
        type(q) is not int
        or q <= 0
        or len(meta["fade_db"]) != len(bars) - 1
        or len(bars) < 2
        or bars[0] != 0
        or len(bars) != len(frames)
        or frames[0] < 0
        or len(meta["bpm"]) != len(bars) - 1
        or frames[-1] > round(meta["duration"] * RATE)
        or any(type(v) is not int for v in bars + frames)
        or any(b <= a for values in (bars, frames) for a, b in zip(values, values[1:]))
    ):
        raise ValueError("invalid bar or frame clock")
    if any(
        abs(60 * RATE * (b - a) / q / (y - x) - bpm) > 0.001
        for a, b, x, y, bpm in zip(bars, bars[1:], frames, frames[1:], meta["bpm"])
    ):
        raise ValueError("tempo disagrees with measured frame offsets")
    if q not in (4, 8) and "divisions" not in meta:
        raise ValueError("missing per-beat divisions")
    if not any(parts.values()) or set(parts).difference(k[0] for k in PARTS):
        raise ValueError("empty score or unsupported parts")
    for name, rows in parts.items():
        end = 0
        for row in rows:
            a, b, p = row["a"], row["b"], row["p"]
            if (
                type(a) is not int
                or type(b) is not int
                or not end <= a < b <= bars[-1]
                or not p
                or any(type(x) is not int or not 0 <= x <= 127 for x in p)
                or len(set(p)) != len(p)
                or not 0 < row["vel"] <= 127
                or (name in ("lead", "bass") and len(p) != 1)
                or (name == "drums" and not set(p) <= ART.keys())
                or (row.get("link") and (name != "lead" or row["link"] not in ("hopo", "slide")))
            ):
                raise ValueError(f"invalid or overlapping {name} event at {a}")
            end = b


def compile_score(meta, parts, backing, destination, chords=None, *, scale=1, sustain=None):
    """Build a deterministic archive from sounding MIDI groups on a measured grid.

    Parts are lists of {a, b, p, vel} with half-open integer cell ranges.
    The optional sustain callback can mark common tones after string assignment.
    """
    meta, parts = deepcopy(meta), deepcopy(parts)
    check_events(meta, parts)
    for rows in parts.values():
        for n in rows:
            for key in ("strings", "frets", "string", "fret", "pos"):
                n.pop(key, None)
    boards = finger(parts, scale)
    if sustain and parts.get("rhythm"):
        sustain(parts["rhythm"])
    files, stats = assemble(meta, parts, boards, chords or {}, backing)
    path = Path(destination)
    with zipfile.ZipFile(path, "x") as z:
        for k, d in files.items():
            z.writestr(zipfile.ZipInfo(k), d, compress_type=zipfile.ZIP_DEFLATED)
    opts = parser().parse_args(
        [
            "--strict",
            "--linear",
            "--independent",
            "--comping-track",
            "1" if parts.get("rhythm") else "0",
            "--comping-voice",
            "1",
            "--audio-seconds",
            str(meta["duration"]),
            str(path),
        ]
    )
    audit = Audit(path, opts).run(path)
    if audit["status"] != "PASS":
        path.unlink()
        raise ValueError(f"GP validation failed: {audit['issues']}")
    return dict(validation=audit, build=stats, fingering=boards)
