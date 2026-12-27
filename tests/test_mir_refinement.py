"""Pure synthetic tests for source ownership, fades, swing and key articulation."""

import unittest
from importlib.util import find_spec

if not all(find_spec(mod) for mod in ("numpy", "scipy", "soundfile")):
    raise unittest.SkipTest("install audio-core for MIR regression tests")
import numpy as np

from scripts.audio_to_gp8.mir.refine import (
    harmonic_shadow,
    held_strings,
    keys,
    low_ownership,
    octave_review,
    separate,
    shared_low,
    stable_symbols,
)
from scripts.audio_to_gp8.mir.rhythm import fade_extension, trim_tail
from scripts.audio_to_gp8.mir.swing import align, swing_beats
from scripts.audio_to_gp8.notation import split_segments


def track(pitch, prob=0.8, samples=2400):
    return dict(pitch=np.full(samples, pitch, dtype=float), prob=np.full(samples, prob))


class Ownership(unittest.TestCase):
    def test_sparse_unison(self):
        for b in (track(47, 0.1), track(59), track(47, samples=300)):
            self.assertFalse(shared_low(track(47), b)[1]["enabled"])
        self.assertFalse(shared_low(track(66), track(66))[1]["enabled"])
        self.assertTrue(shared_low(track(43), track(43.3))[1]["enabled"])

    def test_bass_needs_three_sources_and_an_existing_part(self):
        grid = np.arange(17) * 0.125
        g = track(47)
        mask, _ = shared_low(g, track(47))
        n = dict(p=[47], a=3, b=5)
        bp = np.zeros((200, 88))
        t = np.arange(200) * 0.01

        def check(row, bass):
            return low_ownership(row, grid, mask, g, bass, bp, t)

        self.assertFalse(check(n, [n]))
        bp[:, 26] = 0.8
        self.assertTrue(check(n, [n]))
        self.assertFalse(check(n, []))
        self.assertFalse(check(n, [dict(n, b=3, a=1)]))
        for k in ("bend", "vib", "link", "bilateral"):
            self.assertFalse(check(dict(n, **{k: True}), [n]))
        self.assertFalse(check(dict(n, p=[47, 54]), [n]))

    def test_harmonic_competition(self):
        self.assertTrue(harmonic_shadow([0.82, 0.2], 0.02, 0.3, 0.1, 0.03))
        for args in (
            (0.2, 0.3, 0.1, 0.03),
            (0.02, 0.6, 0.1, 0.02),
            (0.01, 0.3, 0.5, 0.03),
            (0.02, 0.3, 0.1, 0.4),
        ):
            self.assertFalse(harmonic_shadow([0.82, 0.2], *args))

    def test_retains_independent_note_in_stack(self):
        lead = [dict(a=0, b=4, p=[52])]
        rhythm = [dict(a=0, b=4, p=[60, 64])]
        E = dict(ga=np.zeros((51, 49)), go=np.zeros((51, 49)))
        peaks = np.zeros((4, 49, 4))
        peaks[:, 12, 0] = 0.85
        peaks[:, 24, 0] = 0.2

        def result():
            return separate(
                lead,
                rhythm,
                [],
                np.arange(5) * 0.125,
                track(42),
                np.zeros(100, bool),
                np.zeros((50, 88)),
                np.arange(50) * 0.01,
                E,
                peaks,
            )

        self.assertEqual(result()[1][0]["p"], [60])
        peaks[:, 24, 3] = 0.33
        self.assertEqual(result()[1][0]["p"], [60, 64])

    def test_octaves_are_review_only(self):
        n = dict(a=0, b=2, p=[55])
        e = dict(fund=np.zeros((50, 49)), ga=np.zeros((50, 49)))
        e["fund"][:, [15, 27]] = [0.5, 0.92]
        e["ga"][:, [15, 27]] = [0.45, 0.5]
        self.assertEqual(octave_review([n], np.array([0, 0.1, 0.2]), e)[0]["alternative"], 67)
        self.assertEqual(n["p"], [55])
        self.assertFalse(octave_review([dict(n, bend=[])], np.array([0, 0.1, 0.2]), e))

    def test_same_pitch_different_string_or_attack(self):
        rows = [
            dict(a=0, b=2, p=[60, 67], strings=[2, 4]),
            dict(a=2, b=4, p=[60, 67], strings=[2, 5]),
        ]
        e = dict(ga=np.ones((60, 49)), go=np.zeros((60, 49)), fund=np.ones((60, 49)))
        held_strings(rows, np.arange(5) * 0.125, e)
        self.assertEqual(rows[-1].pop("hold"), [60])
        e["go"][25, 20] = 0.7
        held_strings(rows, np.arange(5) * 0.125, e)
        self.assertNotIn("hold", rows[-1])
        e["go"][:] = 0
        rows[0]["b"] = 1
        held_strings(rows, np.arange(5) * 0.125, e)
        self.assertNotIn("hold", rows[-1])

    def test_passing_labels_and_downbeats(self):
        self.assertEqual(
            stable_symbols({0: "Am", 2: "C", 4: "G", 6: "Em", 8: "Dm"}, [0, 8, 16], 4),
            {0: "Am", 8: "Dm"},
        )
        self.assertEqual(stable_symbols({2: "G", 4: "C"}, [0, 8, 16], 4), {2: "G", 4: "C"})


