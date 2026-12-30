"""Hand-built GPIF miniatures, with local, single-field corruptions."""
from pathlib import Path
import sys
import tempfile
import unittest
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import gp8_layout as layout
import gp8_validate as gp
import gpsv_views as gv

KEYS, GRAND, BASS, GUITAR, DRUMS = "electricPiano", "acousticPiano", "electricBass", "electricGuitar", "drumKit"
VIEW = "Content/ScoreViews/{}.gpsv"
TUNING = '<Property name="Tuning"><Pitches>40 45 50 55 59 64</Pitches></Property>'


def miniature(*kinds, ids=(), labels=(), grace=False, blank=False):
    tracks, bars, voices, beats, notes, refs = [], [], [], [], [], []
    for t, kind in enumerate(kinds):
        primary, secondary = (9, 9) if kind == DRUMS else (t*2, t*2+1)
        arts = ""
        if kind == DRUMS:
            arts = "<Elements>" + "".join(
                f"<Element><Articulations><Articulation><OutputMidiNumber>{n}</OutputMidiNumber>"
                "</Articulation></Articulations></Element>" for n in (38, 36)) + "</Elements>"
        staves = []
        for s in range(2 if kind == GRAND else 1):
            board = fret = articulation = ""
            midi = 60
            if kind in (GUITAR, BASS):
                board = TUNING if kind == GUITAR else TUNING.replace("40 45 50 55 59 64", "28 33 38 43")
                board += '<Property name="FretCount"><Number>24</Number></Property>'
                fret = ('<Property name="String"><String>0</String></Property>'
                        '<Property name="Fret"><Fret>3</Fret></Property>')
                midi = 43 if kind == GUITAR else 31
            if kind == DRUMS:
                midi = 36
                articulation = "<InstrumentArticulation>1</InstrumentArticulation>"
            diagram = ('<Property name="DiagramCollection"><Items><Item id="0" name="C">'
                       '<Diagram stringCount="6" fretCount="5"/></Item></Items></Property>')
            staves.append(f"<Staff><Properties>{board}{diagram}</Properties></Staff>")
            k = len(refs)
            refs.append(str(k))
            bars.append(f'<Bar id="{k}"><Voices>{k} -1 -1 -1</Voices></Bar>')
            slots = f"g{k} {k}" if grace else str(k)
            voices.append(f'<Voice id="{k}"><Beats>{slots}</Beats></Voice>')
            if grace:
                beats.append(f'<Beat id="g{k}"><GraceNotes>BeforeBeat</GraceNotes>'
                             f'<Rhythm ref="0"/><Notes>{k}</Notes></Beat>')
            chord = "<Chord><![CDATA[0]]></Chord>" if (t, s) in labels else ""
            beats.append(f'<Beat id="{k}"><Rhythm ref="0"/>{chord}<Notes>{k}</Notes></Beat>')
            notes.append(f'<Note id="{k}"><Properties>{fret}<Property name="Midi">'
                         f'<Number>{midi}</Number></Property></Properties>{articulation}</Note>')
        tracks.append(f'<Track id="{t+10}"><Name>T{t}</Name><InstrumentSet><Type>{kind}</Type>{arts}'
                      f'</InstrumentSet><Staves>{"".join(staves)}</Staves><AudioEngineState>MIDI</AudioEngineState>'
                      f'<MidiConnection><Port>1</Port><PrimaryChannel>{primary}</PrimaryChannel>'
                      f'<SecondaryChannel>{secondary}</SecondaryChannel></MidiConnection>'
                      f'<Sounds><Sound><Path>Bank/{t}</Path><Name/><Role>Factory</Role></Sound></Sounds>'
                      f'<Automations><Automation><Type>Sound</Type><Value>Bank/{t};;Factory</Value>'
                      '</Automation></Automations></Track>')
    views = "".join(f'<ScoreView id="{i}"/>' for i in ids)
    order = " ".join(str(t + 10) for t in range(len(kinds)))
    masters = f'<MasterBar><Time>4/4</Time><Bars>{" ".join(refs)}</Bars></MasterBar>'
    if blank:
        masters += f'<MasterBar><Bars>{" ".join(["-1"] * len(refs))}</Bars></MasterBar>'
    return (f'<GPIF><GPVersion>8.1.0</GPVersion><GPRevision>13000</GPRevision>'
            f'<MasterTrack><Tracks>{order}</Tracks><Automations><Automation><Type>Tempo</Type>'
            f'<Bar>0</Bar><Value>120 2</Value></Automation></Automations></MasterTrack>'
            f'<Tracks>{"".join(reversed(tracks))}</Tracks><ScoreViews>{views}</ScoreViews>'
            f'<MasterBars>{masters}</MasterBars><Bars>{"".join(bars)}</Bars>'
            f'<Voices>{"".join(voices)}</Voices><Beats>{"".join(beats)}</Beats>'
            f'<Notes>{"".join(notes)}</Notes><Rhythms><Rhythm id="0"><NoteValue>Whole</NoteValue>'
            '</Rhythm></Rhythms></GPIF>').encode()


