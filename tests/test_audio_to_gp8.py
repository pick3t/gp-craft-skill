"""Portable tests use temporary synthetic PCM only. No checkpoints are necessary."""

import base64
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from scripts import gp8_validate
from scripts.audio_to_gp8 import media, worker
from scripts.audio_to_gp8.cards import cards, questions, reveal
from scripts.audio_to_gp8.common import (
    RATE,
    check_model,
    digest,
    read_json,
    verify_job,
    write_json,
)
from scripts.audio_to_gp8.compiler import compile_score
from scripts.audio_to_gp8.frets import TUNING, fret, optimize
from scripts.audio_to_gp8.phrase_review import RATES, SR, caption, window
from scripts.audio_to_gp8.report import readback, uncertain_regions, written_beats

ROOT = Path(__file__).resolve().parent.parent
CLI = [sys.executable, "-B", "-m", "scripts.audio_to_gp8"]
WORKER = [*CLI[:-1], "scripts.audio_to_gp8.worker"]
MEDIA = shutil.which("ffmpeg") and shutil.which("ffprobe")


def note(a, b, *p, **kw):
    return dict(a=a, b=b, p=list(p), vel=80, **kw)


def grid():
    return dict(
        bar=[0, 16, 32],
        cells_per_quarter=4,
        bpm=[120.0, 120.0],
        frames=[0, 2 * RATE, 4 * RATE],
        duration=4.0,
        fade_db=[0.0, 0.0],
        pickup_q=0.0,
        meter="4/4",
        tail_check=[],
        pulse_choice={"decision": "ambiguous"},
    )


