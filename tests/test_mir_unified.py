"""Synthetic binary, shuffle and compound phrases. No model weights required."""

import unittest
from importlib.util import find_spec

if not all(find_spec(mod) for mod in ("numpy", "scipy", "soundfile")):
    raise unittest.SkipTest("install audio-core for MIR regression tests")
import numpy as np

from scripts.audio_to_gp8.mir.lattice import choose, emissions, sustained
from scripts.audio_to_gp8.mir.recovery_gate import divisions
from scripts.audio_to_gp8.mir.compound import detect, local_divisions


class SubdivisionTests(unittest.TestCase):
    def test_compound(self):

        for seconds in (0.3, 0.63, 1.0):
            beats = np.arange(33) * seconds
            for d in (3, 4, 6, 8):
                phases = np.arange(32 * d) / d
                _, enabled = detect(beats, phases * seconds, [])
                self.assertEqual(enabled.all(), d in (3, 6))
                choice = local_divisions(phases, enabled, [4] * 32)
                self.assertEqual(set(choice), {d if d in (3, 6) else 4})

    def test_local_and_shuffle(self):

        beats = np.arange(65) * 0.5
        t = np.r_[
            np.arange(24 * 4) / 4,
            24 + np.arange(16 * 3) / 3,
            40 + np.arange(24 * 4) / 4,
        ]
        whole, mask = detect(beats, [], t * 0.5)
        self.assertFalse(whole)
        div = local_divisions(t, mask, [4] * 64)
        self.assertEqual(div[:24] + div[40:], [4] * 48)
        self.assertEqual(div[24:40], [3] * 16)
        self.assertTrue(detect(beats, (np.arange(64) + 2 / 3) * 0.5, [])[0])
        self.assertFalse(detect(beats, [0.17, 0.33, 0.67], [])[1].any())

    def test_rapid_mixed_beat_costs(self):
        phase = np.array([k + j / d for k, d in enumerate([4, 6, 8]) for j in range(d)])
        self.assertEqual(divisions(phase, np.ones(3, bool), 4, False, []), [4, 6, 8])

    def test_gesture(self):
        t = np.linspace(0, 1, 100)
        track = {"pitch": 64 + 2 * np.sin(np.pi * t), "prob": np.full(100, 0.91)}
        self.assertTrue(sustained(track, 0, 100))
        beats = np.arange(33) * 0.5
        rows = [dict(t=k * 0.5, end=k * 0.5 + 0.44, p=64, attack=0.3, bp=0.36) for k in range(32)]
        mask, d, s = choose(
            rows,
            {k: np.tile(v, 32) for k, v in track.items()},
            beats,
            np.arange(0, 33, 4),
            4,
        )
        self.assertFalse(mask.any())
        self.assertEqual(set(d), {4})

    def test_rapid(self):
        beats = np.arange(33) * 0.5
        rows = [
            dict(
                t=k * 0.5 + j / 12,
                end=k * 0.5 + j / 12 + 0.064,
                p=64,
                attack=0.3,
                bp=0.36,
            )
            for k in range(32)
            for j in (0, 2, 3, 5)
        ]
        track = {"pitch": np.full(3200, 64.0), "prob": np.full(3200, 0.95)}
        mask, d, s = choose(rows, track, beats, np.arange(0, 33, 4), 4)
        self.assertTrue(mask.all())
        self.assertEqual(set(d), {6})
        p = np.zeros((6, 49))
        rest = np.ones(6, bool)
        attack, occupied = emissions(
            p,
            rest,
            {"dense": [True] * 6, "anchors": [dict(a=2, b=3, p=64, quality=0.9)]},
            np.zeros(6),
        )
        self.assertEqual(np.where(~rest)[0].tolist(), [2])
        self.assertEqual(p[2].argmax(), 24)