def mutate(blob, path, replacement):
    """Change one length-delimited protobuf field and recalculate parent lengths."""
    if not path:
        return replacement
    tag, index = path[0]
    msg = gp.wire(blob)
    msg[tag][index] = mutate(msg[tag][index], path[1:], replacement)
    return b"".join(gv.field_bytes(k, v) if isinstance(v, bytes) else gv.field_int(k, v)
                    for k, items in msg.items() for v in items)


class MultiTrack(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.src = Path(tmp.name) / "input.gp"
        self.dst = Path(tmp.name) / "output.gp"

    def audit(self, xml, files=None, strict=True):
        if files is None:
            files = gv.build_views_from_gpif(xml)
        with ZipFile(self.src, "w") as z:
            z.writestr("VERSION", b"7.0")
            z.writestr(layout.SCORE, xml)
            for k, v in files.items():
                z.writestr(k, v)
        opts = gp.parser().parse_args([str(self.src)])
        opts.strict = strict
        return gp.Audit(self.src, opts).run(self.src)

    def good(self, xml, files=None):
        result = self.audit(xml, files)
        self.assertEqual(result["status"], "PASS", result["issues"])
        return result

    def bad(self, code, xml, files=None):
        result = self.audit(xml, files)
        self.assertIn(code, result["issues"], result)
        self.assertEqual(result["status"], "FAIL")
        return result["issues"]

    def test_electric_piano_name_only_and_two_slots(self):
        xml = miniature(KEYS, labels=[(0, 0)])
        xml = xml.replace(b'<Beats>0</Beats>', b'<Beats>0 0</Beats>').replace(b'Whole', b'Half')
        result = self.good(xml)
        self.assertEqual(result["part_configuration"]["masks"], [[1]])
        self.assertEqual(result["gpsv_labels"], {"1.gpsv": 2})
        self.assertEqual(result["gpsv_rows"]["1.gpsv"], [(0, 0, 0)])
        extra = xml.replace(b"<Staff><Properties>", b"<Staff><Properties>" + TUNING.encode())
        self.assertEqual(self.good(extra)["part_configuration"]["masks"], [[1]])

    def test_mixed_grace_and_empty_bar(self):
        xml = miniature(GUITAR, GUITAR, KEYS, ids=(1, 2, 3, 4), labels=[(2, 0)], grace=True, blank=True)
        files = gv.build_views_from_gpif(xml, [(0, 1), (1, 1)])
        result = self.good(xml, files)
        self.assertEqual(result["part_configuration"]["masks"], [[3, 3, 1], [3], [3], [1]])
        self.assertEqual(list(map(len, result["gpsv_rows"].values())), [5, 2, 2, 1])
        self.assertEqual(list(gp.glyphs(gp.wire(files[VIEW.format(1)]))), [(2, 0, 0, 1)])
        gv.rebuild_gp(self.src, self.dst)
        with ZipFile(self.dst) as z:
            self.assertEqual(z.read(layout.PART), files[layout.PART])
            self.assertEqual(len(gp.wire(z.read(VIEW.format(4)))[5]), 1)

    def test_grand_staff_followed_by_guitar(self):
        xml = miniature(GRAND, GUITAR, ids=(0, 5, 2), labels=[(0, 1), (1, 0)])
        result = self.good(xml)
        self.assertEqual(result["gpsv_rows"]["0.gpsv"], [(0, 0, 0), (0, 1, 0), (1, 0, 0), (1, 0, 1)])
        self.assertEqual(result["gpsv_rows"]["5.gpsv"], [(0, 0, 0), (0, 1, 0)])
        self.assertEqual(result["gpsv_labels"], {"0.gpsv": 2, "5.gpsv": 1, "2.gpsv": 1})

    def test_tab_only_and_source_preservation(self):
        xml = miniature(GUITAR, ids=(0, 1), labels=[(0, 0)])
        files = gv.build_views_from_gpif(xml, view_masks=[[2], [3]])
        files[layout.PART] = gv.build_part_configuration([[2], [3]], [0, 1], 1)
        files[layout.LAYOUT] = bytes.fromhex("000000070300ffff00000001")
        files["Content/Assets/sample"] = b"test"
        for i in (0, 1):
            files[f"Content/Stylesheets/scoreview{i}.gpss"] = bytes([i+1])
        files[VIEW.format(1)] = gv.field_bytes(2, b"Part")
        result = self.good(xml, files)
        self.assertEqual(result["gpsv_rows"]["0.gpsv"], [(0, 0, 1)])
        original = self.src.read_bytes()
        gv.rebuild_gp(self.src, self.dst)
        with ZipFile(self.dst) as z:
            for k, data in files.items():
                if k != VIEW.format(1):
                    self.assertEqual(z.read(k), data)
            self.assertEqual(z.read(layout.SCORE), xml)
            self.assertEqual(gp.one(gp.wire(z.read(VIEW.format(1))), 2), b"Part")
        with self.assertRaises(ValueError):
            gv.rebuild_gp(self.src, self.src)
        self.assertEqual(self.src.read_bytes(), original)

    def test_known_crash_type_independent_of_views(self):
        xml = miniature(KEYS)
        files = gv.build_views_from_gpif(xml)
        bad = xml.replace(b"electricPiano", b"piano")
        result = self.audit(bad, files, strict=False)
        self.assertEqual(result["status"], "FAIL")
        self.assertEqual(set(result["issues"]), {"GP8_UNSAFE_INSTRUMENT_TYPE"})
        with self.assertRaisesRegex(ValueError, "candidate rejected"):
            gv.rebuild_gp(self.src, self.dst)
        self.assertFalse(self.dst.exists())
        unknown = xml.replace(b"electricPiano", b"futureKeys")
        self.assertEqual(self.audit(unknown, strict=False)["status"], "WARN")
        self.bad("INSTRUMENT_TYPE_UNKNOWN", unknown)

    def test_sound_references_track_local_and_rse(self):
        xml = miniature(GUITAR, KEYS)
        for ref in (b"Bank/0;;Factory", b"Bank/1;wrong;Factory", b"Bank/1;;User", b"Bank/1"):
            with self.subTest(ref=ref):
                self.bad("SOUND_REF", xml.replace(b"Bank/1;;Factory", ref))
        rse = miniature(KEYS).replace(b">MIDI<", b">RSE<")
        self.bad("RSE_PATCH_UNVERIFIED", rse)
        self.good(rse.replace(b"</Sound>", b"<RSE><SoundbankPatch>Keys</SoundbankPatch></RSE></Sound>"))

    def test_silent_rse_definitions_fail_even_without_strict(self):
        keys = miniature(KEYS).replace(b">MIDI<", b">RSE<")
        piano = keys.replace(b"</Sound>", b"<RSE><SoundbankPatch>MarkI-EPiano</SoundbankPatch></RSE></Sound>")
        drum = miniature(DRUMS).replace(b">MIDI<", b">RSE<")
        partial = drum.replace(b"</Articulation>", b"<OutputRSESound>hit</OutputRSESound></Articulation>", 1)
        element = b"<Elements><Element><Name>Pitched</Name><Type>pitched</Type></Element></Elements>"
        plain = piano.replace(b"</InstrumentSet>", element + b"</InstrumentSet>")
        self.good(plain)
        self.good(miniature(KEYS).replace(b"Bank/0", b"MIDI/4"))
        for code, xml in (
            ("RSE_MIDI_PATH", piano.replace(b"Bank/0", b"MIDI/4")),
            ("RSE_PATCH_UNVERIFIED", keys),
            ("RSE_DRUM_OUTPUT", partial),
            ("RSE_ELEMENT_CDATA", plain.replace(b">Pitched<", b"><![CDATA[Pitched]]><")),
            ("RSE_ELEMENT_MISSING", plain.replace(b"<Name>Pitched</Name>", b"<Name/>")),
            ("RSE_SOUND_MISSING", piano.split(b"<Sounds>")[0] + piano.split(b"</Sounds>")[1]),
        ):
            with self.subTest(code=code):
                result = self.audit(xml, strict=False)
                self.assertEqual(result["status"], "FAIL")
                self.assertEqual(result["issues"][code]["level"], "ERROR")

    def test_invalid_configuration_and_declarations(self):
        xml = miniature(KEYS, ids=(0, 1))
        files = gv.build_views_from_gpif(xml)
        raw = files[layout.PART]
        for data in (b"", raw[:-1], raw[:7], raw + b"x", raw[:-1] + b"\x02",
                     gv.build_part_configuration([[1]]), gv.build_part_configuration([[1, 1], [1]])):
            with self.subTest(data=data):
                self.bad("PART_CONFIG_INVALID", xml, {**files, layout.PART: data})
        self.bad("GPSV_ID_INVALID", xml.replace(b'ScoreView id="1"', b'ScoreView id="0"'), files)
        self.bad("GPSV_STYLE_INVALID", xml, {**files, "Content/Stylesheets/scoreview4.gpss": b"x"})
        other = {**files, layout.PART: raw[:9] + b"\x80" + raw[10:]}
        self.assertEqual(self.audit(xml, other, strict=False)["status"], "WARN")
        with self.assertRaisesRegex(ValueError, "unsupported mask"):
            gv.rebuild_gp(self.src, self.dst)
        self.assertFalse(self.dst.exists())

    def test_no_gpsv_legacy_and_masks(self):
        xml = miniature(KEYS)
        self.good(xml, {})
        self.good(xml, {layout.PART: gv.build_part_configuration([[1]])})
        self.good(xml, {layout.PART: gv.build_part_configuration([[1]])[:9] + b"\x04" + bytes(4)})
        self.bad("TAB_WITHOUT_TUNING", xml, {layout.PART: gv.build_part_configuration([[3]])})
        with self.assertRaisesRegex(ValueError, "TAB"):
            gv.build_views_from_gpif(xml, view_masks=[[2]])

    def test_malformed_tuning_and_frets(self):
        xml = miniature(BASS)
        files = gv.build_views_from_gpif(xml)
        for value in (b"", b"-1", b"bad", b"28 200"):
            self.bad("TAB_WITHOUT_TUNING", xml.replace(b"28 33 38 43", value), files)
        for before, after in ((b"<String>0", b"<String>4"), (b"<String>0", b"<String>-1"),
                              (b"<Fret>3", b"<Fret>-2147483648"), (b"<Fret>3", b"<Fret>-1"),
                              (b"<Fret>3", b"<Fret>25"), (b"<Fret>3", b"<Fret>bad")):
            with self.subTest(after=after):
                self.bad("TAB_NOTE_UNMAPPED", xml.replace(before, after), files)
        self.bad("BASS_OCTAVE", xml.replace(b"<Number>31", b"<Number>19"), files)
        self.assertEqual(self.good(xml)["part_configuration"]["masks"], [[3]])

    def test_no_chord_part_cannot_be_masked_by_good_full_view(self):
        xml = miniature(GUITAR, KEYS)
        files = gv.build_views_from_gpif(xml)
        fake = gv.build_score_view("Part", [1], {(1, 0): 1}, set(), [(0, 1)], 1)
        files[VIEW.format(3)] = fake
        issues = self.bad("GPSV_NOTATION_MISMATCH", xml, files)
        self.assertIn("TAB_WITHOUT_TUNING", issues)
        self.assertIn("3.gpsv", issues["TAB_WITHOUT_TUNING"]["examples"][0])

    def test_independent_system_bar_beat_and_glyph_failures(self):
        xml = miniature(KEYS, labels=[(0, 0)])
        files = gv.build_views_from_gpif(xml)
        path = VIEW.format(1)
        row = [(5, 0), (2, 0)]
        lane = [(4, 0), (13, 1)]
        key = [(1, 0), (1, 0), (2, 0)]
        for target, value, code in (
            ([(4, 0), (1, 0), (1, 1), (2, 0)], gv.address(0, 0, 1), "GPSV_SYSTEM_RANGE"),
            (lane + [(9, 0)], gv.address(0, 0, 1), "GPSV_NOTATION_MISMATCH"),
            (row + key, gv.address(0, 1, 0), "GPSV_SEAT_INVALID"),
            (row + [(13, 0)] + key, gv.address(2, 0, 0), "GPSV_SEAT_INVALID"),
            (row + [(13, 0)] + key[:-1] + [(5, 0)], gv.field_int(1, 3), "GPSV_SLOT_INVALID"),
            (lane + [(11, 0), (11, 0), (9, 0)] + key, gv.address(0, 0, 1), "GPSV_NOTATION_MISMATCH"),
            (lane + [(11, 0)], b"", "GPSV_MISSING"),
        ):
            with self.subTest(path=target):
                self.bad(code, xml, {**files, path: mutate(files[path], target, value)})

    def test_chord_grace_and_diagram_guards(self):
        xml = miniature(GUITAR, grace=True, labels=[(0, 0)])
        files = gv.build_views_from_gpif(xml)
        self.bad("GRACE_CHORD", xml.replace(b"</GraceNotes>", b"</GraceNotes><Chord><![CDATA[0]]></Chord>"), files)
        for bad in (b'<Fret string="6" fret="1"/>', b'<Fret string="0" fret="-1"/>',
                    b'<Fret string="0" fret="7"/>'):
            self.bad("DIAGRAM_FRET", xml.replace(b'fretCount="5"/>', b'fretCount="5">' + bad + b'</Diagram>'))
        self.bad("NAME_HIDDEN", xml.replace(b'fretCount="5"/>',
                 b'fretCount="5"><Property name="ShowName" value="false"/></Diagram>'))

    def test_layout_visibility_and_hidden_system_edge(self):
        xml = miniature(KEYS, GUITAR)
        files = gv.build_views_from_gpif(xml)
        files[layout.LAYOUT] = bytes.fromhex("000000060100ff00ffff00000000")
        self.bad("GPSV_SYSTEM_RANGE", xml, files)
        rebuilt = gv.build_views_from_gpif(xml, existing=files)
        result = self.good(xml, rebuilt)
        self.assertEqual(result["gpsv_rows"]["1.gpsv"], [(0, 0, 0)])
        self.assertEqual(result["gpsv_rows"]["3.gpsv"], [(1, 0, 0), (1, 0, 1)])
        self.assertEqual(rebuilt[layout.LAYOUT], files[layout.LAYOUT])
        self.bad("LAYOUT_CONFIG_INVALID", xml, {**files, layout.LAYOUT: b"x"})

    def test_bad_order_and_second_voice(self):
        xml = miniature(KEYS, GUITAR)
        files = gv.build_views_from_gpif(xml)
        self.bad("TRACK_ORDER", xml.replace(b"10 11", b"11 11"), files)
        self.bad("GPSV_ID_INVALID", xml.replace(b"<ScoreViews>", b'<ScoreViews><ScoreView id="8"/>'), files)
        xml = miniature(GUITAR)
        files = gv.build_views_from_gpif(xml)
        invalid = xml.replace(b"0 -1 -1 -1", b"0 1 -1 -1").replace(
            b"</Voices><Beats>", b'<Voice id="1"><Beats>1</Beats></Voice></Voices><Beats>').replace(
            b"</Beats><Notes>", b'<Beat id="1"><Rhythm ref="0"/><Notes>1</Notes></Beat></Beats><Notes>').replace(
            b"</Notes><Rhythms>", b'<Note id="1"/></Notes><Rhythms>')
        issues = self.bad("TAB_NOTE_UNMAPPED", invalid, files)
        self.assertIn("V2", issues["TAB_NOTE_UNMAPPED"]["examples"][0])
        with self.assertRaisesRegex(ValueError, "invalid TAB"):
            gv.rebuild_gp(self.src, self.dst)

    def test_drums_gm_pitch_is_not_a_local_index(self):
        xml = miniature(DRUMS)
        result = self.good(xml)
        self.assertEqual(result["tracks"][0]["articulations"], 2)
        self.assertEqual(result["part_configuration"]["masks"], [[1]])
        for raw in (b"-1", b"2", b"36", b"38", b"x"):
            self.bad("DRUM_ARTICULATION_INVALID", xml.replace(b"Articulation>1<", b"Articulation>" + raw + b"<"))
        self.bad("DRUM_ARTICULATION_MISMATCH", xml.replace(b"Articulation>1<", b"Articulation>0<"))
        self.good(xml.replace(b"Articulation>1<", b"Articulation>0<").replace(b"<Number>36", b"<Number>38"))
        self.bad("DRUM_CHANNEL", xml.replace(b"Channel>9", b"Channel>10"))
        self.bad("DRUM_CHANNEL", xml.replace(b"SecondaryChannel>9", b"SecondaryChannel>0"))

    def test_gm_number_inside_large_table_still_needs_pitch_match(self):
        xml = miniature(DRUMS)
        extra = b"<Articulation><OutputMidiNumber>60</OutputMidiNumber></Articulation>" * 38
        xml = xml.replace(b"</Articulations>", extra + b"</Articulations>")
        # The second original articulation now has index 39, after the expanded first element.
        xml = xml.replace(b"Articulation>1<", b"Articulation>39<")
        self.good(xml)
        self.bad("DRUM_ARTICULATION_MISMATCH", xml.replace(b"Articulation>39<", b"Articulation>36<"))

    def test_instrument_automation_switch_and_native_rse_mapping(self):
        xml = miniature(DRUMS).replace(b">MIDI<", b">RSE<")
        xml = xml.replace(b"</Articulation>", b"<OutputRSESound>hit</OutputRSESound></Articulation>")
        xml = xml.replace(b"</Sounds>", b"<Sound><Path>Alt</Path><Name/><Role>User</Role></Sound></Sounds>")
        xml = xml.replace(b"</Automation></Automations></Track>", b"</Automation><Automation>"
                          b"<Type>Sound</Type><Value>Alt;;User</Value></Automation></Automations></Track>")
        self.good(xml)
        self.bad("SOUND_REF", xml.replace(b"Alt;;User", b"Alt;;Factory"))

    def test_channels_reservations_conflicts_and_ports(self):
        xml = miniature(BASS, GUITAR, DRUMS)
        self.good(xml)
        for role in (b"PrimaryChannel>0", b"SecondaryChannel>1"):
            self.bad("MIDI_DRUM_CHANNEL_RESERVED", xml.replace(role, role[:-1] + b"9"))
            for other in (b"2", b"3"):
                conflict = xml.replace(role, role[:-1] + other)
                self.bad("MIDI_CHANNEL_CONFLICT", conflict)
        separate = conflict.replace(b"<Port>1</Port><PrimaryChannel>0", b"<Port>2</Port><PrimaryChannel>0")
        self.good(separate)
        self.good(xml.replace(b"SecondaryChannel>1", b"SecondaryChannel>0"))
        self.bad("MIDI_CHANNEL", xml.replace(b"PrimaryChannel>2", b"PrimaryChannel>16"))

    def test_wheel_reset_vs_held_note(self):
        xml = miniature(GUITAR)
        curve = (b'<Property name="WhammyBarOriginValue"><Float>0</Float></Property>'
                 b'<Property name="WhammyBarDestinationValue"><Float>100</Float></Property>')
        wheel = xml.replace(b"</Beat>", b"<Properties>" + curve + b"</Properties></Beat>")
        self.bad("BEND_RESET_RISK", wheel)
        self.good(wheel.replace(b"<Float>100", b"<Float>0"))
        self.bad("BEND_CURVE_INVALID", wheel.replace(b"<Float>100", b"<Float>nan"))
        held = xml.replace(b"</Properties></Note>", curve.replace(b"WhammyBar", b"Bend") + b"</Properties></Note>")
        self.good(held)
        self.bad("BEND_RESET_RISK", held.replace(b"</Note>", b'<Tie origin="true"/></Note>'))
