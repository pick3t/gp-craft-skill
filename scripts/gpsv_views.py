#!/usr/bin/env python3
"""Build GP8 multi-track ScoreViews (*.gpsv), PartConfiguration, and LayoutConfiguration.

Pure Python 3.9+ standard library. Compatible with gp8_validate.py view checks.
"""
import argparse
import struct
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET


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


def obj_key(track: int, staff: int, bar: int, slot, tag: bytes = b"0") -> bytes:
    seat = field_int(1, track) + field_int(3, staff)
    tail = field_bytes(5, field_int(1, slot)) if slot is not None else b""
    return field_bytes(1, tag) + field_bytes(2, seat) + field_int(3, bar) + tail


def build_score_view(
    name: str,
    tracks: list,
    bar_beat_counts: dict,
    chord_slots: set,
    system_rows: list,
    total_bars: int,
) -> bytes:
    """Build one GP8 protobuf .gpsv blob for the requested 0-based track indices.

    Parameters
    ----------
    name : str
        View title (e.g. 'Full score' or a track name).
    tracks : list[int]
        Ordered 0-based track indices included in this view.
    bar_beat_counts : dict[tuple[int, int], int]
        Mapping (track_idx, bar_idx) -> number of Voice 1 beat slots.
    chord_slots : set[tuple[int, int, int]]
        Set of (track_idx, bar_idx, beat_slot) tuples where Voice 1 carries a <Chord>.
    system_rows : list[tuple[int, int]]
        List of (start_bar_0based, bar_count) defining each system line.
    total_bars : int
        Total number of MasterBars in the score.
    """
    if not tracks:
        raise ValueError("view requires at least one track")
    data = bytearray(field_bytes(2, name.encode("utf-8")))
    for m in range(total_bars):
        data += field_bytes(3, field_int(1, m) + field_int(2, m + 1) + field_bytes(6))

    for start_bar, count in system_rows:
        first_ref = field_bytes(1, field_bytes(2, field_int(1, tracks[0])) + field_int(3, start_bar))
        last_ref = field_bytes(
            1, field_bytes(2, field_int(1, tracks[-1]) + field_int(3, 1)) + field_int(3, count)
        )
        sys_buf = bytearray(
            field_bytes(1, first_ref + last_ref) + field_int(10, start_bar) + field_int(11, count)
        )
        sys_buf += field_bytes(13, field_bytes(9) + field_bytes(11) + field_bytes(12))
        for t in tracks:
            top = bytearray()
            for m in range(start_bar, start_bar + count):
                n_slots = bar_beat_counts.get((t, m), 0)
                for slot in range(n_slots):
                    if (t, m, slot) in chord_slots:
                        key = obj_key(t, 0, m, slot, b"10")
                        top += field_bytes(9, field_bytes(1, field_bytes(1, key)) + field_int(9, 10))
            for st in (0, 1):
                above = field_bytes(11, bytes(top)) if top and st == 0 else b""
                lane = field_bytes(9, field_int(1, t) + field_int(3, st)) + field_bytes(11, above) + field_bytes(12)
                sys_buf += field_bytes(13, lane)
        data += field_bytes(4, bytes(sys_buf) + field_bytes(15) + field_bytes(16))

    for t in tracks:
        for st in (0, 1):
            staff = bytearray(field_bytes(1, field_int(1, t) + field_int(3, st)))
            for m in range(total_bars):
                block = bytearray(field_bytes(1, field_bytes(1, obj_key(t, st, m, None))))
                for slot in range(bar_beat_counts.get((t, m), 0)):
                    block += field_bytes(
                        13,
                        field_bytes(1, field_bytes(1, obj_key(t, st, m, slot)))
                        + field_int(18, slot)
                        + field_int(19, slot + 1),
                    )
                staff += field_bytes(2, bytes(block))
            data += field_bytes(5, bytes(staff))
    return bytes(data)


def build_part_configuration(view_track_counts: list) -> bytes:
    """Build Content/PartConfiguration for a sequence of views."""
    out = bytearray(struct.pack(">I", len(view_track_counts)))
    for n in view_track_counts:
        out += struct.pack(">BI", 0, n) + b"\x03" * n
    out += struct.pack(">I", 0)
    return bytes(out)


def build_layout_configuration(view_count: int) -> bytes:
    """Build Content/LayoutConfiguration for view_count views."""
    return struct.pack(">IH", view_count, 0x0100) + b"\xff\xff" * max(0, view_count - 1) + bytes(4)


def parse_system_rows(total_bars: int, layout_text: str = "", default_bars: int = 4) -> list:
    counts = [int(x) for x in layout_text.split() if x.isdigit() and int(x) > 0]
    if counts and sum(counts) == total_bars:
        rows, pos = [], 0
        for c in counts:
            rows.append((pos, c))
            pos += c
        return rows
    return [(i, min(default_bars, total_bars - i)) for i in range(0, total_bars, default_bars)]