class SafetyChecks(unittest.TestCase):
    def test_loader_error_stops_before_inference(self):
        from scripts.audio_to_gp8 import __main__ as host

        error = subprocess.CalledProcessError(
            127, ["ffmpeg"], stderr=b"could not load libblas.so.3"
        )
        with (
            patch.object(
                sys,
                "argv",
                [
                    "gp",
                    "run",
                    "input.wav",
                    "new",
                    "--basic-python",
                    "py",
                    "--checkpoints",
                    "models",
                ],
            ),
            patch.object(host, "launch") as execute,
            patch.object(host, "prepare") as prepare,
            patch("subprocess.run", side_effect=error),
            patch("sys.stderr", new_callable=io.StringIO) as stderr,
        ):
            with self.assertRaises(SystemExit):
                host.main()
            self.assertIn("libblas.so.3", stderr.getvalue())
            self.assertIn("host codec preflight", stderr.getvalue())
            execute.assert_not_called()
            prepare.assert_not_called()

    def test_missing_program_and_broken_output(self):
        for failure in (FileNotFoundError("ffmpeg"), subprocess.TimeoutExpired("ffmpeg", 15)):
            with (
                patch("subprocess.run", side_effect=failure),
                self.assertRaisesRegex(RuntimeError, "host ffmpeg"),
            ):
                media.preflight()
        with (
            patch.object(media, "ffmpeg", return_value=b""),
            self.assertRaisesRegex(RuntimeError, "WAV"),
        ):
            media.preflight()

    def test_wrong_entry(self):
        p = subprocess.run(
            [*WORKER, "--verify-only", "--job", "/"], cwd=ROOT, capture_output=True, text=True
        )
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("prepare", p.stderr)
        self.assertNotIn("IndexError", p.stderr)
        p = subprocess.run(
            [*CLI, "preflight"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            env=dict(os.environ, GP_WORKER_ONLY="1"),
        )
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("audio_to_gp8.worker", p.stderr)

    def test_model_hash_fail_closed(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "model"
            with self.assertRaises(ValueError):
                check_model(path, "")
            path.write_bytes(b"synthetic")
            receipt = digest(path)
            check_model(path, receipt)
            path.write_bytes(b"changed")
            with self.assertRaises(ValueError):
                check_model(path, receipt)

    def test_probes_before_first_model(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for sub in ("work", "out"):
                (root / sub).mkdir()
            with patch(
                "subprocess.run",
                side_effect=[
                    subprocess.CompletedProcess([], 0),
                    subprocess.CompletedProcess([], 1),
                ],
            ) as run:
                with self.assertRaisesRegex(RuntimeError, "audio-basicpitch"):
                    worker.run(root, "other-python", root, "cpu", True)
                self.assertEqual(run.call_count, 2)
                self.assertEqual([c.args[0][-1] for c in run.call_args_list], ["probe", "probe"])
                self.assertEqual(run.call_args.kwargs["env"]["PYTHONHASHSEED"], "0")

    def test_standard_library_compiler_import(self):
        subprocess.run(
            [
                sys.executable,
                "-B",
                "-S",
                "-c",
                "from scripts.audio_to_gp8.compiler import compile_score, finger; finger({})",
            ],
            cwd=ROOT,
            check=True,
        )


class PhysicalTests(unittest.TestCase):
    def test_paths_cover_range_and_legal_links(self):
        seq = [note(i, i + 1, p) for i, p in enumerate(range(40, 89))]
        optimize(seq)
        for n in seq:
            self.assertEqual(TUNING[n["string"]] + n["fret"], n["p"][0])
            self.assertTrue(0 <= n["fret"] <= 24)
        seq = optimize([note(0, 1, 59, link="hopo"), note(1, 2, 62, link="slide"), note(2, 3, 71)])
        self.assertEqual(len({n["string"] for n in seq}), 1)
        self.assertEqual([n.get("link") for n in seq], ["hopo", "slide", None])
        seq = optimize([note(0, 1, 40, link="hopo"), note(1, 2, 88)])
        self.assertNotIn("link", seq[0])

    def test_impossible_events_rejected(self):
        for seq in ([note(0, 2, 39)], [note(0, 2, 89)], [note(0, 2, 40, bend=[[0, 0], [100, 50]])]):
            with self.assertRaises(ValueError):
                optimize(seq)
        with self.assertRaises(ValueError):
            fret([note(0, 1, 40, 41)])
        with tempfile.TemporaryDirectory() as tmp:
            for bad in (
                {"lead": [note(0, 5, 45), note(4, 8, 48)]},
                {"drums": [note(0, 4, 80)]},
                {"rhythm": [note(0, 2, 45, 45)]},
                {"lead": [note(0, 33, 40)]},
            ):
                with self.assertRaises(ValueError):
                    compile_score(grid(), bad, b"", Path(tmp) / "draft.gp")
            self.assertFalse(list(Path(tmp).iterdir()))

    def test_weak_evidence_review(self):
        out = uncertain_regions(
            grid(),
            {"lowest": [[1, 2, 0.24, 0.42]]},
            dict(
                thin_tone_candidates=[2.25],
                unpitched_candidates=[],
                triplet_candidates=[],
                ornament_cues=[dict(time=0.2)],
            ),
            dict(octaves=[dict(tick=20)]),
            dict(density=dict(rapid=True)),
            dict(bass=dict(use=False), guitar=dict(use=True)),
        )
        self.assertEqual(len(out["regions"]), 2)
        self.assertEqual(out["regions"][1]["start_s"], 2.0)
        self.assertIn("octave", out["regions"][1]["reasons"])
        self.assertIn("half_double_tempo", out["checks"])
        self.assertIn("rapid_legato_and_swing", out["checks"])


@unittest.skipUnless(MEDIA, "FFmpeg tools required")
class Integration(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "private-name.flac"
        media.ffmpeg(
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=220:duration=4:sample_rate=48000",
            "-metadata",
            "title=fixture-only",
            str(self.source),
        )
        self.job = self.root / "job"
        media.prepare(self.source, self.job)

    def test_codecs_and_tags(self):
        report = media.preflight()
        self.assertEqual(set(report), {"mp3", "flac", "wav"})
        self.assertEqual(report["flac"], RATE // 4)
        self.assertEqual(verify_job(self.job)["frames"], RATE * 4)
        for p in (self.job / "input").iterdir():
            self.assertNotIn(b"fixture-only", p.read_bytes())
            self.assertNotIn(b"private-name", p.read_bytes())
        with self.assertRaises(FileExistsError):
            media.prepare(self.source, self.job)
        with (self.job / "input/input.wav").open("ab") as f:
            f.write(b"tag")
        with self.assertRaises(ValueError):
            verify_job(self.job)

    def test_anonymous_worker_and_tampering(self):
        cmd = [*WORKER, "--verify-only", "--job", str(self.job)]
        subprocess.run(cmd, cwd=ROOT, check=True)
        path = self.job / "input/backing.mp3"
        path.write_bytes(path.read_bytes()[:-1])
        p = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("has changed", p.stderr)

    @unittest.skipUnless(
        sys.platform == "linux" and shutil.which("bwrap") and Path("/usr/bin/python3").exists(),
        "optional Linux bwrap test",
    )
    def test_actual_root_mount(self):
        from scripts.audio_to_gp8.sandbox import launch

        runtime = self.root / "runtime"
        runtime.mkdir()
        launch(
            ROOT,
            self.job,
            runtime,
            ["/usr/bin/python3", *WORKER[1:], "--job", "/", "--verify-only"],
            False,
        )

    @unittest.skipUnless(shutil.which("node"), "Node.js required for alphaTab")
    def test_compile_validate_and_readback(self):
        parts = dict(
            lead=[
                note(0, 4, 60, link="hopo"),
                note(4, 8, 62, link="slide"),
                note(8, 12, 65),
                note(12, 20, 64, bend=[[0, 0], [50, 100], [100, 0]]),
                note(20, 24, 67, whammy=[[0, 0], [50, -50], [100, 0]]),
                note(24, 32, 65, pm=True),
            ],
            rhythm=[note(0, 16, 40, 47, 52), note(16, 32, 45, 52, 57)],
            keys=[note(0, 32, 60, 64, 67)],
            bass=[note(0, 16, 23), note(16, 32, 28)],
            drums=[note(0, 4, 36, 42), note(16, 20, 38)],
        )
        gp = self.job / "out/draft.gp"
        mp3 = (self.job / "input/backing.mp3").read_bytes()
        for path in (gp, self.root / "second.gp"):
            result = compile_score(grid(), parts, mp3, path, {0: "Em", 16: "Am"})
            self.assertEqual(result["validation"]["status"], "PASS")
        self.assertEqual(digest(gp), digest(self.root / "second.gp"))
        with self.assertRaises(FileExistsError):
            compile_score(grid(), parts, mp3, gp)
        res = subprocess.check_output(
            [
                sys.executable,
                "-B",
                "scripts/gp8_validate.py",
                "--strict",
                "--linear",
                "--json",
                str(gp),
            ],
            cwd=ROOT,
        )
        self.assertEqual(json.loads(res)[0]["sync_points"], 2)
        actual = readback(gp)
        self.assertEqual([t["attacks"] for t in actual["tracks"]], [6, 6, 3, 2, 3])
        self.assertEqual(actual["bars"], 2)
        self.assertEqual(actual["warnings"], [])
        self.assertEqual(actual["midi_zero"], 0)
        self.assertEqual(actual["differences"], 0)
        self.assertGreater(actual["notes"], sum(t["attacks"] for t in actual["tracks"]))
        wrong = written_beats(gp)
        wrong[0][0][0][1][0][4] = True
        with patch("scripts.audio_to_gp8.report.written_beats", return_value=wrong):
            with self.assertRaisesRegex(RuntimeError, "GPIF mismatch"):
                readback(gp)
        with ZipFile(gp) as z:
            self.assertEqual(z.read("Content/Assets/backing.mp3"), mp3)
            xml = z.read("Content/score.gpif")
        for token in (
            b"HopoOrigin",
            b"Slide",
            b"Bended",
            b"WhammyBar",
            b"PalmMuted",
            b"electricPiano",
        ):
            self.assertIn(token, xml)
        root = ET.fromstring(xml)
        notes = {n.get("id"): n for n in root.findall("Notes/Note")}
        for beat in root.findall("Beats/Beat"):
            strings = [notes[k].findtext(".//String") for k in beat.findtext("Notes", "").split()]
            strings = [s for s in strings if s is not None]
            self.assertEqual(len(strings), len(set(strings)))

    def test_desktop_container_and_sync_origin(self):
        # Nonzero pickup and tied keyboard chords cover desktop-only import failures.
        timing = grid()
        timing.update(frames=[2205, 2 * RATE + 2205, 4 * RATE + 2205], duration=4.05)
        parts = dict(lead=[note(0, 32, 60)], keys=[note(0, 32, 60, 64, 67)])
        gp = self.root / "desktop.gp"
        compile_score(timing, parts, (self.job / "input/backing.mp3").read_bytes(), gp)
        score = "Content/score.gpif"
        with ZipFile(gp) as z:
            files = {name: z.read(name) for name in z.namelist()}
        self.assertEqual(files["VERSION"], b"7.0")
        xml = files[score]
        self.assertIn(b"<EmbeddedFilePath><![CDATA[Content/Assets/backing.mp3]]>", xml)
        g = ET.fromstring(xml)
        self.assertTrue(g.findtext("GPVersion").startswith("8."))
        padding = int(g.findtext("BackingTrack/FramePadding"))
        frames = [int(n.text) for n in g.findall(".//Automation/Value/FrameOffset")]
        self.assertEqual(frames[0], 0)
        self.assertEqual([f - padding for f in frames], timing["frames"][:-1])
        self.assertTrue(g.findall('Notes/Note/Tie[@destination="true"]'))
        for n in g.findall("Notes/Note"):
            tags = [child.tag for child in n]
            self.assertLess(tags.index("InstrumentArticulation"), tags.index("Properties"))
        for field in g.findall("Tracks/Track/InstrumentSet//InputMidiNumbers"):
            self.assertFalse(field.text)

        def audit(members):
            path = self.root / "probe.gp"
            with ZipFile(path, "w") as z:
                for name, data in members.items():
                    if data is not None:
                        z.writestr(name, data)
            args = gp8_validate.parser().parse_args(["--linear", "--strict", str(path)])
            return gp8_validate.Audit(path, args).run(path)

        optional = ("meta.json", "Content/Preferences.json", "Content/BinaryStylesheet")
        self.assertEqual(audit({k: v for k, v in files.items() if k not in optional})["status"], "PASS")
        bad_path = xml.replace(b"<![CDATA[Content/Assets/backing.mp3]]>", b"Content/Assets/backing.mp3")
        bad_frame = xml.replace(b"<FrameOffset>0<", b"<FrameOffset>2205<")
        articulation = b"<InstrumentArticulation>0</InstrumentArticulation>"
        bad_notes = xml.replace(articulation, b"").replace(b"</Note>", articulation + b"</Note>")
        for code, change in (
            ("ZIP_VERSION", {"VERSION": b"8.0.0"}),
            ("ZIP_VERSION", {"VERSION": b"7.0\n"}),
            ("ZIP_VERSION", {"VERSION": None}),
            ("PART_CONFIG_MISSING", {"Content/PartConfiguration": None}),
            ("AUDIO_PATH_CDATA", {score: bad_path}),
            ("SYNC_ORIGIN", {score: bad_frame}),
            ("PIANO_NOTE_ORDER", {score: bad_notes}),
        ):
            with self.subTest(code=code):
                result = audit({**files, **change})
                self.assertEqual(result["status"], "FAIL")
                self.assertEqual(result["issues"][code]["level"], "ERROR")

    def test_factory_rse_and_midi_fallback(self):
        gp = self.root / "factory.gp"
        parts = dict(
            lead=[note(0, 32, 60)],
            rhythm=[note(0, 32, 40, 47, 52)],
            keys=[note(0, 32, 60, 64, 67)],
            bass=[note(0, 32, 33)],
            drums=[note(i, i + 1, pitch) for i, pitch in enumerate(
                (36, 38, 42, 46, 49, 57, 51, 43, 47, 50)
            )],
        )
        compile_score(grid(), parts, (self.job / "input/backing.mp3").read_bytes(), gp)
        with ZipFile(gp) as archive:
            xml = archive.read("Content/score.gpif")
        tracks = ET.fromstring(xml).findall("Tracks/Track")
        self.assertEqual(len(tracks), 5)
        self.assertEqual(xml.count(b"<Element><Name>Pitched</Name>"), 4)
        self.assertEqual(xml.count(b";Factory]]></Value>"), 5)
        self.assertNotIn(b"MIDI/", xml)
        for track, program, patch in zip(
            tracks, [29, 27, 4, 33, 0],
            ["Strat-Guitar", "Strat-Guitar", "MarkI-EPiano", "Pre-Bass", "Drumkit-Master"],
        ):
            self.assertEqual(track.findtext("AudioEngineState"), "RSE")
            sound = track.find("Sounds/Sound")
            self.assertEqual(sound.findtext("MIDI/Program"), str(program))
            self.assertEqual(sound.findtext("RSE/SoundbankPatch"), patch)
            self.assertTrue(sound.findtext("RSE/Pickups/Volumes"))
            self.assertTrue(sound.findtext("RSE/EffectChain/Effect/Parameters"))
            ref = track.findtext('Automations/Automation[Type="Sound"]/Value')
            self.assertEqual(ref, f'{sound.findtext("Path")};{sound.findtext("Name")};Factory')
            strip = track.find("RSE/ChannelStrip")
            params = strip.findtext("Parameters").split()
            self.assertEqual(len(params), 16)
            self.assertGreater(float(params[12]), 0)
            for i in (11, 12):
                self.assertEqual(strip.findtext(f'Automations/Automation[Type="DSPParam_{i}"]/Value'), params[i])
        self.assertEqual(tracks[2].findtext("InstrumentSet/Type"), "electricPiano")
        hits = {}
        for item in tracks[-1].findall("InstrumentSet/Elements/Element"):
            for art in item.findall("Articulations/Articulation"):
                hits[int(art.findtext("OutputMidiNumber"))] = (
                    item.findtext("SoundbankName"), art.findtext("OutputRSESound")
                )
        self.assertEqual(len(hits), 10)
        self.assertTrue(all(bank and stroke for bank, stroke in hits.values()))
        self.assertEqual(hits[36], ("Master-Kick", "pedal.hit.hit"))
        self.assertEqual(hits[42], ("Master-Hihat", "stick.hit.closed"))
        self.assertEqual(hits[46], ("Master-Hihat", "stick.hit.open"))
        self.assertNotEqual(hits[49][0], hits[57][0])

    def test_kit_cuts_ignore_guitar_subdivision(self):
        mp3 = (self.job / "input/backing.mp3").read_bytes()
        drums = [note(1, 5, 36, 42), note(6, 9, 38), note(15, 19, 36), note(20, 32, 42)]
        native = self.root / "native.gp"
        compile_score(grid(), dict(lead=[note(0, 32, 64)], drums=drums), mp3, native)
        expected = written_beats(native)[-1]
        self.assertEqual(expected[0][1][0], 240)
        for i, ds in enumerate([[3] * 8, [4] * 8, [6] * 8, [8] * 8, [3, 4, 6, 8] * 2]):
            meta = dict(
                grid(),
                bar=[0, 96, 192],
                cells_per_quarter=24,
                kit_resolution=4,
                divisions={"lead": ds},
            )
            parts = dict(
                lead=[note(0, 192, 64)], drums=[dict(n, a=n["a"] * 6, b=n["b"] * 6) for n in drums]
            )
            gp = self.root / f"mixed-{i}.gp"
            compile_score(meta, parts, mp3, gp, scale=6)
            self.assertEqual(written_beats(gp)[-1], expected)
        parts["drums"][0]["a"] += 1
        with self.assertRaisesRegex(ValueError, "off its native grid"):
            compile_score(meta, parts, mp3, self.root / "invalid.gp", scale=6)

    def test_offline_cards_and_private_key(self):
        media.ffmpeg(
            "-f",
            "lavfi",
            "-i",
            "aevalsrc=0.2*sin(440*PI*t)|0.3*sin(660*PI*t):d=4",
            str(self.job / "out/audition.flac"),
        )
        write_json(
            self.job / "out/uncertain_regions.json",
            dict(regions=[dict(start_s=0.25, end_s=0.5), dict(start_s=0.75, end_s=1)]),
        )
        # No-separation jobs store a copy of the mix under the stem filename.
        (self.job / "work/stems").mkdir()
        shutil.copyfile(self.source, self.job / "work/stems/guitar.wav")
        write_json(self.job / "work/core.json", dict(separation=False))
        directory = self.root / "review"
        with patch("secrets.randbelow", side_effect=[0, 1]):
            cards(self.job, self.source, directory)
        key = read_json(directory / "private.json")
        html = (directory / "review.html").read_text(encoding="utf-8")
        self.assertEqual(key["draft"], {"1": "A", "2": "B"})
        self.assertEqual(key["review_sha256"], digest(directory / "review.html"))
        for text in ("private-name", "fixture-only", "private.json", "http:", "https:", "draft"):
            self.assertNotIn(text, html)
        clips = re.findall(r"data:audio/wav;base64,([^\"]+)", html)
        self.assertEqual(len(clips), 36)
        self.assertIn("音高与 TAB 为单声部估计", html)
        self.assertIn("未提供独立分轨", html)
        self.assertEqual((directory / "private.json").stat().st_mode & 0o777, 0o400)
        for i, encoded in enumerate(clips):
            with wave.open(io.BytesIO(base64.b64decode(encoded)), "rb") as wav:
                self.assertEqual(wav.getnchannels(), 1 + int(i % 6 >= 4))
                self.assertEqual(wav.getframerate(), SR)
                self.assertAlmostEqual(wav.getnframes() * RATES[(i // 6) % 3] / SR, 3.2, places=3)

    def test_blind_event_phrases_and_stereo(self):
        import numpy as np

        from scripts.audio_to_gp8.cards import loudness

        out = self.job / "out"
        media.ffmpeg(
            "-f",
            "lavfi",
            "-i",
            "aevalsrc=0.2*sin(440*PI*t)|0.3*sin(660*PI*t):d=4",
            str(out / "audition.flac"),
        )
        write_json(out / "uncertain_regions.json", dict(regions=[dict(start_s=1.45, end_s=1.7)]))
        first = [
            dict(
                onset_sec=t,
                offset_sec=t + 0.19,
                sounding_pitch=64,
                string=2,
                fret=5,
                track_id="fixture-only",
            )
            for t in (0.25, 0.5, 0.75, 1, 1.25, 1.5, 1.75, 2, 2.25, 2.5, 2.75, 3, 3.25, 3.5)
        ]
        other = first.copy()
        other[5] = dict(
            first[5],
            sounding_pitch=65,
            fret=6,
            articulation=["Bend"],
            pitch_curve=[[1.5, 0], [1.69, 100]],
        )
        write_json(out / "guitar_events.json", dict(events=first))
        alternate = self.root / "private-name.json"
        write_json(alternate, dict(events=other))
        directory = self.root / "review"
        subprocess.run(
            [
                *CLI,
                "cards",
                str(self.job),
                str(alternate),
                str(directory),
                "--limit",
                "2",
                "--stem",
                str(self.source),
            ],
            check=True,
        )
        key = read_json(directory / "private.json")
        html = (directory / "review.html").read_text(encoding="utf-8")
        self.assertEqual(sum(k["agreement"] for k in key["cards"].values()), 1)
        for text in (
            "fixture-only",
            "private-name",
            "draft",
            "音高与 TAB 为单声部估计",
            "http:",
            "https:",
        ):
            self.assertNotIn(text, html)
        for label in (
            "目标对比区",
            "推弦",
            "E4 (329.6 Hz)",
            "F4 (349.2 Hz)",
            "共同出错",
            "A/B 都对",
            "A/B 都错",
            "无法判断",
            "both_wrong",
            "both_right",
            "requestAnimationFrame",
            "左原曲 / 右 A",
            "左原曲 / 右 B",
            "±0.5s",
        ):
            self.assertIn(label, html)
        self.assertEqual(html.count('class="band"'), 4)
        self.assertEqual(html.count('class="fret focus"'), 4)
        self.assertGreater(html.count('class="fret context"'), 12)
        matrix = json.loads(re.search(r"const tracks=(.*);", html)[1])
        for index, groups in enumerate(matrix):
            self.assertEqual(len(groups), 3)
            for group in groups:
                self.assertEqual(len(group), 6)
                clips = []
                for uri in group:
                    with wave.open(
                        io.BytesIO(base64.b64decode(uri.split(",")[1], validate=True))
                    ) as wav:
                        pcm = (
                            np.frombuffer(wav.readframes(wav.getnframes()), "<i2").astype(float)
                            / 32768
                        )
                        self.assertLess(float(np.max(abs(pcm))), 0.89)
                        clips.append(pcm.reshape(-1, wav.getnchannels()).squeeze())
                self.assertEqual(len({len(x) for x in clips}), 1)
                self.assertLess(np.ptp([loudness(c) for c in clips]), 0.1)
                for stereo, side in zip(clips[4:], clips[2:4]):
                    self.assertGreater(np.corrcoef(stereo[:, 0], clips[0])[0, 1], 0.999)
                    self.assertGreater(np.corrcoef(stereo[:, 1], side)[0, 1], 0.999)
                if key["cards"][str(index)]["agreement"]:
                    self.assertTrue(np.array_equal(clips[2], clips[3]))
                else:
                    self.assertGreater(np.corrcoef(clips[2][:SR], clips[3][:SR])[0, 1], 0.999)
                    self.assertLess(np.corrcoef(clips[2], clips[3])[0, 1], 0.98)


class Ballots(unittest.TestCase):
    def test_old_and_new_ballots(self):
        key = dict(id="1", draft={"1": "A", "2": "B"})
        for votes in (["both_wrong", "both_right"], ["相同", "无法判断"], ["equal", "unsure"]):
            out = reveal(key, dict(id="1", votes=votes))
            self.assertTrue(all(r["chosen"] is None for r in out))
        self.assertEqual(
            [r["chosen"] for r in reveal(key, dict(id="1", votes=["A", "A"]))],
            ["draft", "alternate"],
        )
        for ballot in (
            dict(id="2", votes=["A", "B"]),
            dict(id="1", votes=["A"]),
            dict(id="1", votes=["A", "bad"]),
        ):
            with self.assertRaises(ValueError):
                reveal(key, ballot)

    def test_window_rests_and_voice_filter(self):
        n = dict(onset_sec=1.5, offset_sec=1.7, string=2, fret=5, sounding_pitch=64, track_id=0)
        other = dict(n, sounding_pitch=65, fret=6, articulation=["private-name"])
        self.assertNotIn("private-name", caption(other))
        before = [dict(n, onset_sec=t, offset_sec=t + 0.3) for t in (0.4, 0.7, 1, 1.3)]
        after = [dict(n, onset_sec=t, offset_sec=t + 0.19) for t in (2, 2.3)]
        streams = [before + [n, dict(before[0], track_id=1)], [other] + after]
        start, length, lo, hi, context = window([n, other], streams, 4)
        self.assertEqual(len(context), 6)
        self.assertTrue(all(e["offset_sec"] <= lo or e["onset_sec"] >= hi for e in context))
        self.assertTrue(0 <= start <= lo < hi <= start + length <= 4)
        self.assertEqual(questions(streams, [(1.4, 1.75)], 1), [([n, other], False)])
        with self.assertRaises(ValueError):
            window([n, other], streams, 1)


class PublicFiles(unittest.TestCase):
    def test_reject_private_names_and_binary_files(self):
        from scripts.audit_public import inspect, normalized

        terms = {normalized("Fixture Label")}
        self.assertIn("excluded name", inspect(Path("source.py"), b"fixture_label", terms))
        self.assertIn(
            "personal path",
            inspect(Path("source.py"), ("/" + "home" + "/example/tmp").encode(), terms),
        )
        self.assertIn(
            "non-public IP",
            inspect(Path("source.py"), b".".join([b"192", b"168", b"1", b"2"]), terms),
        )
        self.assertTrue(inspect(Path("file.gp"), b"PK", terms))
        self.assertTrue(inspect(Path("review.html"), b"generated", terms))
        template = Path("scripts/audio_to_gp8/review.html")
        self.assertFalse(inspect(template, b"@@CARDS@@", terms))
        self.assertIn(
            "embedded resource", inspect(template, b"data:audio/wav;base64," + b"A" * 90, terms)
        )
        self.assertTrue(inspect(Path("source.py"), bytes([0, 3, 8]), terms))
        self.assertFalse(inspect(Path("source.py"), b"pass", terms))
