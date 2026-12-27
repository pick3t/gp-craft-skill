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

from scripts.audio_to_gp8 import media, worker
from scripts.audio_to_gp8.cards import cards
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
from scripts.audio_to_gp8.report import readback, uncertain_regions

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
        self.assertEqual(len(clips), 6)
        for encoded in clips:
            with wave.open(io.BytesIO(base64.b64decode(encoded)), "rb") as wav:
                self.assertEqual((wav.getnchannels(), wav.getnframes()), (1, RATE // 4))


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
        self.assertTrue(inspect(Path("source.py"), bytes([0, 3, 8]), terms))
        self.assertFalse(inspect(Path("source.py"), b"pass", terms))
