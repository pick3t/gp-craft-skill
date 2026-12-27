"""Dense monophonic passages with a shared quarter clock. No source-specific time regions."""

import json
from pathlib import Path

import numpy as np
import scipy.ndimage as nd
import scipy.signal as ss
import soundfile as sf

from .subdivisions import fit_attacks, islands, pulses, ternary


def ridge(audio, rate, e):
    """Whitened harmonic comb with short and long windows and a transition penalty."""
    y = ss.resample_poly(audio, 11025, rate)
    midi = np.arange(38, 89, 1 / 12)
    h = np.arange(1, 15)
    ix = np.rint(440 * np.exp2((midi[:, None] - 69) / 12) * h * 4096 / 11025).astype(int)
    weight = h**-0.28 * (ix < 2048)
    ix = ix.clip(0, 2048)
    col = np.rint(midi - 40).astype(int).clip(0, 48)
    dp = abs(midi[:, None] - midi)
    cost = np.minimum(0.045 * dp**0.94 + 0.12, 0.43)
    np.fill_diagonal(cost, 0)
    hist = np.empty((len(e["time"]), len(midi)), np.int16)
    prior = np.zeros(len(midi))
    flux = np.zeros(len(hist))
    y = np.pad(y, 512)
    for i in range(0, len(hist), 96):
        sl = slice(i, i + 96)
        center = np.rint(e["time"][sl] * 11025).astype(int) + 512
        scores = []
        for width in (416, 756):
            frames = y[center[:, None] + np.arange(-width // 2, width // 2)]
            z = abs(np.fft.rfft(frames * np.hanning(width), 4096))
            z /= np.maximum(1e-6, np.sqrt(np.mean(z**2, axis=1))[:, None])
            floor = nd.uniform_filter1d(z, 51 if width > 600 else 79, axis=1)
            partials = np.maximum(0, z - 0.76 * floor)[:, ix] ** 0.72 * weight
            energy = partials.sum(2)
            odd = partials[:, :, ::2].sum(2)
            sc = energy * (0.53 + 0.47 * np.clip(odd / (energy + 0.01) * 2.8, 0, 1))
            scores.append(sc / sc.max(1, keepdims=True).clip(1e-8))
            if width == 416:
                if i == 0:
                    prev = z[:1].repeat(2, axis=0)
                diff = z - nd.maximum_filter1d(np.concatenate([prev, z])[:-2], 13, axis=1)
                flux[sl] = np.maximum(0, diff).sum(1) / z.sum(1).clip(1e-7)
                prev = z[-2:]
        cre = np.exp(-0.5 * ((midi - e["cre"][sl, None]) / 0.30) ** 2) * e["conf"][sl, None]
        support = (
            0.53 * (0.44 * scores[0] + 0.56 * scores[1])
            + 0.08 * e["ms"][sl][:, col]
            + 0.09 * e["ga"][sl][:, col]
            + 0.06 * e["ma"][sl][:, col]
            + 0.30 * cre
        )
        for k, row in enumerate(support, i):
            trans = prior[:, None] - cost * np.clip(1.8 - 3 * flux[k], 0.5, 1.4)
            hist[k] = trans.argmax(0)
            prior = trans.max(0) + row
    best = [np.argmax(prior)]
    for row in hist[:0:-1]:
        best.append(row[best[-1]])
    return nd.median_filter(midi[best[::-1]], 3), flux


def segments(track, flux, e):
    labels = np.rint(track).astype(int)
    threshold = max(0.002, np.percentile(e["rms"], 85) * 0.15)
    bounds = np.r_[0, np.flatnonzero(np.diff(labels)) + 1, len(labels)]
    seq = []
    for a, b in zip(bounds, bounds[1:]):
        p = int(labels[a])
        if not 40 <= p <= 88 or np.median(e["rms"][a:b]) < threshold:
            continue
        level = e["ga"][a:b, p - 40].max()
        edge = flux[max(0, a - 2) : a + 2].max()
        if b - a < 4 and not (b - a == 3 and level > 0.42 and edge > 0.25):
            continue
        confidence = np.mean(e["conf"][a:b])
        alt = int(round(np.median(e["path"][a:b])))
        if abs(alt - p) > 2 and confidence < 0.25 and level < 0.31:

            def support(k):
                return np.mean(
                    e["ga"][a:b, k - 40]
                    + e["ma"][a:b, k - 40]
                    + e["ms"][a:b, k - 40]
                    + e["gs"][a:b, k - 40]
                )

            if support(alt) > support(p) + 0.3:
                p = alt
        if seq and seq[-1]["p"][0] == p and a - seq[-1]["stop"] <= 5 and edge < 0.35:
            seq[-1]["stop"] = int(b)
            continue
        seq.append(
            dict(
                start=int(a),
                stop=int(b),
                p=[p],
                vel=int(np.clip(78 + 55 * edge, 60, 113)),
            )
        )
    clean = []
    for i, n in enumerate(seq):
        if clean and i + 1 < len(seq):
            a, b, p = n["start"], n["stop"], n["p"][0]
            before, after = clean[-1]["p"][0], seq[i + 1]["p"][0]
            q = e["conf"][a:b].mean()
            level = e["ga"][a:b, p - 40].max()
            if before == p and a - clean[-1]["stop"] <= 6:
                clean[-1]["stop"] = b
                continue
            if (
                b - a <= 5
                and before != after
                and min(abs(before - p), abs(after - p)) <= 1
                and flux[max(a - 2, 0) : a + 2].max() < 0.28
                and level < 0.35
            ):
                continue
            if (
                b - a <= 6
                and q < 0.2
                and level < 0.23
                and (abs(before - after) < 4 or min(abs(before - p), abs(after - p)) > 5)
            ):
                continue
        clean.append(n)
    seq = clean
    return seq


def descent(trajectory, confidence, attack):
    """A sustained harmonic stack must fall together without a second attack."""
    y = np.asarray(trajectory)
    c = np.asarray(confidence)
    if len(y) < 24 or len(y) != len(c) or abs(y[0]) > 0.5:
        return
    sustained = (nd.uniform_filter1d(c.astype(float), 5) > 0.46) & (y < -4)
    if sustained.sum() < 8 or min(y[sustained]) > -6:
        return
    stop = int(np.flatnonzero(sustained)[-1]) + 1
    if (
        np.mean(c[:stop] > 0.42) < 0.75
        or np.max(abs(np.diff(y[:stop])), initial=0) > 0.85
        or np.max(attack[:stop], initial=0) > 0.34
        or np.max(y[:stop]) > 1
    ):
        return
    return stop


def glides(seq, audio, rate, flux):
    # Match a stable spectral template across partial dropouts. Reject single
    # sinusoids and octave swaps. A later attack must stop a slide or dive.
    y = np.pad(ss.resample_poly(audio, 11025, rate), 500)
    offsets = np.arange(-18, 4, 0.125)
    bins = np.arange(1, 770)
    ix = np.rint(np.exp2(offsets[:, None] / 12) * bins).astype(int)
    distance = abs(offsets[:, None] - offsets)
    cost = distance * 0.07 + np.maximum(0, distance - 0.27) ** 2 * 1.45
    result = []
    for evt in seq:
        a, b = evt["start"], evt["stop"] - 1
        if b - a < 20 or b + 25 >= len(flux):
            continue
        n = min(len(flux) - b, 150)
        centers = np.rint(np.arange(b - 7, b + n) * 110.25).astype(int) + 500
        z = abs(np.fft.rfft(y[centers[:, None] + np.arange(-458, 458)] * np.hanning(916), 4096))[
            :, :1024
        ]
        z /= np.linalg.norm(z, axis=1, keepdims=True).clip(1.0e-8)
        template = z[:8, 1:770].mean(0)
        if len(ss.find_peaks(template, prominence=0.06, distance=12)[0]) < 3:
            continue
        weights = template * np.sqrt(np.clip(bins / 170, 0.4, 2))
        prior = -10 * offsets**2
        hist = []
        features = []
        for spectrum in z[7:]:
            score = (spectrum[ix] * weights).sum(1) * np.exp2(offsets / 24)
            trans = prior[:, None] - cost
            hist.append(trans.argmax(0))
            prior = trans.max(0) + score
            features.append(score)
        path = [prior.argmax()]
        for h in hist[:0:-1]:
            path.append(h[path[-1]])
        curve = offsets[path[::-1]]
        conf = np.array(features)[np.arange(n), path[::-1]]
        stop = descent(curve, conf, flux[b : b + n])
        if stop is None:
            continue
        # The indicated wheel depth is conservative. Reset before the next attack.
        end = b + stop
        points = {0: 0}
        for k in [*range(0, stop, 6), stop - 1]:
            points[round(98 * (b + k - a) / (end - a))] = (
                round(float(np.clip(curve[k], -12, 0)) * 2) * 25
            )
        points[100] = 0
        result.append((a, end, sorted(points.items())))
    return result


def ornaments(seq, x, flux, e, dips):
    from .adaptive import contour

    for a, b, shape in dips:
        for n in seq:
            if n["start"] == a:
                n.update(whammy=shape, stop=b)
        seq = [n for n in seq if not a < n["start"] < b]
    out = []
    i = 0
    while i < len(seq):
        n = seq[i]
        a, b = n["start"], n["stop"]
        p = n["p"][0]
        i += 1
        if "whammy" not in n and p > 40:
            # Collapse repeated up/down plateaus only if the intervening
            # contour is connected and no strong pick is visible.
            turns = []
            while i + 1 < len(seq):
                u, v = seq[i : i + 2]
                l, r = u["start"], v["start"]
                amount = u["p"][0] - p
                if (
                    "whammy" in u
                    or "whammy" in v
                    or v["p"][0] != p
                    or not 1 <= amount <= 3
                    or l - seq[i - 1]["start"] < 7
                    or not 4 <= r - l <= 16
                    or v["stop"] - r < 5
                    or v["stop"] - a > 90
                    or l - b > 5
                    or r - u["stop"] > 5
                ):
                    break
                movement = np.r_[x[l - 4 : l + 5], x[r - 4 : r + 5]] - p
                support = np.count_nonzero((movement > 0.22) & (movement < amount - 0.15))
                if (
                    max(flux[l - 2 : l + 2].max(), flux[r - 2 : r + 2].max()) > 0.35
                    or (amount > 1 and support < 2)
                    or e["conf"][l:r].mean() < 0.25
                ):
                    break
                peak = 25 * round(2 * float(np.percentile(x[l:r] - p, 70)))
                if peak <= 0:
                    break
                turns.extend([(l - 3, 0), (l + 2, peak), (r - 2, peak), (r + 3, 0)])
                b = v["stop"]
                i += 2
            if turns:
                knots = {0: 0, 100: 0}
                for t, v in turns:
                    knots[round(100 * (t - a) / (b - a))] = v
                n.update(stop=b, bend=sorted(knots.items()))
            elif b - a >= 20 and flux[a + 5 : b - 4].max(initial=0) < 0.32:
                curve = contour(x[a:b], e["conf"][a:b], p)
                if curve:
                    n["bend"] = curve
        if out and not any(k in v for v in (out[-1], n) for k in ["whammy", "bend"]):
            prev = out[-1]
            diff = p - prev["p"][0]
            if (
                1 <= abs(diff) <= 4
                and a - prev["stop"] < 5
                and flux[max(0, a - 2) : a + 3].max(initial=0) < 0.22
                and e["conf"][a:b].mean() > 0.4
            ):
                prev["link"] = "hopo"
        out.append(n)
    # Compress a monotone multi-semitone glide into one slide to a stable
    # destination. Never bridge a fresh attack, a gap, or another technique.
    clean = []
    i = 0
    while i < len(out):
        n = out[i]
        clean.append(n)
        i += 1
        if n["stop"] - n["start"] < 12 or "bend" in n or "whammy" in n:
            continue
        a = n["stop"]
        for j in range(i + 1, len(out)):
            v = out[j]
            b = v["start"]
            if b <= a:
                break
            if b - a > 42 or "whammy" in v or "bend" in v or v["start"] - out[j - 1]["stop"] > 5:
                break
            diff = v["p"][0] - n["p"][0]
            if abs(diff) > 15 or flux[a:b].max(initial=0) > 0.36:
                break
            if abs(diff) < 5 or v["stop"] - b < 6 or b - a < 9:
                continue
            path = x[a : b + 1] * np.sign(diff)
            if np.ptp(path) > abs(diff) + 1 or min(np.diff(path)) < -0.6:
                break
            if abs(path[-1] - path[0]) < 0.65 * abs(diff):
                continue
            if np.max(abs(np.diff(path))) < 4 and min(e["rms"][a:b]) > 0.002:
                n.update(stop=b, link="slide")
                i = j
            break
    return clean


def onset_times(notes, flux, e):
    times = []
    for n in notes:
        a = n["start"]
        lo = max(0, a - 3)
        # Center of the transition from one stable plateau to the next.
        gap = a - (notes[len(times) - 1]["stop"] if times else a)
        frame = a - min(2, max(0, gap)) * 0.5
        peak = lo + int(np.argmax(flux[lo : a + 1]))
        if flux[peak] > 0.22 and e["go"][lo : a + 3, n["p"][0] - 40].max() > 0.30:
            frame = 0.5 * frame + 0.5 * peak
        times.append(frame * 0.01)
    return times


def refine(meta, e, source):
    data = np.load("f0_guitar.npz")
    info = islands(data["pitch"], data["prob"])
    if "divisions" in meta or not info["rapid"] or meta["pickup_q"] or not source:
        return info
    grid = np.array(meta["grid"])
    q = meta["cells_per_quarter"]
    beats = grid[::q]
    drums, rate = sf.read("stems/drums.wav", dtype="float32")
    hits = pulses(drums.mean(1), rate)
    info["thirds"] = ternary(hits, beats)
    if not info["thirds"]:
        return info
    guitar, rate = sf.read("stems/guitar.wav", dtype="float32")
    audio = guitar.mean(1)
    x, flux = ridge(audio, rate, e)
    seq = segments(x, flux, e)
    seq = [z for z in seq if beats[0] <= z["start"] * 0.01 < beats[-1] - 0.03]
    dips = glides(seq, audio, rate, flux)
    notes = ornaments(seq, x, flux, e, dips)
    # Stable pitch often arrives after the pick. Snap to a preceding energy rise
    # only within the short analysis window. Keep the original attack order.
    attacks = onset_times(notes, flux, e)
    fit = fit_attacks(attacks, beats, True)
    if fit is None:
        info["abstain"] = "no monotone subdivision path"
        return info
    ticks, divs = fit
    symbols = json.loads(Path("chords.json").read_text())
    if any((int(k) * (24 // q)) % (24 // divs[int(k) // q]) for k in symbols):
        info["abstain"] = "chord conflicts with proposed subdivision"
        return info
    new = np.interp(np.arange((len(beats) - 1) * 24 + 1) / 24, np.arange(len(beats)), beats)
    if len(ticks) < len(source) * 0.65 or len(ticks) > len(source) * 1.6:
        info["abstain"] = "unsupported event density"
        return info
    for i, (a, b, n) in enumerate(zip(ticks, ticks[1:] + [len(new) - 1], notes)):
        # Preserve meaningful rests by snapping the release to an existing subdivision.
        stop = n["stop"] * 0.01
        if stop < new[b] - 0.10 and not n.get("link") and stop > new[a]:
            tick = int(np.interp(stop, new, np.arange(len(new))))
            step = 24 // divs[tick // 24]
            b = min(b, max(a + 24 // divs[a // 24], round(tick / step) * step))
        n.update(a=a, b=b)

    def read(k):
        return json.loads(Path(k + ".json").read_text())

    def write(k, d):
        Path(k + ".json").write_text(json.dumps(d, allow_nan=False))

    scale = 24 // q
    divisions = {"lead": divs}
    # Leave unrelated tracks on their exact binary lattice.
    from .subdivisions import kit_thirds

    kit, divisions["drums"] = kit_thirds(read("drums.events"), hits, beats, q)
    write("drums.events", kit)
    info["kit_ternary_beats"] = divisions["drums"].count(3)
    for part in ("initial", "rhythm", "bass", "keys"):
        rows = read(part + ".events")
        for n in rows:
            n.update(a=n["a"] * scale, b=n["b"] * scale)
        write(part + ".events", rows)
        divisions[part] = [q] * len(divs)
    write("chords", {int(k) * scale: v for k, v in symbols.items()})
    write("lead.events", notes)
    meta.update(
        cells_per_quarter=24,
        divisions=divisions,
        bar=[k * scale for k in meta["bar"]],
        grid=new.tolist(),
    )
    write("grid", meta)
    info.update(
        accepted=len(notes),
        wheel_count=sum("whammy" in n for n in notes),
        ternary_beats=sum(d in [3, 6] for d in divs),
    )
    return info
