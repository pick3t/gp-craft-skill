"""Checks that depend on a note's owning GPIF track, staff or voice."""
import math

if __package__:
    from .gp8_layout import property_text, tab_error
else:
    from gp8_layout import property_text, tab_error


# Sampled types, not an exhaustive GP8 enumeration. Only a reproduced crash
# justifies a hard error on the spelling alone.
KNOWN_TYPES = {
    "electricGuitar", "nylonGuitar", "steelGuitar", "acousticGuitar", "electricSitar",
    "electricBass", "acousticBass", "doubleBass", "fretlessBass", "banjo", "ukulele",
    "mandolin", "drumKit", "percussion", "electricPiano", "acousticPiano", "organ",
    "brassSynthesizer", "leadSynthesizer", "padSynthesizer", "synthesizer", "voice",
    "violin", "viola", "cello", "flute", "trumpet", "saxophone", "clarinet",
}


def value(node, path):
    return node.findtext(path, "").strip()


def sound_key(node):
    return tuple(value(node, k) for k in ("Path", "Name", "Role"))


def check_diagram(diagram, board, where, issue):
    if diagram is None:
        return
    for prop in diagram.findall("Property"):
        if prop.get("name") in ("ShowName", "ShowDiagram", "ShowFingering"):
            if prop.get("value") not in ("true", "false", "0", "1"):
                issue("DIAGRAM_DISPLAY", f"{where} {prop.attrib}")
    frets = diagram.findall("Fret")
    if not frets:  # Name-only placeholders may have an unrelated stringCount.
        return
    tuning, limit = board
    try:
        strings = int(diagram.get("stringCount", "0"))
        span = int(diagram.get("fretCount", "5"))
        base = int(diagram.get("baseFret", "0"))
        if strings <= 0 or span <= 0 or base < 0 or (tuning and strings != len(tuning)):
            raise ValueError("invalid stringCount, baseFret or fretCount")
        used = set()
        for node in frets:
            string, fret = int(node.get("string", "")), int(node.get("fret", ""))
            if (not 0 <= string < strings or string in used or fret > span
                    or not 0 <= base + fret <= limit):
                raise ValueError(f"string={string} fret={fret} base={base}")
            used.add(string)
    except ValueError as e:
        issue("DIAGRAM_FRET", f"{where} {e}")


