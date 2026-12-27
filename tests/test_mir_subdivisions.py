"""Synthetic cases only. No recordings, input directory, or model required."""

import unittest
from importlib.util import find_spec

if not all(find_spec(mod) for mod in ("numpy", "scipy", "soundfile")):
    raise unittest.SkipTest("install audio-core for MIR regression tests")
import numpy as np

from scripts.audio_to_gp8.mir.rapid import (
    descent,
    glides,
    onset_times,
    ornaments,
    ridge,
    segments,
)
from scripts.audio_to_gp8.mir.rhythm import supported_clock
from scripts.audio_to_gp8.mir.subdivisions import (
    fit_attacks,
    islands,
    lock,
    pulses,
    ternary,
)
from scripts.audio_to_gp8.notation import split_segments


class Density(unittest.TestCase):
    def test_multiple_rates(self):
        for hop in (2.5, 5, 10):
            p = np.repeat(np.tile([58, 61, 63], 16), round(60 / hop))
            d = islands(p, np.ones(len(p)), hop)
            self.assertTrue(d["rapid"])
            self.assertEqual(d["minimum_ms"], 60 - hop if hop != 2.5 else 57)
            self.assertFalse(islands(p, np.zeros(len(p)), hop)["rapid"])

    def test_sparse_vibrato_and_empty(self):
        for p in (
            np.array([]),
            np.repeat([48, 53], 50),
            55 + np.sin(np.arange(400) * 0.15) * 0.24,
        ):
            self.assertEqual(islands(p, np.ones(len(p)))["minimum_ms"], 46)
        with self.assertRaises(ValueError):
            islands([np.nan], [0.8])

    def test_very_short(self):
        p = np.repeat(np.tile([48, 52, 55], 20), 7)
        self.assertEqual(islands(p, np.ones(len(p)))["minimum_ms"], 35)
        self.assertEqual(islands(p[:100], np.ones(100))["minimum_ms"], 46)


