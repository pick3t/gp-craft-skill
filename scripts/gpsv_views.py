#!/usr/bin/env python3
"""Build GP8 multi-track ScoreViews (*.gpsv), PartConfiguration, and LayoutConfiguration.

Pure Python 3.9+ standard library. Compatible with gp8_validate.py view checks.
"""
import argparse
import os
import struct
import tempfile
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET


if __package__:
    from . import gp8_layout as layout
    from .gp8_validate import Audit, one, parser, wire
else:
    import gp8_layout as layout
    from gp8_validate import Audit, one, parser, wire


def encode_varint(n: int) -> bytes:
    if n < 0:
        raise ValueError(f"negative varint: {n}")
    out = bytearray()
    while n >= 128:
        out.append((n & 0x7F) | 0x80)
        n >>= 7
    out.append(n)
    return bytes(out)


def field_int(tag: int, value: int) -> bytes:
    return encode_varint(tag * 8) + encode_varint(value) if value else b""


def field_bytes(tag: int, payload: bytes = b"") -> bytes:
    return encode_varint(tag * 8 + 2) + encode_varint(len(payload)) + payload


def address(track, physical_staff, notation):
    return field_int(1, track) + field_int(2, physical_staff) + field_int(3, notation)


def obj_key(row, bar, slot, tag=b"0"):
    tail = field_bytes(5, field_int(1, slot)) if slot is not None else b""
    return field_bytes(1, tag) + field_bytes(2, address(*row)) + field_int(3, bar) + tail


def build_score_view(name, tracks, bar_beat_counts, chord_slots, system_rows, total_bars,
                     *, rows=None):
    """Encode one view. Accept legacy single-staff guitar counts for direct callers."""
    if rows is None:
        rows = [(t, 0, n) for t in tracks for n in (0, 1)]
        bar_beat_counts = {(t, 0, m): count for (t, m), count in bar_beat_counts.items()}
        chord_slots = {(t, 0, m, slot) for t, m, slot in chord_slots}
    if not rows or len(set(rows)) != len(rows) or list(dict.fromkeys(r[0] for r in rows)) != tracks:
        raise ValueError("invalid view rows")
    first = {}
    for row in rows:
        first.setdefault(row[:2], row)
    data = bytearray(field_bytes(2, name.encode("utf-8")))
    for m in range(total_bars):
        data += field_bytes(3, field_int(1, m) + field_int(2, m + 1) + field_bytes(6))

    cursor = 0
    for start, count in system_rows:
        if start != cursor or count <= 0 or start + count > total_bars:
            raise ValueError("invalid system range")
        cursor += count
        bounds = b"".join(field_bytes(1, field_bytes(2, address(*row)) + field_int(3, value))
                          for row, value in ((rows[0], start), (rows[-1], count)))
        system = bytearray(field_bytes(1, bounds) + field_int(10, start) + field_int(11, count))
        system += field_bytes(13, field_bytes(9) + field_bytes(11) + field_bytes(12))
        for row in rows:
            top = bytearray()
            if first[row[:2]] == row:
                for m in range(start, cursor):
                    key = (*row[:2], m)
                    for slot in range(bar_beat_counts.get(key, 0)):
                        if (*key, slot) in chord_slots:
                            obj = obj_key(row, m, slot, b"10")
                            top += field_bytes(9, field_bytes(1, field_bytes(1, obj)) + field_int(9, 10))
            above = field_bytes(11, bytes(top)) if top else b""
            lane = field_bytes(9, address(*row)) + field_bytes(11, above) + field_bytes(12)
            system += field_bytes(13, lane)
        data += field_bytes(4, bytes(system) + field_bytes(15) + field_bytes(16))
    if cursor != total_bars:
        raise ValueError("incomplete system coverage")

    for row in rows:
        staff = bytearray(field_bytes(1, address(*row)))
        for m in range(total_bars):
            block = bytearray(field_bytes(1, field_bytes(1, obj_key(row, m, None))))
            for slot in range(bar_beat_counts.get((*row[:2], m), 0)):
                block += field_bytes(
                    13, field_bytes(1, field_bytes(1, obj_key(row, m, slot)))
                    + field_int(18, slot) + field_int(19, slot + 1))
            staff += field_bytes(2, bytes(block))
        data += field_bytes(5, bytes(staff))
    return bytes(data)


def build_part_configuration(view_masks, settings=None, selected=0):
    """One mask per track in each view. Integers retain the old guitar count API."""
    settings = [0] * len(view_masks) if settings is None else settings
    if len(settings) != len(view_masks) or not 0 <= selected < len(view_masks):
        raise ValueError("invalid settings or selected view")
    out = bytearray(struct.pack(">I", len(view_masks)))
    for setting, masks in zip(settings, view_masks):
        if setting not in (0, 1, 255):
            raise ValueError(f"unsupported view setting {setting}")
        if isinstance(masks, int):
            masks = [3] * masks
        if not masks or any(mask not in (0, 1, 2, 3) for mask in masks):
            raise ValueError(f"unsupported display masks {masks}")
        out += struct.pack(">BI", setting, len(masks)) + bytes(masks)
    return bytes(out) + struct.pack(">I", selected)