class Instruments:
    def __init__(self, issue, version, revision):
        self.issue, self.version, self.revision = issue, version, revision
        self.channels, self.types, self.articulations = {}, {}, {}
        self.whammy, self.bends = {}, {}
        self.info = []
        if version != "?" and version.split(".")[0] not in ("7", "8"):
            issue("GP_VERSION_UNKNOWN", f"GPVersion={version} GPRevision={revision}", "WARN")

    def add(self, ti, track):
        name = value(track, "Name")
        where = f"T{ti+1} Track id={track.get('id')!r} {name!r}"
        kind = self.types[ti] = value(track, "InstrumentSet/Type")
        if kind == "piano" and self.version.split(".")[0] in ("?", "8"):
            self.issue("GP8_UNSAFE_INSTRUMENT_TYPE",
                       f"{where} InstrumentSet/Type={kind!r}, check electricPiano / acousticPiano")
        elif track.find("InstrumentSet") is not None and not kind:
            self.issue("INSTRUMENT_TYPE_INVALID", f"{where} empty InstrumentSet/Type")
        elif kind and kind not in KNOWN_TYPES:
            self.issue("INSTRUMENT_TYPE_UNKNOWN",
                       f"{where} InstrumentSet/Type={kind!r} GPVersion={self.version} "
                       f"GPRevision={self.revision}", "WARN")
        arts = self.articulations[ti] = track.findall("InstrumentSet//Articulations/Articulation")
        if kind == "drumKit" and not arts:
            self.issue("DRUM_ARTICULATION_INVALID", f"{where} no Articulations")
        self.midi(ti, track, where)
        sounds = track.findall("Sounds/Sound")
        engine = value(track, "AudioEngineState")
        keys = {sound_key(node) for node in sounds}
        for a in track.findall("Automations/Automation"):
            if value(a, "Type") != "Sound":
                continue
            ref = a.find("Value")
            if ref is not None and len(ref):
                key = sound_key(ref)
            else:
                key = tuple(s.strip() for s in value(a, "Value").split(";"))
            if not key[0] or key not in keys:
                self.issue("SOUND_REF", f"{where} Bar={value(a, 'Bar')} Sound {key!r}")
        if engine == "RSE":
            if not sounds:
                self.issue("RSE_SOUND_MISSING", f"{where} no Sounds/Sound")
            for sound in sounds:
                path = value(sound, "Path")
                if path.casefold().startswith("midi/"):
                    self.issue("RSE_MIDI_PATH", f"{where} {path!r} is a MIDI placeholder")
                if kind != "drumKit" and not value(sound, "RSE/SoundbankPatch"):
                    self.issue("RSE_PATCH_UNVERIFIED", f"{where} missing SoundbankPatch {sound_key(sound)}")
            for element in track.findall("InstrumentSet/Elements/Element"):
                if (value(element, "Type") == "pitched" and not value(element, "Name")
                        and not value(element, "SoundbankName")):
                    self.issue("RSE_ELEMENT_MISSING", f"{where} no pitched element key or bank")
            if kind == "drumKit":
                for index, art in enumerate(arts):
                    if not value(art, "OutputRSESound"):
                        self.issue("RSE_DRUM_OUTPUT", f"{where} articulation {index} missing OutputRSESound")
        self.info.append(dict(id=track.get("id"), name=name, type=kind, engine=engine,
                              sounds=sorted(keys), articulations=len(arts), tuning=[]))

    def midi(self, ti, track, where):
        drum = self.types[ti] == "drumKit"
        conn = track.find("MidiConnection")
        if conn is None:
            if drum:
                self.issue("DRUM_CHANNEL", f"{where} missing MidiConnection, expected 9")
            return
        try:
            port = int(conn.findtext("Port", "1"))
            if port < 0:
                raise ValueError()
        except ValueError:
            self.issue("MIDI_PORT", f"{where} invalid Port")
            return
        for key in ("PrimaryChannel", "SecondaryChannel"):
            raw = value(conn, key)
            if not raw and key == "SecondaryChannel":
                continue
            try:
                channel = int(raw)
                if not 0 <= channel < 16:
                    raise ValueError()
            except ValueError:
                self.issue("MIDI_CHANNEL", f"{where} {key}={raw!r}")
                continue
            loc = f"{where} port={port} {key}={channel}"
            if drum and channel != 9:
                self.issue("DRUM_CHANNEL", f"{loc}, expected 9 (GM channel 10)")
            if not drum and channel == 9:
                self.issue("MIDI_DRUM_CHANNEL_RESERVED", loc)
            owner = self.channels.setdefault((port, channel), ti)
            if owner != ti:
                self.issue("MIDI_CHANNEL_CONFLICT", f"{loc} already used by T{owner+1}")

    def articulation(self, ti, note, loc):
        arts, drum = self.articulations[ti], self.types[ti] == "drumKit"
        raw = value(note, "InstrumentArticulation")
        if not drum and (not raw or not arts):
            return
        try:
            idx = int(raw)
            if not 0 <= idx < len(arts):
                raise ValueError()
        except ValueError:
            self.issue("DRUM_ARTICULATION_INVALID" if drum else "ARTICULATION_INVALID",
                       f"{loc} InstrumentArticulation={raw!r}, definitions={len(arts)}")
            return
        if not drum:
            # The desktop reader can overwrite explicit keyboard pitches and
            # discard their ties when it encounters the articulation last.
            if self.types[ti] == "electricPiano" and property_text(note, "Midi", "Number"):
                tags = [child.tag for child in note]
                if tags.index("Properties") < tags.index("InstrumentArticulation"):
                    self.issue("PIANO_NOTE_ORDER", f"{loc} write InstrumentArticulation before Properties")
            return
        # A GM pitch can also be an in-range index for a different instrument.
        art = arts[idx]
        pitch = property_text(note, "Midi", "Number")
        output = value(art, "OutputMidiNumber")
        inputs = value(art, "InputMidiNumbers").split()
        try:
            pitches = {int(p) for p in inputs + ([output] if output else [])}
            if any(not 0 <= p <= 127 for p in pitches) or (pitch and pitches and int(pitch) not in pitches):
                raise ValueError()
        except ValueError:
            self.issue("DRUM_ARTICULATION_MISMATCH",
                       f"{loc} index={idx} Midi={pitch!r} inputs={inputs} output={output!r}")

    def curve(self, node, prefix, loc):
        properties = node.findall("Properties/Property")
        fields = {p.get("name", "")[len(prefix):]: value(p, "Float")
                  for p in properties if p.get("name", "").startswith(prefix)}
        if not fields:
            return None
        try:
            values = {k: float(v) for k, v in fields.items() if k.endswith("Value") or "Offset" in k}
            offsets = [values[k] for k in ("OriginOffset", "MiddleOffset1", "MiddleOffset2",
                                            "DestinationOffset") if k in values]
            if (not all(math.isfinite(v) for v in values.values()) or offsets != sorted(offsets)
                    or any(not 0 <= x <= 100 for x in offsets)):
                raise ValueError()
            return values["OriginValue"], values["DestinationValue"]
        except (KeyError, ValueError):
            self.issue("BEND_CURVE_INVALID", f"{loc} {prefix} {fields}")
            return None

    def beat(self, key, beat, loc):
        curve = self.curve(beat, "WhammyBar", loc)
        pending = self.whammy.pop(key, None)
        if pending and (not curve or curve[0] != pending[0]):
            self.issue("BEND_RESET_RISK", f"{pending[1]} wheel={pending[0]} discontinuity before {loc}", "WARN")
        if curve and curve[1]:
            self.whammy[key] = curve[1], loc

    def note(self, key, note, board, loc):
        ti = key[0]
        self.articulation(ti, note, loc)
        string = property_text(note, "String", "String")
        if self.types[ti] == "electricBass" and not tab_error(note, board):
            midi = property_text(note, "Midi", "Number")
            expected = board[0][int(string)] + int(property_text(note, "Fret", "Fret"))
            if (midi.isdecimal() and int(midi) == expected - 12
                    and note.find('Properties/Property[@name="HarmonicType"]') is None):
                self.issue("BASS_OCTAVE", f"{loc} Midi={midi}, tuning + fret={expected}, check double transpose")
        curve = self.curve(note, "Bend", loc)
        if not string:
            return
        k = (*key, string)
        previous = self.bends.pop(k, None)
        tied = note.find('Tie[@destination="true"]') is not None
        if previous and (not tied or (curve and curve[0] != previous[0])):
            self.issue("BEND_RESET_RISK", f"{previous[1]} tied bend={previous[0]} broken before {loc}", "WARN")
        # A held note may legitimately end bent. Carry it only over an explicit tie.
        if note.find('Tie[@origin="true"]') is not None:
            end = curve[1] if curve else previous[0] if tied and previous else 0
            if end:
                self.bends[k] = end, loc

    def finish(self):
        for end, loc in (*self.whammy.values(), *self.bends.values()):
            self.issue("BEND_RESET_RISK", f"{loc} unclosed wheel or tie at score end ({end})", "WARN")
