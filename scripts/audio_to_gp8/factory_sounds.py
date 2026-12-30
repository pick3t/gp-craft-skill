"""GP8 standard soundbank selectors. All samples and effects live in the player."""

from typing import NamedTuple


class Voice(NamedTuple):
    path: str
    patch: str
    pickup: int
    gain: float
    effects: tuple


# The path and patch are independent. Both guitar tones use the same samples.
# Leave headroom for chords, drums and the optional backing track.
VOICES = {
    "lead": Voice(
        "Stringed/Electric Guitars/Overdrive Guitar", "Strat-Guitar", 4, 0.60,
        (
            ("E03_OverdriveScreamer", "0.58 0.47 0.72"),
            ("A05_StackBritishVintage", "0.72 0.55 0.42 0.57 0.48"),
        ),
    ),
    "rhythm": Voice(
        "Stringed/Electric Guitars/Clean Guitar", "Strat-Guitar", 1, 0.57,
        (("A01_ComboTop30", "0.55 0.5 0.44 0.51 0.25 0.28 0 0"),),
    ),
    "keys": Voice(
        "Orchestra/Keyboard/Electric Piano", "MarkI-EPiano", 0, 0.57,
        (("M08_GraphicEQ10Band", "1 0 0.65 0.46 0.48 0.5 0.5 0.5 0.5 0.52 0.5 0.5 0.5"),),
    ),
    "bass": Voice(
        "Stringed/Basses/Clean Bass", "Pre-Bass", 0, 0.80,
        (("A10_StackClassic", "0.48 0 0 0.58 0.42 0.45 0.45 0.71"),),
    ),
    "drums": Voice(
        "Drums/Drums/Drumkit", "Drumkit-Master", 0, 0.55,
        (("M06_DynamicAnalogDynamic", "0.4 0.2 0.4 0.4 0.3 0.4 0.55 0.5"),),
    ),
}


class Hit(NamedTuple):
    midi: int
    element: str
    kind: str
    bank: str
    stroke: str
    line: int
    head: str


# GPIF numbers articulations across elements. Keep both hi-hat strokes together.
KIT = (
    Hit(36, "Kick Drum", "kickDrum", "Master-Kick", "pedal.hit.hit", 7, "Black"),
    Hit(38, "Snare", "snare", "Master-Snare", "stick.hit.hit", 3, "Black"),
    Hit(42, "Hi-Hat", "hiHat", "Master-Hihat", "stick.hit.closed", -1, "X"),
    Hit(46, "Hi-Hat", "hiHat", "Master-Hihat", "stick.hit.open", -1, "CircleX"),
    Hit(49, "Crash High", "crash", "Master-Crash02", "stick.hit.hit", -2, "X"),
    Hit(57, "Crash Medium", "crash", "Master-Crash01", "stick.hit.hit", -1, "X"),
    Hit(51, "Ride", "ride", "Master-Ride", "stick.hit.mid", 0, "X"),
    Hit(43, "Tom Very Low", "tom", "Master-Tom01", "stick.hit.hit", 6, "Black"),
    Hit(47, "Tom Medium", "tom", "Master-Tom03", "stick.hit.hit", 4, "Black"),
    Hit(50, "Tom Very High", "tom", "Master-Tom05", "stick.hit.hit", 1, "Black"),
)