def build_layout_configuration(view_count: int, group_count=None) -> bytes:
    """Use the conventional generated header only for newly authored scores."""
    if group_count is None:
        group_count = max(1, 2 * (view_count - 1))
    return struct.pack(">IH", view_count, 0x0100) + b"\xff" * group_count + bytes(4)


def parse_system_rows(total_bars: int, layout_text: str = "", default_bars: int = 4) -> list:
    counts = [int(x) for x in layout_text.split() if x.isdigit() and int(x) > 0]
    if counts and sum(counts) == total_bars:
        rows, pos = [], 0
        for c in counts:
            rows.append((pos, c))
            pos += c
        return rows
    return [(i, min(default_bars, total_bars - i)) for i in range(0, total_bars, default_bars)]


def collect_slots(root, tracks):
    """Map every physical staff, including -1 gaps. TAB needs all voices mapped."""
    def table(tag):
        return {n.get("id"): n for n in root.findall(f"{tag}s/{tag}")}

    bars, voices, beats, notes = map(table, ("Bar", "Voice", "Beat", "Note"))
    boards = {(t, s): layout.fretboard(staff)
              for t, track in enumerate(tracks)
              for s, staff in enumerate(track.findall("Staves/Staff") or [track])}
    counts, chords, mapped = {}, set(), set()
    eligible = [True] * len(tracks)
    for (t, s), (tuning, limit) in boards.items():
        if not tuning or limit < 0:
            eligible[t] = False
    for m, master in enumerate(root.findall("MasterBars/MasterBar")):
        refs = master.findtext("Bars", "").split()
        if len(refs) != len(boards):
            raise ValueError(f"m{m+1} expected {len(boards)} physical staff references")
        for (t, s), bid in zip(boards, refs):
            if bid == "-1":
                continue
            for vi, vid in enumerate(bars[bid].findtext("Voices", "").split()):
                if vid == "-1":
                    continue
                slots = voices[vid].findtext("Beats", "").split()
                if vi == 0:
                    counts[t, s, m] = len(slots)
                for slot, key in enumerate(slots):
                    if key == "-1":
                        continue
                    beat = beats[key]
                    if beat.find("Chord") is not None:
                        if vi or beat.find("GraceNotes") is not None:
                            raise ValueError(f"T{t+1} S{s+1} m{m+1} beat#{slot+1} invalid chord slot")
                        chords.add((t, s, m, slot))
                    for nid in beat.findtext("Notes", "").split():
                        if nid == "-1":
                            continue
                        note = notes[nid]
                        if layout.tab_error(note, boards[t, s]):
                            eligible[t] = False
                        else:
                            mapped.add(t)
    defaults = []
    for t, ok in enumerate(eligible):
        kind = tracks[t].findtext("InstrumentSet/Type", "")
        fretted = kind.endswith(("Guitar", "Bass", "Sitar"))
        defaults.append(3 if ok and (t in mapped or fretted) else 1)
    return counts, chords, eligible, defaults