class Subdivision(unittest.TestCase):
    def test_swing_and_binary(self):
        for period in (0.24, 0.37, 0.5, 0.78):
            grid = np.arange(17) * period
            for d in [3, 4]:
                onset = np.arange(16 * d) * period / d
                self.assertEqual(ternary(onset, grid), d == 3)
                ticks, divs = fit_attacks(onset, grid, d == 3)
                np.testing.assert_array_equal(ticks, np.arange(len(ticks)) * (24 // d))
                self.assertEqual(divs, [d] * 16)
        self.assertFalse(ternary([0.1, 0.2], grid))
        self.assertIsNone(fit_attacks([0.1, 0.1], grid, False))
        self.assertIsNone(fit_attacks(np.linspace(0.01, 0.19, 10), grid, True))

    def test_kit_from_pcm(self):
        rate = 22050
        for d in [3, 4]:
            x = np.zeros(rate * 8)
            t = np.arange(900) / rate
            click = np.exp(-85 * t) * np.sin(2 * np.pi * 1300 * t)
            strikes = np.arange(0.5, 7.75, 0.45 / d)
            for time in strikes:
                i = round(rate * time)
                x[i : i + len(t)] += click
            hits = pulses(x, rate)
            self.assertGreater(len(hits), len(strikes) * 0.9)
            self.assertEqual(ternary(hits, 0.5 + 0.45 * np.arange(18)), d == 3)
        self.assertEqual(len(pulses(np.zeros(11025), 11025)), 0)

    def test_varied_lengths(self):
        rng = np.random.default_rng(14)
        for bpm in (96, 135, 176, 215):
            div = [2, 3, 4, 6, 3, 4, 3, 2] * 3
            q = np.arange(len(div) + 1) * 60 / bpm
            times = np.concatenate(
                [np.linspace(a, b, d, endpoint=False) for a, b, d in zip(q, q[1:], div)]
            )
            ticks, ratios = fit_attacks(times + rng.uniform(-0.003, 0.003, len(times)), q, True)
            self.assertTrue(np.all(np.diff(ticks) > 0))
            self.assertLess(max(abs(q[1] * np.array(ticks) / 24 - times)), 0.01)
            self.assertEqual(len(ratios), len(div))

    def test_kit(self):
        from scripts.audio_to_gp8.mir.subdivisions import kit_thirds

        rows = [dict(a=k, b=k + 1, p=[36]) for k in [0, 1, 3, 4, 6]]
        for period in (0.27, 0.45, 0.65):
            events, d = kit_thirds(
                rows,
                period * np.array([0, 1 / 3, 2 / 3, 1, 1.5]),
                period * np.arange(3),
                4,
            )
            self.assertEqual(d, [3, 4])
            self.assertEqual([n["a"] for n in events], [0, 8, 16, 24, 36])
            self.assertEqual([n["p"] for n in rows], [n["p"] for n in events])
            _, d = kit_thirds(
                rows,
                period * np.array([0, 0.25, 0.5, 0.75, 1]),
                period * np.arange(3),
                4,
            )
            self.assertEqual(d, [4, 4])

    def test_imported_quintuplet(self):
        from scripts.audio_to_gp8.notation import between_peaks

        self.assertEqual(list(split_segments(0, 12, [5], 60)), [(0, 12, 1, 5)])
        self.assertEqual(list(split_segments(12, 60, [5], 60)), [(12, 60, 4, 5)])
        with self.assertRaises(ValueError):
            list(split_segments(0, 24, [5]))
        note = dict(a=0, b=60, bend=[[0, 0], [20, 50], [50, 0], [80, 50], [100, 0]])
        div = [1]
        self.assertEqual(list(between_peaks(note, div, 60)), [30])
        self.assertEqual(div, [2])

    def test_exact_lengths(self):
        for d in (1, 2, 3, 4, 6, 8):
            for a in range(0, 24, 24 // d):
                for b in range(a + 24 // d, 49, 24 // d):
                    chunks = list(split_segments(a, b, [d, d]))
                    self.assertEqual(sum(v - u for u, v, *_ in chunks), b - a)
                    for u, v, written, ratio in chunks:
                        self.assertEqual(v - u, written * 6 * (2 / 3 if ratio == 3 else 1))
        with self.assertRaises(ValueError):
            list(split_segments(1, 24, [3]))


class Clock(unittest.TestCase):
    def test_isolated_transition(self):
        for m in [3, 4, 5]:
            counts = [m] * 4 + [2] + [m] * 5
            periods = [0.47] * 4 + [0.32] * 6
            beats = 0.3 + np.r_[0, np.cumsum(np.repeat(periods, counts))]
            down = beats[np.r_[0, np.cumsum(counts)]]
            start, edges, meters, p = supported_clock(
                beats, beats + 0.004, down, down + 0.004, 0.3, down[-1] + 0.05
            )
            self.assertEqual(meters, [f"{n}/4" for n in counts])
            np.testing.assert_allclose(np.diff(edges) / np.diff(start), periods)
            times = 0.3 + np.arange(len(beats)) * 0.47
            d = times[np.r_[0, np.cumsum(counts)]]
            self.assertIsNone(supported_clock(times, times, d, d, 0.3, d[-1] + 0.1))

    def test_noisy_tail(self):
        b = 0.43 * np.arange(45) + 0.3
        d = b[::4]
        corrupt = np.sort(np.r_[d[:-2], d[-3] + 0.15, d[-3] + 0.35])
        x = supported_clock(b, b, corrupt, d, 0.3, b[-1] + 0.1)
        self.assertEqual(len(x[2]), 11)
        self.assertIsNone(supported_clock(b, b, d + 0.25, d, 0.3, b[-1] + 0.1))
        self.assertIsNone(supported_clock(b, b, d, d, 0.3, b[-1] + 15))

    def test_lock(self):
        t = np.arange(6) * 1.6
        np.testing.assert_allclose(lock(t, np.arange(6) * 4, t + 0.02), t + 0.02)
        np.testing.assert_allclose(lock(t, np.arange(6) * 4, t + 0.3), t)


class Pitch(unittest.TestCase):
    def test_reject_uncorrelated_drop(self):
        for depth in (7, 10, 14):
            y = np.linspace(0, -depth, 60)
            self.assertEqual(descent(y, np.ones(60), np.zeros(60)), 60)
            self.assertIsNone(descent(y, np.ones(60), np.ones(60)))
            self.assertIsNone(descent(y, np.zeros(60), np.zeros(60)))
        self.assertIsNone(descent(np.r_[np.zeros(20), np.full(40, -12)], np.ones(60), np.zeros(60)))
        self.assertIsNone(descent(np.linspace(0, -1, 60), np.ones(60), np.zeros(60)))

    def test_dive_from_audio(self):
        for root in (110, 196):
            rate = 22050
            t = np.arange(round(rate * 1.3)) / rate
            pitch = np.interp(t, [0, 0.4, 1, 1.3], [0, 0, -8, -8])
            phase = np.cumsum(2 * np.pi * root * np.exp2(pitch / 12) / rate)
            audio = sum(np.sin(h * phase) / h**0.5 for h in range(1, 9))
            result = glides([dict(start=0, stop=40)], audio, rate, np.zeros(130))
            self.assertTrue(result)
            self.assertLessEqual(min(v for _, v in result[0][-1]), -325)
            self.assertEqual(result[0][-1][-1], (100, 0))

    def test_turns(self):
        x = np.interp(
            np.arange(65),
            [0, 10, 14, 20, 24, 32, 36, 42, 46, 64],
            [60, 60, 62, 62, 60, 60, 62, 62, 60, 60],
        )
        e = dict(conf=np.ones(65), rms=np.ones(65))
        for pick in (0, 0.6):
            seq = [
                dict(start=a, stop=b, p=[int(p)])
                for a, b, p in zip([0, 12, 22, 34, 44], [12, 22, 34, 44, 65], [60, 62, 60, 62, 60])
            ]
            out = ornaments(seq, x, np.full(65, pick), e, [])
            self.assertEqual(len(out), 5 if pick else 1)
            if not pick:
                self.assertEqual(max(v for k, v in out[0]["bend"]), 100)

    def test_melody_from_pcm(self):
        rate = 22050
        for transposition in (0, 5):
            notes = np.array([60, 64, 67, 65, 62, 60]) + transposition
            f = np.repeat(notes, 10)
            e = dict(
                time=np.arange(60) * 0.01,
                cre=f,
                conf=np.ones(60),
                path=f,
                rms=np.ones(60),
            )
            for k in ("gs", "ms", "ma", "ga", "go"):
                e[k] = np.eye(49)[f - 40]
            t = np.arange(rate // 10) / rate
            y = np.concatenate(
                [np.sin(2 * np.pi * 440 * np.exp2((n - 69) / 12) * t) for n in notes]
            )
            path, flux = ridge(y, rate, e)
            seq = segments(path, flux, e)
            self.assertEqual([n["p"][0] for n in seq], list(notes))
            self.assertTrue(np.all(np.diff(onset_times(seq, flux, e)) > 0))


if __name__ == "__main__":
    unittest.main()
