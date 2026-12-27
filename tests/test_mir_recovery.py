"""Pure synthetic pulse, attribution, notation and integrity checks."""

import unittest
from importlib.util import find_spec

if not all(find_spec(mod) for mod in ("numpy", "scipy", "soundfile")):
    raise unittest.SkipTest("install audio-core for MIR regression tests")
import numpy as np

from scripts.audio_to_gp8.mir.ownership import opening_parts, residual_opening
from scripts.audio_to_gp8.mir.recovery import stationary_clock, subdivision_choice
from scripts.audio_to_gp8.notation import split_segments


class ClockRecovery(unittest.TestCase):
    def test_insertions_and_deletions(self):
        rng = np.random.default_rng(23)
        for beat in (0.32, 0.49, 0.74):
            ticks = 0.17 + np.arange(240) * beat
            mix = np.sort(np.r_[ticks, ticks[90:94] + 0.5 * beat])
            kit = np.delete(ticks, [3, 58, 78, 120])
            d, o, proof = stationary_clock(mix, kit + rng.normal(0, 0.003, len(kit)))
            self.assertAlmostEqual(d, beat, places=4)
            self.assertLess(abs(o - 0.17), 0.004)
            self.assertGreater(proof["kit"]["coverage"], 0.95)

    def test_metrical_octave(self):
        for d in (0.45, 0.63, 0.80):
            t = 0.23 + np.arange(240) * d
            kit = np.sort(np.r_[t, t[::2] + 0.5 * d])
            p, origin, support = stationary_clock(t, kit)
            self.assertAlmostEqual(p, d)
            self.assertAlmostEqual(origin, 0.23)
            self.assertAlmostEqual(support["kit"]["half"], 1 / 3)

    def test_abstain(self):
        x = 0.43 * np.arange(240)
        for y in (x[::2], x[120:], x + 0.13, x[:15], x[::-1], x + np.nan):
            self.assertIsNone(stationary_clock(x, y))
        drift = x + np.linspace(0, 3, len(x)) ** 2
        self.assertIsNone(stationary_clock(drift, drift))

    def test_swing_needs_two_sources_and_both_halves(self):
        for d in (0.45, 0.52, 0.73):
            start = 0.128
            t = start + np.arange(100) * d / 2
            swing = np.sort(np.r_[t, t + d / 3])
            even = np.sort(np.r_[t, t + d / 4])
            full = np.sort(np.r_[swing, t + d / 6])
            self.assertTrue(subdivision_choice(swing, swing + 0.002, start, d)["promote"])
            for a, b in [
                (swing, even),
                (even, swing),
                (full, full),
                (swing[1::4], swing),
                ([], []),
            ]:
                self.assertFalse(subdivision_choice(a, b, start, d)["promote"])

    def test_written_ratio_on_three_cells(self):
        for a in range(3):
            for b in range(a + 1, 7):
                chunks = list(split_segments(a, b, [3, 3], 3))
                self.assertEqual(sum(u[1] - u[0] for u in chunks), b - a)
                for lo, hi, value, ratio in chunks:
                    self.assertAlmostEqual((hi - lo) / 3, value / 4 * (2 / 3 if ratio == 3 else 1))


class Opening(unittest.TestCase):
    def setUp(self):
        self.grid = np.arange(51) / 10
        e = {k: np.zeros((500, 49)) for k in ("ho", "ha", "ma", "otherfund")}
        for k in e:
            e[k][:200, 20] = 0.8
            e[k][100:200, 25] = 0.8
        e.update(rms=np.full(500, 0.0003), hvol=np.full(500, 0.03))
        self.e = e
        self.kit = [dict(a=20)]
        self.bass = [dict(a=23)]
        self.lead = [dict(a=3, b=17, p=[60]), dict(a=25, b=28, p=[68])]

    def test_sustain_and_residual(self):
        lead, keys, info = opening_parts(self.lead, [], [], self.grid, self.e, self.kit, self.bass)
        self.assertEqual(lead, self.lead[1:])
        self.assertEqual([k["p"] for k in keys], [[60], [60, 65]])
        self.assertEqual(keys[0]["b"], keys[1]["a"])
        self.assertEqual(info["removed_leaks"], 1)

    def test_independent_guitar_and_gestures(self):
        for how in (dict(p=[61]), dict(bend=[[0, 0], [100, 50]]), dict(b=21), dict(link="slide")):
            lead = [dict(self.lead[0], **how), self.lead[1]]
            self.assertEqual(
                opening_parts(lead, [], [], self.grid, self.e, self.kit, self.bass),
                (lead, [], None),
            )

    def test_abstention(self):
        for k in ("ho", "ha", "ma", "otherfund", "hvol", "rms"):
            e = dict(self.e)
            e[k] = np.full_like(e[k], 0.05 if k == "rms" else 0.0)
            self.assertFalse(residual_opening(self.grid, e, 20, 23))
        self.assertFalse(residual_opening(self.grid, self.e, 7, 23))
        self.assertIsNone(opening_parts(self.lead, [], [], self.grid, self.e, [], self.bass)[2])