def build_views_from_gpif(gpif_bytes, system_rows=None, include_parts=True, include_single_part=False,
                          *, view_masks=None, existing=None):
    """Use GPIF declaration order. Explicit view_masks override valid source choices."""
    root = ET.fromstring(gpif_bytes)
    for node in root.iter():
        node.tag = node.tag.rsplit("}", 1)[-1]
    table = {n.get("id"): n for n in root.findall("Tracks/Track")}
    order = root.findtext("MasterTrack/Tracks", "").split() or list(table)
    if not order or len(set(order)) != len(order) or set(order) != set(table):
        raise ValueError("invalid MasterTrack order")
    tracks = [table[k] for k in order]
    n = len(tracks)
    staff_counts = [len(t.findall("Staves/Staff")) or 1 for t in tracks]
    total = len(root.findall("MasterBars/MasterBar"))
    counts, chords, eligible, defaults = collect_slots(root, tracks)
    if system_rows is None:
        system_rows = parse_system_rows(total, root.findtext("Score/ScoreSystemsLayout", ""))

    existing = existing or {}
    ids = layout.view_ids(root, existing)
    parts = layout.read_parts(existing[layout.PART]) if layout.PART in existing else None
    if parts:
        layout.check_parts(parts, ids, n)
    if not ids:
        size = len(parts.masks) if parts else 1 + (n if include_parts and (n > 1 or include_single_part) else 0)
        ids = [str(i + 1) for i in range(size)]
    if include_single_part and n == 1 and len(ids) == 1:
        if root.find("ScoreViews/ScoreView") is not None:
            raise ValueError("cannot add an undeclared part to GPIF")
        ids.append(str(int(ids[0]) + 1))
    groups = layout.view_tracks(len(ids), n)
    layout.check_styles(existing, ids)
    masks = [[defaults[t] for t in group] for group in groups]
    settings, selected = [0] * len(ids), 0
    if parts:
        settings[:len(parts.settings)] = parts.settings
        selected = parts.selected
        for i, flags in enumerate(parts.masks):
            for j, (flag, t) in enumerate(zip(flags, groups[i])):
                if flag not in (0, 1, 2, 3):
                    raise ValueError(f"view {ids[i]} unsupported mask {flag:#x}, source preserved")
                if flag & 2 and not eligible[t]:
                    kind = tracks[t].findtext("InstrumentSet/Type", "")
                    if kind.endswith(("Guitar", "Bass", "Sitar")) and view_masks is None:
                        raise ValueError(f"view {ids[i]} T{t+1} invalid TAB, check tuning and frets")
                    flag = 1
                masks[i][j] = flag
    if view_masks is not None:
        layout.check_parts(layout.Parts(view_masks, settings, selected), ids, n)
        masks = view_masks
    files = {layout.PART: build_part_configuration(masks, settings, selected)}
    files[layout.LAYOUT] = existing.get(layout.LAYOUT,
                                         build_layout_configuration(len(ids), sum(map(len, groups))))
    shown = layout.visibility(files[layout.LAYOUT], groups)
    for i, (vid, group, flags) in enumerate(zip(ids, groups, masks)):
        if any(flag & 2 and not eligible[t] for t, flag in zip(group, flags)):
            raise ValueError(f"view {vid} TAB requires tuning and mapped notes")
        path = f"Content/ScoreViews/{vid}.gpsv"
        name = "Full score" if not i else tracks[i-1].findtext("Name") or f"Track {i}"
        if path in existing:
            title = one(wire(existing[path]), 2, b"")
            if title:
                name = title.decode("utf-8")
        visible = [t for t, show in zip(group, shown[i]) if show]
        if not visible:
            files[path] = field_bytes(2, name.encode("utf-8"))
            continue
        modes = [flag for flag, show in zip(flags, shown[i]) if show]
        rows = layout.visible_rows(visible, modes, staff_counts)
        files[path] = build_score_view(name, visible, counts, chords, system_rows, total, rows=rows)
    return files


def rebuild_gp(src: Path, dst: Path, include_single_part: bool = False, *, view_masks=None, max_bpm=300) -> int:
    """Validate a temporary candidate before exclusively creating a new output."""
    if not 30 < max_bpm < float("inf"):
        raise ValueError("invalid BPM limit")
    if dst.exists() or dst.is_symlink():
        raise ValueError("output already exists, choose a new path")
    with zipfile.ZipFile(src, "r") as zin:
        if len(set(zin.namelist())) != len(zin.namelist()):
            raise ValueError("duplicate archive members")
        existing = {k: zin.read(k) for k in zin.namelist()}
    files = build_views_from_gpif(existing[layout.SCORE], include_single_part=include_single_part,
                                  existing=existing, view_masks=view_masks)
    existing.update(files)
    with tempfile.TemporaryDirectory(dir=dst.parent) as tmp:
        candidate = Path(tmp) / "candidate.gp"
        with zipfile.ZipFile(candidate, "w") as zout:
            for k in sorted(existing):
                zout.writestr(zipfile.ZipInfo(k), existing[k], compress_type=zipfile.ZIP_DEFLATED)
        opts = parser().parse_args(["--max-bpm", str(max_bpm), str(candidate)])
        result = Audit(candidate, opts).run(candidate)
        if result["status"] == "FAIL" or "GPSV_UNKNOWN" in result["issues"]:
            raise ValueError(f"candidate rejected: {result['issues']}")
        os.link(candidate, dst)  # Publish the checked bytes without replacing an existing file.
    return sum(k.endswith(".gpsv") for k in files)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("source", type=Path, help="input .gp file (read-only)")
    ap.add_argument("-o", "--output", type=Path, required=True, help="new .gp copy with rebuilt views")
    ap.add_argument("--single-part", action="store_true", help="also emit a part for single-track scores")
    ap.add_argument("--max-bpm", type=float, default=300, help="BPM limit for candidate validation")
    ap.add_argument("--masks", help="track flags per view in declaration order, e.g. 3,1/2/1")
    args = ap.parse_args()
    try:
        masks = None if not args.masks else [[int(v, 0) for v in row.split(",")] for row in args.masks.split("/")]
        n = rebuild_gp(args.source, args.output, args.single_part, view_masks=masks, max_bpm=args.max_bpm)
    except (OSError, ValueError, KeyError, TypeError, NotImplementedError, ET.ParseError, zipfile.BadZipFile) as e:
        ap.error(str(e))
    print(f"Rebuilt {n} ScoreViews -> {args.output}")


if __name__ == "__main__":
    main()
