"""Synthetic clocks, articulation, short-note, separation and leakage tests."""

import unittest
from importlib.util import find_spec

if not all(find_spec(mod) for mod in ("numpy", "scipy", "soundfile")):
    raise unittest.SkipTest("install audio-core for MIR regression tests")
import numpy as np

from scripts.audio_to_gp8.mir.adaptive import (
    contour,
    half_change,
    minimum_seconds,
    release_cell,
    revise,
)
from scripts.audio_to_gp8.mir.rhythm import local_bars
from scripts.audio_to_gp8.mir.separation import (
    bilateral,
    doubled,
    keyboard_mask,
    regroup,
)


def clock(counts, periods, start=0.5):
    offsets = np.r_[0, np.cumsum(counts)]
    times = start + np.r_[0, np.cumsum(np.repeat(periods, counts))]
    return times, times[offsets]


class Clock(unittest.TestCase):
    def test_mixed(self):
        x, d = clock([3, 3, 4, 4, 5, 5], [0.5] * 6, 1)
        p, edges, meters, pickup = local_bars(x, x + 0.006, d, d + 0.006, 0, d[-1] + 0.1)
        self.assertEqual(meters, ["3/4", "3/4", "3/4", "4/4", "4/4", "5/4", "5/4"])
        self.assertEqual(pickup, 2)
        np.testing.assert_allclose(np.diff(edges), np.diff(p) * 0.5)

    def test_jump(self):
        x, d = clock([4] * 6, [0.5] * 3 + [0.32] * 3)
        p, edges, meters, q = local_bars(x, x, d, d, 0.5, d[-1] + 0.001)
        np.testing.assert_allclose(np.diff(edges) / np.diff(p), [0.5] * 3 + [0.32] * 3)
        self.assertFalse(q)

    def test_stationary_and_drops(self):
        x, d = clock([4] * 6, [0.5] * 6)
        self.assertIsNone(local_bars(x, x, d, d, 0.5, 14))
        self.assertIsNone(local_bars(x, np.delete(x, 8), d, d, 0.5, 14))
        self.assertIsNone(local_bars(x, x, d, np.delete(d, 3), 0.5, 14))

    def test_missing_beat(self):
        x, d = clock([4] * 6, [0.5] * 3 + [0.32] * 3)
        p, edges, meters, q = local_bars(x, np.delete(x, 5), d, np.delete(d, 2), 0.5, d[-1] + 0.001)
        np.testing.assert_allclose(edges, d)
        self.assertEqual(meters, ["4/4"] * 6)

    def test_invalid(self):
        x, d = clock([4] * 6, [0.5] * 6)
        x[1] = np.nan
        with self.assertRaises(ValueError):
            local_bars(x, x, d, d, 0, 14)

    def test_single_fill(self):
        x, d = clock([4, 4, 3, 4, 4], [0.5] * 5)
        self.assertIsNone(local_bars(x, x, d, d, 0.5, 11))


def evidence():
    f = np.repeat([60.0, 64.0, 64.0, 64.0], 6)
    e = dict(f0=f, cre=f, conf=np.ones(24), att=np.zeros(24), rms=np.ones(24))
    for k in ("gs", "ga", "go"):
        e[k] = np.zeros((24, 49))
    for k in ("gs", "ga"):
        e[k][np.arange(24), f.astype(int) - 40] = 0.8
    e["att"][6] = 0.7
    e["go"][6, 24] = 0.8
    return e


