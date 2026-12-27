"""Short deterministic waveforms only. No recording or codec fixtures."""
import json
import math
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import wave

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import audition_check as aud


class Audition(unittest.TestCase):
    def test_non_stereo_never_reaches_decoder(self):
        for channels in (0, 1, 6):
            with patch.object(aud, "input_channels", return_value=channels), patch.object(
                    aud, "decode_stereo_f32") as decode:
                result = aud.inspect_audition(Path("example.wav"))
                self.assertFalse(result["ok"])
                self.assertEqual(result["input_channels"], channels)
                decode.assert_not_called()

    def test_scaled_and_inverted_duplicates(self):
        samples = [0.25, -0.25, 0.1, 0.0] * 100
        for scale in (1, -1, 0.5):
            other = [scale * x + 0.02 for x in samples]
            with patch.object(aud, "input_channels", return_value=2), patch.object(
                    aud, "decode_stereo_f32", return_value=(samples, other, len(samples))):
                result = aud.inspect_audition(Path("example.wav"))
                self.assertFalse(result["ok"])
                self.assertAlmostEqual(result["correlation"], math.copysign(1, scale))
                self.assertEqual(result["left"]["coverage"], 1.0)

    def test_short_burst_cannot_pass_on_whole_file_rms(self):
        a = [0.1, -0.1] * 151
        b = [0.1, 0.1, -0.1, -0.1] * 2 + [0.0] * 294
        with patch.object(aud, "input_channels", return_value=2), patch.object(
                aud, "decode_stereo_f32", return_value=(a, b, len(a))):
            res = aud.inspect_audition(Path("example.wav"), sample_rate=100)
            self.assertFalse(res["ok"])
            self.assertGreater(res["right"]["rms_dbfs"], -55)
            self.assertAlmostEqual(res["right"]["coverage"], 10/302)
            self.assertTrue(aud.inspect_audition(Path("example.wav"), sample_rate=100, min_coverage=0.03)["ok"])

    @unittest.skipUnless(shutil.which("ffprobe") and shutil.which("ffmpeg"), "FFmpeg tools required")
    def test_real_wave_streams_and_cli_exit(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "input.wav"
            for channels, frequency, ok in ((1, 440, False), (2, 440, False), (2, 660, True)):
                with wave.open(str(path), "wb") as w:
                    w.setparams((channels, 2, 8000, 0, "NONE", ""))
                    w.writeframes(b"".join(struct.pack("<h", int(9000 * math.sin(2*math.pi*i*f/8000)))
                                           for i in range(1600) for f in (440, frequency)[:channels]))
                proc = subprocess.run([sys.executable, aud.__file__, "--json", str(path)],
                                      capture_output=True, check=False)
                result = json.loads(proc.stdout)
                self.assertEqual(proc.returncode, int(not ok))
                self.assertEqual(result["input_channels"], channels)
                self.assertEqual(result["ok"], ok)
