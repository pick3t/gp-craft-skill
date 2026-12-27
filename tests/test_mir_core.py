"""Synthetic regression suite. No song input required."""

import unittest
from importlib.util import find_spec

if not all(find_spec(mod) for mod in ("numpy", "scipy", "soundfile")):
    raise unittest.SkipTest("install audio-core for MIR regression tests")
import numpy as np

from scripts.audio_to_gp8.mir.expression_rules import bend_arc, ornaments, refine
from scripts.audio_to_gp8.mir.harmony_rules import quality
from scripts.audio_to_gp8.mir.rhythm import boundaries, fit, trim_tail


class Regression(unittest.TestCase):
    def test_phase(self):
        for beat in (0.33, 0.5, 0.87):
            x = 0.15 + beat * np.arange(60)
            np.testing.assert_allclose(fit(x, np.delete(x[2:], 10)), [beat, 0.15], atol=1.0e-7)

    def test_full_rest_start(self):
        starts, q = boundaries(0.55, 0.30, 0.5, 0, 3, 8)
        self.assertEqual(q, 0)
        self.assertEqual(starts[0], 0)

    def test_terminal_clock_jitter(self):
        bars, _ = boundaries(0, 0, 0.50004, 0, 4, 24)
        self.assertEqual(bars[-1], 48)
        bars, _ = boundaries(0, 0, 0.5, 0, 4, 23.90)
        self.assertEqual(bars[-1], 44)

    def test_real_pickup(self):
        starts, q = boundaries(0.25, 1.25, 0.5, 0, 5, 8)
        self.assertEqual(q, 2)
        self.assertEqual(starts.tolist(), [-2, 0, 5, 10])

    def test_tail(self):
        self.assertEqual(
            trim_tail([0, 1, 2, 3, 4], np.r_[np.tile([1.0, -1.0], 100), np.zeros(200)], 100)[0],
            3,
        )

    def test_voicing(self):
        def symbol(notes, b):
            z = np.zeros(12)
            z[notes] = 1
            return quality(z, b)

        self.assertEqual(symbol([0, 4, 7], 2), "C/D")
        self.assertEqual(symbol([0, 2, 7, 9], 2), "D7sus4")
        self.assertIsNone(symbol([0], 0))

    def test_arcs(self):
        for depth in [1, 1.5, 2, 3]:
            x = np.interp(np.arange(50), [0, 5, 18, 31, 43, 49], [0, 0, depth, depth, 0, 0])
            result = bend_arc(x + 62, np.ones(50), 62)
            self.assertEqual(result[1][1], depth * 50)
            self.assertIsNone(bend_arc(x + 62, np.zeros(50), 62))
        self.assertIsNone(bend_arc(np.repeat([62, 65, 62], 15), np.ones(45), 62))

    def test_release(self):
        grid = np.arange(6) * 0.1
        ev = {
            "rms": np.r_[np.ones(30), np.zeros(20)],
            "ga": np.zeros((50, 49)),
            "cre": np.zeros(50),
            "conf": np.ones(50),
        }
        seq = [dict(a=0, b=5, p=[60])]
        self.assertEqual(refine(seq, grid, ev)[0][0]["b"], 3)
        ev["cre"][:] = 60
        self.assertEqual(refine(seq, grid, ev)[0][0]["b"], 5)

    def test_grace(self):
        raw = [dict(onset_sec=0.15, offset_sec=0.20, sounding_pitch=62, confidence=0.8)]
        ev = {"cre": np.full(30, 62), "conf": np.ones(30)}
        seq = [dict(a=2, p=[64])]
        self.assertEqual(len(list(ornaments(raw, seq, np.arange(4) * 0.10, ev))), 1)
        self.assertEqual(len(seq), 1)

    def test_reattack(self):
        grid = np.arange(6) * 0.1
        x = np.interp(np.arange(50), [0, 5, 18, 31, 43, 49], [0, 0, 2, 2, 0, 0])
        ev = {
            "rms": np.ones(50),
            "ga": np.zeros((50, 49)),
            "cre": x + 62,
            "f0": x + 62,
            "conf": np.ones(50),
            "att": np.zeros(50),
        }
        seq = [dict(a=0, b=2, p=[62]), dict(a=2, b=4, p=[64]), dict(a=4, b=5, p=[62])]
        self.assertEqual(len(refine(seq, grid, ev)[0]), 1)
        ev["att"][20] = 1
        self.assertEqual(len(refine(seq, grid, ev)[0]), 3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
