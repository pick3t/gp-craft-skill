"""Standard-library Viterbi paths for single lines and simultaneous guitar notes."""

from collections import Counter
from functools import lru_cache
from itertools import combinations
from math import inf

TUNING = (40, 45, 50, 55, 59, 64)


@lru_cache(maxsize=4096)
def positions(chord):
    """Low to high, one pitch per string. Open strings do not require a finger."""
    result = []
    if not chord or tuple(sorted(set(chord))) != chord:
        return result
    for strings in combinations(range(len(TUNING)), len(chord)):
        frets = tuple(p - TUNING[s] for p, s in zip(chord, strings))
        held = [f for f in frets if f]
        if min(frets) < 0 or max(frets) > 24 or max(held, default=0) - min(held, default=0) > 4:
            continue
        result.append((strings, frets, min(held, default=1)))
    return result


def _path(seq, options, transition):
    history = []
    costs = [0.0]
    prior = [None]
    for i, n in enumerate(seq):
        states = list(options(i, n))
        if not states:
            raise ValueError(f"no playable fingering at event {i}: {n['p']}")

        def advance(link):
            row = []
            for state, local in states:
                score, j = min(
                    (c + transition(i, old, state, link), j)
                    for j, (c, old) in enumerate(zip(costs, prior))
                )
                if score < inf:
                    row.append((state, local + score, j))
            return row

        link = seq[i - 1].get("link") if i else None
        row = advance(link)
        if not row and link:
            # A speculative legato mark must never force an impossible string change.
            seq[i - 1].pop("link")
            row = advance(None)
        prior, costs, indexes = zip(*row)
        history.append((prior, indexes))
    if seq and seq[-1].get("link"):
        seq[-1].pop("link")
    best = min(range(len(costs)), key=costs.__getitem__)
    for n, (states, indexes) in zip(reversed(seq), reversed(history)):
        yield n, states[best]
        best = indexes[best]


def fret(seq):
    def options(i, n):
        for state in positions(tuple(n["p"])):
            strings, frets, _ = state
            yield state, 0.017 * sum(frets) + 0.2 * (strings[-1] - strings[0] + 1 - len(strings))

    def transition(i, old, new, link):
        if not i:
            return 0.0
        distance = abs(old[2] - new[2])
        jump = abs(old[0][0] - new[0][0])
        weight = 0.25 if seq[i]["a"] - seq[i - 1]["b"] >= 2 else 1.0
        return weight * (0.09 * jump + 0.1 * distance + 0.045 * max(0, distance - 3) ** 2)

    for n, (strings, frets, pos) in _path(seq, options, transition):
        n.update(strings=list(strings), frets=list(frets), pos=pos)
    return seq


def optimize(seq, tuning=TUNING, maxf=24, bass=False, scale=1):
    """Choose the whole phrase together, preserving feasible slides and hammer/pull links."""

    def options(i, n):
        pitches = sorted(seq[min(len(seq) - 1, max(0, j))]["p"][0] for j in range(i - 4, i + 5))
        ref = 4 if bass else max(6, min(maxf - 3, pitches[6] - max(tuning) - 1))
        midi = n["p"][0]
        if midi == min(tuning):
            n.pop("vib", None)
        for s, base in enumerate(tuning):
            f = midi - base
            if not 0 <= f <= maxf or (not f and ("bend" in n or "vib" in n)):
                continue
            for x in range(max(1, f - 3), f + 1) if f else range(1, maxf + 1):
                local = (0.024 if bass else 0.015) * (x - ref) ** 2
                local += (0.09 if bass else 0.41) if not f else 0.012 * abs(f - ref)
                local += max(f - 15, 0) * (0.25 if bass else 0.055)
                if "bend" in n:
                    local += 0.65 * (f - x < 1) + 0.6 * (s < 2) + 1.2 * (f < 3)
                if "vib" in n:
                    local += 0.32 * (f == x)
                yield (s, f, x), local

    def transition(i, old, new, link):
        if not i:
            return 0.0
        ds, df, dx = [abs(a - b) for a, b in zip(new, old)]
        prev, n = seq[i - 1], seq[i]
        gap = n["a"] - prev["b"]
        if link and (ds or gap or not df or (link == "hopo" and df > 4)):
            return inf
        weight = 0.55 if gap >= 2 * scale else 0.85 if n["a"] - prev["a"] >= 5 * scale else 1.15
        return weight * (
            0.25 * dx
            + 0.13 * max(0, dx - 2) ** 1.6
            + 2.9 * max(0, dx - 4) ** 2
            + 0.22 * ds
            + 0.22 * max(0, ds - 1) ** 1.25
            + 0.035 * df
        ) + 0.92 * (n["p"] == prev["p"] and ds > 0)

    for n, (s, f, x) in _path(seq, options, transition):
        n.update(string=s, fret=f, pos=x)
    return seq


def finger(parts, scale=1):
    boards = {}
    for name in ("lead", "bass"):
        seq = parts.get(name, [])
        bass = name == "bass"
        tuning = (28, 33, 38, 43) if bass else TUNING
        if bass and any(n["p"][0] < 28 for n in seq):
            tuning = (23,) + tuning
        limit = 22 if bass else 24
        optimize(seq, tuning, limit, bass, scale)
        boards[name] = dict(
            tuning=tuning,
            max_fret=limit,
            links=dict(Counter(n["link"] for n in seq if "link" in n)),
            shift_max=max((abs(a["pos"] - b["pos"]) for a, b in zip(seq, seq[1:])), default=0),
        )
    rhythm = fret(parts.get("rhythm", []))
    lead = {(n["a"], n["b"], tuple(n["p"])): n for n in parts.get("lead", [])}
    for n in rhythm:
        same = lead.get((n["a"], n["b"], tuple(n["p"])))
        if same and n.get("bilateral"):
            n.update(strings=[same["string"]], frets=[same["fret"]], pos=same["pos"])
    if rhythm:
        boards["rhythm"] = dict(tuning=TUNING, max_fret=24, strokes=len(rhythm))
    return boards
