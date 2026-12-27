"""Opt-in end-to-end inference on a generated rhythmic signal with local models."""

import os
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts.audio_to_gp8.common import RATE, digest, read_json
from scripts.audio_to_gp8.worker import compile_job


def signal(path):
    import numpy as np
    import soundfile as sf

    rng = np.random.default_rng(8)
    audio = np.zeros((RATE * 24, 2))
    t = np.arange(RATE // 4) / RATE
    for j in range(96):
        n = [52, 55, 57, 59, 62, 60, 57, 55][j % 8] + (j // 16 % 2) * 5
        phi = 2 * np.pi * t * 440 * 2 ** ((n - 69) / 12)
        melody = sum(np.sin(phi * m) / m for m in range(1, 7)) * np.exp(-5 * t) * 0.14
        drum = 0.09 * rng.normal(size=len(t)) * np.exp(-70 * t)
        bass = 0
        if j % 2 == 0:
            bass = (
                0.15 * np.sin(2 * np.pi * [65.4, 87.3, 98, 73.4][j // 8 % 4] * t) * np.exp(-4 * t)
            )
            if j % 4 == 0:
                drum += (
                    0.42 * np.sin(2 * np.pi * (58 * t - 1.1 * np.exp(-45 * t))) * np.exp(-16 * t)
                )
            else:
                drum += 0.17 * rng.normal(size=len(t)) * np.exp(-19 * t)
        audio[j * RATE // 4 : (j + 1) * RATE // 4] = np.stack(
            [melody * 1.4 + bass + drum, melody * 0.65 + bass + drum], axis=1
        )
    sf.write(path, audio, RATE, subtype="PCM_16")


@unittest.skipUnless(os.environ.get("GP_CRAFT_TEST_CHECKPOINTS"), "opt in with local audio models")
class RealModels(unittest.TestCase):
    def test_recording_to_validated_draft(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            job = root / "job"
            source = root / "recording.wav"
            signal(source)
            args = [
                sys.executable,
                "-B",
                "-m",
                "scripts.audio_to_gp8",
                "run",
                str(source),
                str(job),
                "--core-python",
                os.environ.get("GP_CRAFT_TEST_CORE", sys.executable),
                "--basic-python",
                os.environ["GP_CRAFT_TEST_BASIC"],
                "--checkpoints",
                os.environ["GP_CRAFT_TEST_CHECKPOINTS"],
                "--device",
                os.environ.get("GP_CRAFT_TEST_DEVICE", "auto"),
            ]
            if os.environ.get("GP_CRAFT_TEST_SANDBOX"):
                args.extend(["--sandbox", os.environ["GP_CRAFT_TEST_SANDBOX"]])
            env = dict(os.environ)
            env.pop("GP_GUITAR_PLUGIN", None)
            subprocess.run(args, check=True, cwd=Path(__file__).resolve().parent.parent, env=env)
            out = job / "out"
            result = read_json(out / "pipeline_manifest.json")
            self.assertEqual(result["models"]["guitar"]["backend"], "htdemucs_6s")
            self.assertIn("subdivision", result["analysis"]["adaptation"])
            validation = result["validation"]
            self.assertEqual(validation["structure"]["status"], "PASS")
            self.assertEqual(validation["alphaTab"]["bars"], 12)
            self.assertGreaterEqual(len(result["tracks"]), 2)
            self.assertTrue(validation["audition"]["ok"])
            self.assertEqual(validation["readback"]["same_string_collisions"], 0)
            self.assertTrue(read_json(out / "uncertain_regions.json")["regions"])
            self.assertEqual(read_json(out / "timeline.json")["frames"], RATE * 24)
            events = read_json(out / "guitar_events.json")["events"]
            self.assertTrue(events)
            for e in events:
                self.assertTrue(1 <= e["string"] <= 6 and 0 <= e["fret"] <= 24)
                self.assertLess(e["onset_sec"], e["offset_sec"])
            # Recompile the very same detections without invoking either model backend.
            (out / "draft.gp").rename(out / "first.gp")
            compile_job(job)
            self.assertEqual(result["sha256"], digest(out / "first.gp"))
            self.assertEqual(result["sha256"], digest(out / "draft.gp"))
