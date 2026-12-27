"""Local, synthetic guitar-only adapter tests."""

import os
import subprocess
import tempfile
import unittest
import wave
from importlib.util import find_spec
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from scripts.audio_to_gp8 import __main__ as host
from scripts.audio_to_gp8.common import RATE, digest, write_json
from scripts.audio_to_gp8.guitar_plugin import STEMS, separate_guitar


class GuitarPlugin(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.config = self.root / "plugin.json"
        self.pcm = self.root / "input.wav"
        self.wav = self.root / "guitar.wav"
        self.adapter = self.root / "local adapter.py"
        self.asset = self.root / "test.txt"
        self.asset.write_text("test")
        self.adapter.write_text(
            "from pathlib import Path\n"
            "import shutil, sys\n"
            "args = dict(zip(sys.argv[1::2], sys.argv[2::2]))\n"
            "assert Path(args['--asset']).read_text() == 'test'\n"
            "assert args['--device'] == 'cpu'\n"
            "Path('drums.wav').write_bytes(b'ignored')\n"
            "shutil.copyfile(args['--input'], args['--output'])\n"
        )
        self.spec = dict(
            version=1,
            stems=sorted(STEMS),
            entry=dict(path=self.adapter.name, sha256=digest(self.adapter)),
            assets=[dict(path=self.asset.name, sha256=digest(self.asset))],
        )
        write_json(self.config, self.spec)

    def invoke(self, required=False):
        return separate_guitar(self.config, required, self.pcm, self.wav, "cpu")

    def test_host_selects_explicit_over_preferred_and_ignores_preference_for_solo(self):
        args = SimpleNamespace(
            job=self.root,
            core_python=self.root,
            basic_python=self.root,
            device="cpu",
            sandbox=None,
            no_separate=False,
            checkpoints=self.root,
            guitar_plugin=None,
        )
        with (
            patch.object(host, "verify_job"),
            patch("subprocess.run") as run,
            patch.dict(os.environ, {"GP_GUITAR_PLUGIN": str(self.config)}),
        ):
            host.launch(args)
            self.assertEqual(
                run.call_args.args[0][-2:], ["--prefer-guitar-plugin", str(self.config)]
            )
            args.guitar_plugin = self.root / "explicit.json"
            host.launch(args)
            self.assertEqual(
                run.call_args.args[0][-2:], ["--guitar-plugin", str(args.guitar_plugin)]
            )
            args.guitar_plugin = None
            args.no_separate = True
            host.launch(args)
            self.assertNotIn("--prefer-guitar-plugin", run.call_args.args[0])
            self.assertIn("--no-separate", run.call_args.args[0])

    def test_default_and_missing_preferred(self):
        self.assertEqual(
            separate_guitar(None, False, self.pcm, self.wav, "cpu"), {"backend": "htdemucs_6s"}
        )
        for f in (self.asset, self.config):
            f.unlink()
            self.assertEqual(self.invoke()["fallback"], "plugin_unavailable")
            with self.assertRaises(FileNotFoundError):
                self.invoke(True)
        self.assertFalse(self.wav.exists())

    def test_bad_hash_always_fails(self):
        self.asset.write_text("changed")
        for required in (True, False):
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                self.invoke(required)
        self.adapter.unlink()
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            self.invoke()

    def test_incorrect_stems_and_schema(self):
        for invalid in (
            dict(stems=["vocals", "other"]),
            dict(version=2),
            dict(stems=["guitar"] * 6),
            dict(assets=[{"path": "unknown"}]),
        ):
            write_json(self.config, dict(self.spec, **invalid))
            with self.assertRaises(ValueError):
                self.invoke()

    def signal(self):
        with wave.open(str(self.pcm), "wb") as w:
            w.setparams((2, 2, RATE, 0, "NONE", "NONE"))
            w.writeframes(b"\x00\x10\x00\x20\x00\xf0\x00\xe0" * 500)

    @unittest.skipUnless(find_spec("soundfile") and find_spec("numpy"), "audio-core required")
    def test_only_synchronous_guitar_imported(self):
        import numpy as np
        import soundfile as sf

        self.signal()
        drums = self.root / "drums.wav"
        drums.write_bytes(b"independent")
        receipt = self.invoke(True)
        self.assertEqual(receipt["backend"], "external")
        self.assertEqual(digest(self.wav), receipt["guitar_sha256"])
        self.assertEqual(drums.read_bytes(), b"independent")
        np.testing.assert_array_equal(sf.read(self.wav)[0], sf.read(self.pcm)[0])

    @unittest.skipUnless(find_spec("soundfile") and find_spec("numpy"), "audio-core required")
    def test_invalid_audio_and_crash_never_fall_back(self):
        import numpy as np
        import soundfile as sf

        self.signal()
        self.adapter.write_text("import sys,shutil\nshutil.copyfile(sys.argv[-1],sys.argv[4])\n")
        self.spec["entry"]["sha256"] = digest(self.adapter)
        for shape, rate, level in (
            ((1000, 2), RATE, 0),
            ((1000, 2), RATE, float("nan")),
            ((1000, 1), RATE, 1),
            ((900, 2), RATE, 1),
            ((1000, 2), 48000, 1),
        ):
            sf.write(
                self.asset,
                np.full(shape, level, dtype="float32"),
                rate,
                format="WAV",
                subtype="FLOAT",
            )
            self.spec["assets"][0]["sha256"] = digest(self.asset)
            write_json(self.config, self.spec)
            with self.assertRaises(ValueError):
                self.invoke()
        self.adapter.write_text("raise SystemExit(1)")
        self.spec["entry"]["sha256"] = digest(self.adapter)
        write_json(self.config, self.spec)
        with self.assertRaises(subprocess.CalledProcessError):
            self.invoke()
        self.assertFalse(self.wav.exists())