def build_views_from_gpif(
    gpif_bytes: bytes, system_rows=None, include_parts: bool = True, include_single_part: bool = False
) -> dict:
    """Read Content/score.gpif and synthesize full-score + per-track .gpsv views & configs."""
    root = ET.fromstring(gpif_bytes)
    tracks_table = {n.get("id", "").strip(): n for n in root.findall("Tracks/Track")}
    bars_table = {n.get("id", "").strip(): n for n in root.findall("Bars/Bar")}
    voices_table = {n.get("id", "").strip(): n for n in root.findall("Voices/Voice")}
    beats_table = {n.get("id", "").strip(): n for n in root.findall("Beats/Beat")}

    track_ids = (root.findtext("MasterTrack/Tracks") or "").split() or list(tracks_table)
    track_names = [
        ((tracks_table[tid].findtext("Name") or f"Track {i + 1}").strip())
        for i, tid in enumerate(track_ids)
    ]
    master_bars = root.findall("MasterBars/MasterBar")
    total_bars = len(master_bars)

    bar_beat_counts = {}
    chord_slots = set()
    for m, mb in enumerate(master_bars):
        bar_refs = (mb.findtext("Bars") or "").split()
        for t, bid in enumerate(bar_refs[: len(track_ids)]):
            if bid == "-1" or bid not in bars_table:
                bar_beat_counts[(t, m)] = 0
                continue
            v_refs = (bars_table[bid].findtext("Voices") or "").split()
            if not v_refs or v_refs[0] == "-1" or v_refs[0] not in voices_table:
                bar_beat_counts[(t, m)] = 0
                continue
            beat_refs = (voices_table[v_refs[0]].findtext("Beats") or "").split()
            bar_beat_counts[(t, m)] = len(beat_refs)
            for slot, beat_id in enumerate(beat_refs):
                bnode = beats_table.get(beat_id)
                if bnode is not None and bnode.find("Chord") is not None:
                    chord_slots.add((t, m, slot))

    if system_rows is None:
        layout_text = (root.findtext("Score/ScoreSystemsLayout") or "").strip()
        system_rows = parse_system_rows(total_bars, layout_text)

    specs = [("Full score", list(range(len(track_ids))))]
    if include_parts and (len(track_ids) > 1 or include_single_part):
        specs.extend((name, [idx]) for idx, name in enumerate(track_names))

    files = {}
    for vid, (vname, vtracks) in enumerate(specs, 1):
        files[f"Content/ScoreViews/{vid}.gpsv"] = build_score_view(
            vname, vtracks, bar_beat_counts, chord_slots, system_rows, total_bars
        )
    files["Content/PartConfiguration"] = build_part_configuration([len(ts) for _, ts in specs])
    files["Content/LayoutConfiguration"] = build_layout_configuration(len(specs))
    return files


def rebuild_gp(src: Path, dst: Path, include_single_part: bool = False) -> int:
    with zipfile.ZipFile(src, "r") as zin:
        gpif = zin.read("Content/score.gpif")
        new_views = build_views_from_gpif(gpif, include_single_part=include_single_part)
        existing = {k: zin.read(k) for k in zin.namelist()}
    view_ids = sorted(
        int(Path(k).stem) for k in new_views if k.startswith("Content/ScoreViews/") and k.endswith(".gpsv")
    )
    sample_gpss = existing.get("Content/Stylesheets/scoreview2.gpss") or existing.get(
        "Content/Stylesheets/scoreview1.gpss"
    )
    for k in list(existing):
        if k.startswith("Content/ScoreViews/") and k.endswith(".gpsv"):
            del existing[k]
    existing.update(new_views)
    if sample_gpss is not None:
        for vid in view_ids:
            existing.setdefault(f"Content/Stylesheets/scoreview{vid}.gpss", sample_gpss)
    with zipfile.ZipFile(dst, "w") as zout:
        for k in sorted(existing):
            zout.writestr(zipfile.ZipInfo(k, (1980, 1, 1, 0, 0, 0)), existing[k], compress_type=zipfile.ZIP_DEFLATED)
    return len(view_ids)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("source", type=Path, help="input .gp file (read-only)")
    ap.add_argument("-o", "--output", type=Path, required=True, help="output .gp copy with rebuilt views")
    ap.add_argument("--single-part", action="store_true", help="also emit a dedicated part view for single-track scores")
    args = ap.parse_args()
    if args.source.resolve() == args.output.resolve():
        ap.error("refusing to overwrite source in-place; write to a new output path")
    n = rebuild_gp(args.source, args.output, include_single_part=args.single_part)
    print(f"Rebuilt {n} ScoreViews -> {args.output}")


if __name__ == "__main__":
    main()
