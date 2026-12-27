"""Shared GPIF physical staff, tablature and GP8 view addressing rules."""
import re
import struct
from typing import NamedTuple

PART = "Content/PartConfiguration"
LAYOUT = "Content/LayoutConfiguration"
SCORE = "Content/score.gpif"


class Parts(NamedTuple):
    masks: list
    settings: list
    selected: int


def read_parts(data):
    """Big endian. Check lengths before iterating over untrusted counts."""
    if len(data) < 8:
        raise ValueError("truncated PartConfiguration")
    count = int.from_bytes(data[:4], "big")
    pos, end = 4, len(data) - 4
    if not 1 <= count <= (end - pos) // 6:
        raise ValueError(f"invalid view count {count}")
    masks, settings = [], []
    for i in range(count):
        if pos + 5 > end:
            raise ValueError(f"truncated view {i}")
        setting, size = struct.unpack_from(">BI", data, pos)
        pos += 5
        if not 1 <= size <= end - pos:
            raise ValueError(f"view {i} invalid track count {size}")
        masks.append(list(data[pos:pos + size]))
        settings.append(setting)
        pos += size
    selected = int.from_bytes(data[end:], "big")
    if pos != end or selected >= count:
        raise ValueError(f"unexpected bytes or selection {selected} in {count} views")
    return Parts(masks, settings, selected)


def view_ids(root, names):
    """Use GPIF declaration order, never ZIP ordering or lexicographic IDs."""
    declared = [n.get("id", "") for n in root.findall("ScoreViews/ScoreView")]
    found = [name.split("/")[-1][:-5] for name in names
             if name.startswith("Content/ScoreViews/") and name.endswith(".gpsv")]
    for seq in (declared, found):
        if any(not re.fullmatch(r"0|[1-9][0-9]*", s) for s in seq) or len(set(seq)) != len(seq):
            raise ValueError(f"invalid or duplicate score view IDs {seq}")
    if declared and set(declared) != set(found) and names:
        raise ValueError(f"GPIF views {declared}, archive views {found}")
    return declared or sorted(found, key=int)


def view_tracks(count, ntracks):
    if count not in (1, ntracks + 1):
        raise ValueError(f"{count} views for {ntracks} tracks, expected full score or full score + parts")
    return [list(range(ntracks))] + [[i] for i in range(count - 1)]


def check_parts(parts, ids, ntracks):
    if ids and len(ids) != len(parts.masks):
        raise ValueError(f"{len(parts.masks)} configurations for {len(ids)} score views")
    tracks = view_tracks(len(parts.masks), ntracks)
    for i, (row, group) in enumerate(zip(parts.masks, tracks)):
        if len(row) != len(group):
            raise ValueError(f"view {i} expected {len(group)} tracks, found {len(row)}")
    return tracks


def check_styles(names, ids):
    styles = [n for n in names if re.fullmatch(r"Content/Stylesheets/scoreview\d+\.gpss", n)]
    if styles and set(styles) != {f"Content/Stylesheets/scoreview{i}.gpss" for i in ids}:
        raise ValueError(f"per-view stylesheet IDs disagree with score views {ids}")
    if any(not names[n] for n in styles):
        raise ValueError("empty view stylesheet")


def visibility(data, groups):
    """Read only the known visibility bytes, never infer view count from zoom."""
    if data is None or (groups == [[0]] and data == bytes.fromhex("00000001010000000000")):
        return [[True] * len(group) for group in groups]
    size = sum(map(len, groups))
    if len(data) < 6 + size:
        raise ValueError("truncated LayoutConfiguration")
    if len(data) not in (6 + size, 10 + size) or any(b not in (0, 1, 255) for b in data[6:6+size]):
        raise NotImplementedError("unrecognized LayoutConfiguration, source preserved")
    pos, result = 6, []
    for group in groups:
        result.append([bool(b) for b in data[pos:pos+len(group)]])
        pos += len(group)
    return result


def visible_rows(tracks, masks, staff_counts):
    """(track position, physical staff, notation) in display order."""
    if len(tracks) != len(masks):
        raise ValueError("track/mask count mismatch")
    return [(t, s, mode) for t, mask in zip(tracks, masks)
            for s in range(staff_counts[t]) for mode in range(4) if (mask or 1) & (1 << mode)]


def property_text(node, name, child):
    return (node.findtext(f'Properties/Property[@name="{name}"]/{child}') or "").strip()


def fretboard(staff):
    try:
        tuning = tuple(int(p) for p in property_text(staff, "Tuning", "Pitches").split())
        if any(not 0 <= p <= 127 for p in tuning):
            tuning = ()
    except ValueError:
        tuning = ()
    limit = property_text(staff, "FretCount", "Number") or property_text(staff, "FretCount", "Fret")
    try:
        return tuning, int(limit or 127)
    except ValueError:
        return tuning, -1


def tab_error(note, board):
    tuning, limit = board
    string = property_text(note, "String", "String")
    fret = property_text(note, "Fret", "Fret")
    try:
        i, n = int(string), int(fret)
        if 0 <= i < len(tuning) and 0 <= n <= limit and tuning[i] + n <= 127:
            return None
    except ValueError:
        pass
    return f"String={string!r} Fret={fret!r} strings={len(tuning)} maxFret={limit}"