class Keyboard(unittest.TestCase):
    def setUp(self):
        self.grid = np.arange(9) * 0.125
        self.e = {k: np.zeros((120, 49)) for k in ("ga", "ha", "ho", "otherfund")}
        self.e["hvol"] = np.r_[np.full(50, 0.01), np.full(70, 0.04)]
        for name in ("ha", "otherfund", "ho"):
            self.e[name][50:56, 20] = 0.9

    def test_pedal_and_fresh_attack(self):
        result = keys([dict(a=0, b=8, p=[60, 64])], self.grid, self.e)
        self.assertEqual(
            [(x["a"], x["b"], x["restrike"]) for x in result], [(0, 4, []), (4, 8, [60])]
        )

    def test_bleed_and_legato(self):
        rows = [dict(a=0, b=4, p=[60, 64]), dict(a=4, b=8, p=[60, 65])]
        self.assertEqual(keys(rows, self.grid, self.e)[1]["restrike"], [60])
        self.e["ga"][:, 20] = 0.65
        self.assertFalse(keys(rows, self.grid, self.e)[1]["restrike"])
        self.e["ga"][:] = 0
        self.e["hvol"][:] = 0.02
        self.assertFalse(keys(rows, self.grid, self.e)[1]["restrike"])


class Fades(unittest.TestCase):
    def run_tail(self, last):
        r = 8000
        t = np.arange(r) / r
        note = np.sin(2 * np.pi * 230 * t)
        wave = (
            np.concatenate(
                [level * note for level in [0.15] * 8 + [0.1, 0.05, 0.02, 0.006]]
                + [0.0006 * last(t), np.zeros(r)]
            )
            + 0.001
        )
        edges = np.arange(15)
        end, floor = trim_tail(edges, wave, r)
        self.assertEqual(end, 13)
        return fade_extension(edges, wave, r, end, floor)

    def test_musical_fade_then_silence(self):
        end, log = self.run_tail(lambda t: np.sin(2 * np.pi * t * np.where(t < 0.5, 220, 440)))
        self.assertEqual(end, 14)
        self.assertTrue(log[0]["accepted"])
        self.assertFalse(log[1]["accepted"])

    def test_noise_and_hum(self):
        for last in (
            lambda t: np.sin(2 * np.pi * t * 100),
            lambda t: np.random.default_rng(7).normal(size=len(t)),
            lambda t: t * 0,
        ):
            self.assertEqual(self.run_tail(last)[0], 13)

    def test_no_extrapolation(self):
        self.assertEqual(fade_extension([0, 1], np.ones(1000), 1000, 2, 0.1), (2, []))


class Swing(unittest.TestCase):
    def test_two_sources_local_time(self):
        for beat in [0.27, 0.45, 0.81]:
            q = beat * np.arange(17)
            x = q[:-1] + 0.66 * beat
            self.assertEqual(len(swing_beats(q, x, x - 0.012 * beat)), 16)
            self.assertFalse(swing_beats(q, x, []))
            self.assertFalse(swing_beats(q, np.r_[x, x - beat / 3], x))
            self.assertFalse(swing_beats(q, q[:-1] + beat / 2, x))
            self.assertFalse(swing_beats(q, x[:5], x))

    def test_lattice_timing_and_rests(self):
        for q in (4, 8):
            meta = dict(
                bar=[0, 4 * q, 8 * q],
                cells_per_quarter=q,
                grid=(np.arange(8 * q + 1) * 0.5 / q).tolist(),
            )
            rows = [dict(a=a, b=a + q // 2, p=[42]) for a in range(0, 8 * q, q // 2)]
            parts = {"drums": rows, "lead": [dict(a=1, b=7, p=[55])]}
            v = {i: 0.65 for i in range(8)}
            out, notes, labels, n = align(meta, parts, {2: "Dm"}, v)
            self.assertEqual(n, 8)
            self.assertEqual(labels, {2 * 24 // q: "Dm"})
            self.assertEqual(notes["drums"][1]["a"], 16)
            self.assertEqual(notes["lead"][0]["a"], 24 // q)
            for part, events in notes.items():
                for e in events:
                    self.assertTrue(list(split_segments(e["a"], e["b"], out["divisions"][part])))
            self.assertIsNone(align(dict(meta, bar=[0, 1, 8 * q]), parts, {}, v))
            self.assertIsNone(align(meta, parts, {}, dict(list(v.items())[:2])))


if __name__ == "__main__":
    unittest.main()
