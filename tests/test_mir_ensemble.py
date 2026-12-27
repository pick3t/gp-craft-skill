"""Synthetic metrical ambiguity, separation, and expression regression suite."""

import unittest
from importlib.util import find_spec

if not all(find_spec(mod) for mod in ("numpy", "scipy", "soundfile")):
    raise unittest.SkipTest("install audio-core for MIR regression tests")
import numpy as np

from scripts.audio_to_gp8.frets import TUNING, fret, positions
from scripts.audio_to_gp8.mir.expression_rules import refine, revise_attacks
from scripts.audio_to_gp8.mir.polyphony import decode, residual, stereo_peaks
from scripts.audio_to_gp8.mir.pulse import compare, infer
from scripts.audio_to_gp8.mir.rhythm import boundaries, trim_tail


def kit(step, offset=0):
    phase = (np.arange(256) - offset) % (4 * step)
    return [
        (phase == 0) * 1.0 + (phase == step * 2) * 0.45,
        ((phase == step) | (phase == 3 * step)).astype(float),
        (phase == 0).astype(float),
    ]


class Pulse(unittest.TestCase):
    def test_octaves(self):
        for step in (1, 2, 4):
            v = compare(*kit(step))
            self.assertEqual(v["factor"], 2 / step)

    def test_alternate_phase(self):
        d = compare(*kit(4, 8))
        self.assertEqual((d["factor"], d["offset"]), (0.5, 8))

    def test_abstain(self):
        k, s, h = kit(4)
        self.assertEqual(compare(k, s * 0, h)["decision"], "insufficient")
        self.assertEqual(compare(k, s, h, 3)["factor"], 1)
        self.assertEqual(compare((k > 0).astype(float), s, h * 0)["decision"], "ambiguous")
        self.assertEqual(compare((k > 0).astype(float), s, h)["factor"], 0.5)

    def test_bad_evidence(self):
        k, s, h = kit(4)
        with self.assertRaises(ValueError):
            compare(k, s[:-1], h)
        s[10] = np.nan
        with self.assertRaises(ValueError):
            compare(k, s, h)

    def test_anacrusis(self):
        b, q = boundaries(0.375, 1.0, 1.0, 0, 4, 11, 8)
        self.assertEqual(q, 0.625)
        self.assertEqual(b[0], -0.625)

    def test_dc(self):
        x = np.r_[np.tile([0.1, -0.1], 200), np.zeros(200)] + 0.01
        self.assertEqual(trim_tail([0, 1, 2, 3], x, 200)[0], 3)

    def test_audio(self):
        sr = 22050
        rng = np.random.default_rng(512)
        for step in (1, 2, 4):
            k, s, h = kit(step)
            samples = round(sr * 0.19)
            drum = np.zeros(128 * samples)
            tone = drum.copy()
            t = np.arange(samples) / sr
            for j in range(128):
                onset = t < 0.12
                drum[j * samples : (j + 1) * samples] = (
                    (
                        0.9 * k[j] * np.sin(2 * np.pi * 61 * t)
                        + s[j]
                        * (
                            np.sin(2 * np.pi * 245 * t)
                            + np.sin(2 * np.pi * 540 * t)
                            + rng.normal(0, 0.7, len(t))
                        )
                    )
                    * np.exp(-t * 15)
                    * onset
                )
                tone[j * samples : (j + 1) * samples] = np.sin(
                    2 * np.pi * (175 if (j // (step * 4)) % 2 else 249) * t
                )
            a = infer(drum, tone, sr, 0, 2 * samples / sr, 4)
            self.assertEqual(a["factor"], 2 / step, a)


class Guitars(unittest.TestCase):
    def test_fretting(self):
        chords = [[40, 47, 52], [45, 52, 57, 61], [52, 56, 59, 64], [69, 73, 76]]
        result = fret([dict(a=i, b=i + 1, p=c) for i, c in enumerate(chords)])
        for n in result:
            self.assertEqual(len(set(n["strings"])), len(n["p"]))
            self.assertEqual([TUNING[s] + f for s, f in zip(n["strings"], n["frets"])], n["p"])
        self.assertFalse(positions((40, 41)))
        self.assertEqual(fret([]), [])

    def test_octave(self):
        p = np.arange(40, 89)
        lead = np.array([64, 64])
        z = np.ones((2, len(p)))
        peaks = np.ones((2, len(p), 4))
        peaks[:, :, 3] = 0
        peaks[1, 76 - 40, 3] = 0.65
        score = residual(lead, z, z, z, peaks, p)
        self.assertFalse(score[:, 64 - 40].any())
        self.assertEqual(score[0, 76 - 40], 0)
        self.assertGreater(score[1, 76 - 40], 0.4)
        self.assertGreater(score[0, 55 - 40], 0.4)

    def test_solo(self):
        p = np.arange(40, 89)
        lead = np.full(18, 64)
        a = np.zeros((18, len(p)))
        a[:, 24] = 0.9
        q = residual(lead, a, a, a, np.ones((18, len(p), 4)), p)
        self.assertFalse(decode(q, a, p, lead, np.arange(19))[1]["enabled"])

    def test_panned_sources(self):
        sr = 44100
        t = np.arange(sr * 2) / sr
        x = np.stack(
            [np.sin(2 * np.pi * f * t) + 0.3 * np.sin(6 * np.pi * f * t) for f in (220, 440)],
            axis=1,
        )
        a = stereo_peaks(x, sr, np.arange(0, 2, 0.1), np.arange(40, 89))
        self.assertGreater(a[:, 17, 0].mean(), 0.9)
        self.assertLess(a[:, 17, 3].mean(), -0.9)
        self.assertGreater(a[:, 29, 3].mean(), 0.9)

    def test_dropout(self):
        q = np.zeros((24, 49))
        q[3, 1] = 1
        self.assertFalse(decode(q, q, np.arange(40, 89), np.full(24, 66), np.arange(25))[0])


class Gestures(unittest.TestCase):
    def test_new_attack(self):
        g = np.arange(7) * 0.1
        e = dict(
            att=np.zeros(60),
            ga=np.ones((60, 49)),
            go=np.zeros((60, 49)),
            rms=np.ones(60),
            cre=np.full(60, 62),
            conf=np.ones(60),
        )
        e["att"][30] = 0.9
        e["rms"][27:30] = 0.2
        n = [dict(a=0, b=6, p=[62])]
        self.assertEqual(len(revise_attacks(n, g, e)[0]), 1)
        e["go"][30, 22] = 0.8
        self.assertEqual([(x["a"], x["b"]) for x in revise_attacks(n, g, e)[0]], [(0, 3), (3, 6)])
        n[0]["link"] = "hopo"
        self.assertEqual(len(revise_attacks(n, g, e)[0]), 1)

    def test_long_return(self):
        g = np.arange(19) * 0.1
        y = np.interp(np.arange(180), [0, 12, 38, 120, 160, 179], [62, 62, 64, 64, 62, 62])
        e = dict(
            att=np.zeros(180),
            ga=np.ones((180, 49)),
            rms=np.ones(180),
            cre=y,
            conf=np.ones(180),
            f0=y,
        )
        n = [dict(a=0, b=4, p=[62]), dict(a=4, b=12, p=[64]), dict(a=12, b=18, p=[62])]
        out = refine(n, g, e)[0]
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["bend"][-1], [100, 0])
        self.assertEqual(
            revise_attacks([dict(a=0, b=18, p=[62])], g, e)[1][0]["action"],
            "measured_return",
        )
        e["att"][40] = 0.85
        self.assertGreater(len(refine(n, g, e)[0]), 1)


class Occupancy(unittest.TestCase):
    def test_small_fragments_do_not_force_staff(self):
        pitch = np.arange(40, 89)
        grid = np.arange(101) * 0.125
        lead = np.full(100, 65)
        for n in [10, 80]:
            scores = np.zeros((100, 49))
            scores[:n, 5] = 0.78
            seq, stats = decode(scores, scores, pitch, lead, grid)
            self.assertEqual(stats["enabled"], n == 80)
            self.assertEqual(len(seq), n if n == 80 else 0)
            self.assertEqual(len(stats["review"]), 0 if n == 80 else n)


if __name__ == "__main__":
    unittest.main()