class Expression(unittest.TestCase):
    def test_fast(self):
        self.assertLess(minimum_seconds(0.48, 6), minimum_seconds(0.48, 3))
        self.assertGreaterEqual(minimum_seconds(0.21, 12), 0.035)
        e = evidence()
        self.assertEqual(half_change(e, 0, 12, 0.04), [60, 64])
        self.assertIsNone(half_change(e, 0, 12, 0.08))
        e["go"][:] = 0
        self.assertIsNone(half_change(e, 0, 12, 0.04))

    def test_decay(self):
        e = evidence()
        e["rms"][12:] = 0.05
        n = dict(a=0, b=2, p=[64])
        g = np.arange(5) * 0.06
        n["b"] = 4
        self.assertEqual(release_cell(n, g, e), 4)
        e["conf"][12:] = 0
        e["ga"][12:] = 0
        self.assertEqual(release_cell(n, g, e), 2)
        self.assertEqual(release_cell(dict(n, link="hopo"), g, e), 4)

    def test_stable(self):
        e = evidence()
        g = np.arange(3) * 0.12
        seq = [dict(a=0, b=1, p=[60], link="hopo"), dict(a=1, b=2, p=[64])]
        self.assertEqual(revise(seq, g, 4, e)[:2], (seq, 1))

    def test_multiple_turns(self):
        x = np.interp(
            np.arange(120),
            [0, 8, 20, 35, 48, 60, 72, 90, 106, 119],
            [0, 0, 2, 2, 0, 0, 2, 2, 0, 0],
        )
        b = contour(x + 60, np.ones(120), 60)
        self.assertEqual([b[0], b[-1]], [[0, 0], [100, 0]])
        self.assertEqual(sum(v == 100 and b[i - 1][1] == 0 for i, (k, v) in enumerate(b)), 2)
        self.assertTrue(np.all(np.diff([k for k, v in b]) > 0))
        self.assertIsNone(contour(x + 60, np.zeros(120), 60))

    def test_prebend(self):
        x = np.interp(np.arange(60), [0, 12, 35, 59], [62, 62, 60, 60])
        b = contour(x, np.ones(len(x)), 60)
        self.assertEqual((b[0][1], b[-1][1]), (100, 0))

    def test_joined_release(self):
        from scripts.audio_to_gp8.mir.expression_rules import resolve_releases

        seq = [dict(a=0, b=1, p=[62], vel=75), dict(a=1, b=4, p=[60], vel=70)]
        g = np.arange(5) * 0.12
        x = np.interp(np.arange(48), [0, 8, 16, 47], [62, 62, 60, 60])
        e = dict(cre=x, conf=np.ones(48), att=np.zeros(48), go=np.zeros((48, 49)))
        out, log = resolve_releases(seq, g, e)
        self.assertEqual(len(out), 1)
        self.assertEqual((out[0]["bend"][0][1], out[0]["bend"][-1][1]), (100, 0))
        e["att"][12] = 0.65
        self.assertEqual(resolve_releases(seq, g, e)[0], seq)

    def test_vibrato(self):
        x = np.sin(np.arange(86) * 0.35) * 0.21
        self.assertIsNone(contour(x + 60, np.ones(len(x)), 60))


class Separation(unittest.TestCase):
    def test_leakage(self):
        m = np.zeros((1, 49), bool)
        m[0, 8] = True
        a = np.ones_like(m, float)
        block = keyboard_mask(np.array([60]), m, a, 0.2 * a, 0.2 * a)
        self.assertTrue(block[0, [8, 20, 32, 39]].all())
        self.assertFalse(block[0, 29])
        self.assertFalse(keyboard_mask(np.array([60]), m, a, 0.9 * a, 0.9 * a)[0, 32])

    def test_delay(self):
        t = np.arange(4000) / 11025
        x = np.sin(220 * 2 * np.pi * t)
        for y in (x, -x, np.roll(x, 34), x * 0):
            self.assertIsNone(bilateral(np.column_stack([x, y]), 11025, 57))

    def test_bilateral(self):
        rng = np.random.default_rng(1)
        sr = 22050
        t = np.arange(round(sr * 0.25)) / sr
        x = np.cos(2 * np.pi * 220 * t) + 0.76 * np.cos(2 * np.pi * 440 * t)
        y = np.sin(2 * np.pi * 221 * t) + 0.82 * np.cos(2 * np.pi * 663 * t)
        frame = np.column_stack((x, y)) + 0.01 * rng.normal(size=(len(x), 2))
        audio = np.tile(frame, (12, 1))
        grid = np.arange(13) * len(x) / sr
        seq = [dict(a=i, b=i + 1, p=[57], vel=75) for i in range(12)]
        self.assertTrue(bilateral(frame, sr, 57))
        self.assertEqual(doubled(seq, grid, np.column_stack([audio[:, 0], audio[:, 0]]), sr), [])

    def test_group(self):
        a = np.zeros((16, 49))
        g = np.arange(17) * 0.1
        events = [dict(a=i, b=i + 1, p=[60]) for i in [0, 3, 4]]
        result = regroup(events, g, 8, [dict(a=i) for i in range(0, 16, 2)], a)
        self.assertEqual([(n["a"], n["b"]) for n in result], [(0, 2), (4, 6)])


if __name__ == "__main__":
    unittest.main()
