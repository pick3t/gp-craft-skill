"""Root hypotheses independent of the bass and a global signature from observed pitch classes."""

import numpy as np

NAMES = "C Db D Eb E F Gb G Ab A Bb B".split()
FORMS = {
    "": (0, 4, 7),
    "m": (0, 3, 7),
    "sus4": (0, 5, 7),
    "sus2": (0, 2, 7),
    "7": (0, 4, 7, 10),
    "maj7": (0, 4, 7, 11),
    "m7": (0, 3, 7, 10),
    "7sus4": (0, 5, 7, 10),
}


def quality(chroma, bass):
    """Require direct upper-voice support for inversions. Abstain on ambiguous thirds."""
    x = np.array(chroma, float)
    if x.max() <= 0:
        return
    x = x / x.max()
    best = {}
    for root in range(12):
        v = np.roll(x, -root)
        for tag, tones in FORMS.items():
            if root != bass and (v[0] < 0.32 or sum(v[k] > 0.22 for k in tones) < 3):
                continue
            if v[tones[1]] < 0.26 or v[7] < 0.15:
                continue
            if "sus" in tag and max(v[3], v[4]) > 0.25:
                continue
            if len(tones) > 3 and v[tones[-1]] < 0.28:
                continue
            score = sum(v[k] for k in tones) - 0.18 * len(tones) + 0.29 * (root == bass)
            score -= 0.25 * sum(v[k] for k in (2, 3, 4, 5) if k != tones[1])
            if root != bass:
                score -= 0.12
            name = NAMES[root] + tag + ("/" + NAMES[bass] if root != bass else "")
            best[name] = score
    if best:
        opts = sorted(best.items(), key=lambda x: -x[1])
        if len(opts) == 1 or opts[0][1] - opts[1][1] > 0.07:
            return opts[0][0]
