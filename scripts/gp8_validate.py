#!/usr/bin/env python3
"""Read-only GP8 delivery checks. Standard library, Python 3.9+."""
import argparse
import json
import math
import sys
import zipfile
import zlib
from collections import Counter, defaultdict
from fractions import Fraction as Q
from pathlib import Path
from xml.etree import ElementTree as ET
from xml.parsers import expat

if __package__:
    from . import gp8_layout as layout
    from .gp8_instruments import Instruments, check_diagram
else:
    import gp8_layout as layout
    from gp8_instruments import Instruments, check_diagram

# ZIP container version. The independent GPIF/GPVersion can be 8.x.
CONTAINER_VERSION = b"7.0"
CLOCK = 44100
UNITS = {1: .5, 2: 1, 3: 1.5, 4: 2, 5: 3}
DURATION = {"Long": 16, "DoubleWhole": 8, "Breve": 8, "Whole": 4,
            "Half": 2, "Quarter": 1, "Eighth": Q(1, 2), "16th": Q(1, 4),
            "32nd": Q(1, 8), "64th": Q(1, 16), "128th": Q(1, 32),
            "256th": Q(1, 64), "512th": Q(1, 128), "1024th": Q(1, 256)}


def text(node, path, default=""):
    return (node.findtext(path) or default).strip()


def number(s):
    n = float(s)
    if not math.isfinite(n):
        raise ValueError("non-finite number")
    return n


def raw_chords(xml, asset_paths=None, cdata_elements=None):
    """Preserve lexical distinctions in chords, asset paths and RSE element names."""
    p = expat.ParserCreate(namespace_separator="}")
    stack, values = [], defaultdict(list)
    active = False
    beat = asset = track = None

    def start(tag, attrs):
        nonlocal beat, asset, track
        stack.append(tag.rsplit("}", 1)[-1])
        if stack[-2:] == ["Tracks", "Track"]:
            track = attrs.get("id", "").strip()
        if stack[-2:] == ["Assets", "Asset"]:
            asset = attrs.get("id")
        if stack[-2:] == ["Beats", "Beat"]:
            beat = attrs.get("id")
        if stack[-3:] == ["Beats", "Beat", "Chord"]:
            values[beat].append([False, ""])

    def characters(data):
        if (active and cdata_elements is not None and data.strip()
                and stack[-4:] == ["InstrumentSet", "Elements", "Element", "Name"]):
            cdata_elements.add(track)
        if (asset_paths is not None and stack[-3:] == ["Assets", "Asset", "EmbeddedFilePath"]
                and data.strip()):
            asset_paths[asset] = active and asset_paths.get(asset, True)
        if stack[-3:] == ["Beats", "Beat", "Chord"] and data.strip():
            segment = values[beat][-1]
            segment[0] |= not active
            segment[1] += data

    def mark(on):
        nonlocal active
        active = on

    def reject(*args):
        raise ValueError("DTD is not supported in GPIF")

    p.StartDoctypeDeclHandler = reject
    p.StartElementHandler, p.EndElementHandler = start, lambda tag: stack.pop()
    p.StartCdataSectionHandler = lambda: mark(True)
    p.EndCdataSectionHandler = lambda: mark(False)
    p.CharacterDataHandler = characters
    p.Parse(xml, True)
    return values


def wire(blob):
    """Read one protobuf message, never guess whether bytes are nested."""
    i, out = 0, defaultdict(list)

    def varint():
        nonlocal i
        value = 0
        for shift in range(0, 70, 7):
            if i >= len(blob):
                break
            byte = blob[i]
            i += 1
            value |= (byte & 127) << shift
            if byte < 128:
                return value
        raise ValueError("invalid varint")

    while i < len(blob):
        key, kind = divmod(varint(), 8)
        if not key or kind not in (0, 1, 2, 5):
            raise ValueError("unknown wire type")
        if not kind:
            value = varint()
        else:
            size = varint() if kind == 2 else (8 if kind == 1 else 4)
            if i + size > len(blob):
                raise ValueError("truncated field")
            value = blob[i:i + size]
            i += size
        out[key].append(value)
    return out


def one(msg, key, default=0):
    return msg[key][0] if msg.get(key) else default


def descend(blob, *path):
    if not path:
        yield blob
    else:
        for child in wire(blob)[path[0]]:
            yield from descend(child, *path[1:])


def address(blob):
    ref = wire(blob)
    if any(len(ref[k]) > 1 or not isinstance(one(ref, k), int) for k in (1, 2, 3)):
        raise ValueError("invalid staff address")
    return tuple(one(ref, k) for k in (1, 2, 3))


def seat(blob):
    # Chord occurrence identity ignores the rendering mode.
    return address(blob)[:2]


def chord_keys(lane):
    for side in (11, 12):
        for item in descend(lane, side, 11, 9):
            if one(wire(item), 9) == 10:
                keys = list(descend(item, 1, 1))
                if len(keys) != 1:
                    raise ValueError("expected one type 10 object key")
                yield wire(keys[0])


def glyphs(view):
    """Keep the public two-dimensional staff identity used by chord audits."""
    for system in view[4]:
        for lane in wire(system)[13]:
            for ref in chord_keys(lane):
                if one(ref, 1) != b"10" or 5 not in ref:
                    raise ValueError("unsupported chord key")
                yield (*seat(one(ref, 2, b"")), one(ref, 3), one(wire(one(ref, 5)), 1))


def duration(node):
    length = Q(DURATION[text(node, "NoteValue")])
    for dot in node.findall("AugmentationDot"):
        n = int(dot.get("count", "1"))
        if not 0 <= n <= 8:
            raise ValueError("invalid dot count")
        length *= 2 - Q(1, 2**n)
    for kind in ("PrimaryTuplet", "SecondaryTuplet"):
        for ratio in node.findall(kind):
            a, b = int(ratio.get("den", "0")), int(ratio.get("num", "0"))
            if a <= 0 or b <= 0:
                raise ValueError("invalid tuplet")
            length *= Q(a, b)
    return length


def simple_order(bars):
    """Simple repetitions and numbered endings only. Never invent D.S. routes."""
    if any(b.find("Directions/Jump") is not None for b in bars):
        return None
    order, start, run, closed = [], None, 1, False
    for i, b in enumerate(bars):
        repeat = b.find("Repeat")
        if repeat is not None and repeat.get("start") == "true":
            if start is not None:
                return None
            start, run, closed = i, 1, False
        endings = text(b, "AlternateEndings").split()
        if not endings and closed:
            run, closed = 1, False
        if not endings or str(run) in endings:
            order.append(i)
        if repeat is not None and repeat.get("end") == "true":
            lo = start if start is not None else 0
            count = int(repeat.get("count", "2"))
            if not 2 <= count <= 64 or (closed and start is None):
                return None
            for run in range(2, count + 1):
                for j in range(lo, i + 1):
                    flags = text(bars[j], "AlternateEndings").split()
                    if not flags or str(run) in flags:
                        order.append(j)
            start, closed = None, True
    return order if start is None else None


class Audit:
    def __init__(self, path, opts):
        self.opts = opts
        self.results = {"file": path.name}
        self.issues = {}
        self.labels = Counter()
        self.used = defaultdict(Counter)
        self.attacks = 0

    def issue(self, code, message, level="ERROR"):
        group = self.issues.setdefault(code, {"level": level, "count": 0, "examples": []})
        group["count"] += 1
        if len(group["examples"]) < 3:
            group["examples"].append(message)

    def resolve(self, tag, key, where):
        obj = self.tables[tag].get(key)
        if obj is None:
            self.issue("BROKEN_REF", f"{where} → {tag} {key!r}")
        self.used[tag][key] += 1
        return obj

    def index(self):
        self.tables = {}
        for tag in ("Track", "Bar", "Voice", "Beat", "Note", "Rhythm"):
            table = self.tables[tag] = {}
            for node in self.g.findall(f"{tag}s/{tag}"):
                key = node.get("id", "").strip()
                if not key or key == "-1" or key in table:
                    self.issue("INVALID_ID", f"{tag} id={key!r}")
                    continue
                table[key] = node
        self.rhythms = {}
        for key, r in self.tables["Rhythm"].items():
            try:
                self.rhythms[key] = duration(r)
            except (KeyError, ValueError) as e:
                self.issue("RHYTHM", f"Rhythm {key} {e}")
        self.staves, self.staff_counts, self.boards = [], [], {}
        self.slots, self.first_note, self.unmapped = {}, {}, defaultdict(list)
        self.instruments = Instruments(self.issue, self.results["version"], self.results["revision"])
        ids = text(self.g, "MasterTrack/Tracks").split() or list(self.tables["Track"])
        if len(set(ids)) != len(ids) or set(ids) != set(self.tables["Track"]):
            self.issue("TRACK_ORDER", "MasterTrack must reference every track exactly once")
        for ti, key in enumerate(ids):
            track = self.resolve("Track", key, "MasterTrack")
            if track is None:
                self.staff_counts.append(0)
                continue
            if key in self.cdata_elements and text(track, "AudioEngineState") == "RSE":
                self.issue("RSE_ELEMENT_CDATA", f"T{ti+1} write Element/Name as plain text for GP8")
            self.instruments.add(ti, track)
            staves = track.findall("Staves/Staff") or [track]
            self.staff_counts.append(len(staves))
            for si, staff in enumerate(staves):
                board = self.boards[ti, si] = layout.fretboard(staff)
                self.instruments.info[-1]["tuning"].append(board[0])
                items = 'Properties/Property[@name="DiagramCollection"]/Items/Item'
                palette = {}
                for item in staff.findall(items) or track.findall(items):
                    cid = item.get("id", "")
                    if not cid or cid in palette:
                        self.issue("DIAGRAM_ID", f"T{ti+1} S{si+1} id={cid!r}")
                    check_diagram(item.find("Diagram"), board, f"T{ti+1} S{si+1} diagram {cid}", self.issue)
                    palette[cid] = item
                self.staves.append((ti, si, palette))
        self.results["tracks"] = self.instruments.info
        if not self.staves:
            self.issue("NO_TRACKS", "No readable track/staff")

    def labels_at(self, b, staff, bar, voice, slot, where):
        ti, si, palette = staff
        for node in b.findall("Chord"):
            cid = (node.text or "").strip()
            self.labels[(ti, si, bar, slot)] += 1
            self.voices[voice + 1] += 1
            if voice != 0:
                self.issue("CHORD_VOICE", where)
            if b.find("GraceNotes") is not None:
                self.issue("GRACE_CHORD", where)
            if cid not in palette:
                self.issue("DIAGRAM_REF", f"{where} id={cid!r}")
                continue
            item = palette[cid]
            self.names.add(item.get("name", ""))
            if not item.get("name", "").strip() or item.find("Diagram") is None:
                self.issue("DIAGRAM_EMPTY", where)
            if any(n.get("value") in ("false", "0") for n in item.findall('Diagram/Property[@name="ShowName"]')):
                self.issue("NAME_HIDDEN", where)

    def read_voice(self, v, staff, i, vi, where, meter):
        refs = text(v, "Beats").split()
        length = Q(0)
        pos = staff[:2]
        if vi == 0:
            self.slots[(*pos, i)] = len(refs)
        for slot, key in enumerate(refs):
            if key == "-1":
                continue
            loc = f"{where} beat#{slot+1}"
            beat = self.resolve("Beat", key, loc)
            if beat is None:
                continue
            self.labels_at(beat, staff, i, vi, slot, loc)
            self.instruments.beat((*pos, vi), beat, loc)
            comp = (staff[:2] == (self.opts.comping_track, 0)
                    and vi+1 == self.opts.comping_voice and beat.find("GraceNotes") is None
                    and beat.find("Slashed") is None)
            attacked = False
            for note in text(beat, "Notes").split():
                if note == "-1":
                    continue
                item = self.resolve("Note", note, loc)
                if item is None:
                    continue
                self.first_note.setdefault(pos, loc)
                self.instruments.note((*pos, vi), item, self.boards[pos], loc)
                problem = layout.tab_error(item, self.boards[pos])
                if problem:
                    self.unmapped[pos].append(f"{loc} Note {note} {problem}")
                if (comp and item.find('Tie[@destination="true"]') is None
                        and item.find('Properties/Property[@name="Muted"]') is None
                        and item.find('Properties/Property[@name="Fret"]') is not None):
                    attacked = True
            self.attacks += int(attacked)
            r = beat.find("Rhythm")
            rid = r.get("ref") if r is not None else None
            if rid not in self.rhythms:
                self.issue("RHYTHM_REF", f"{loc} ref={rid!r}")
            elif beat.find("GraceNotes") is None:
                d = self.rhythms[rid]
                if len(refs) == 1 and not text(beat, "Notes") and d == 4:
                    d = meter  # A whole-measure rest adopts the meter.
                length += d
        return length

    def measures(self):
        self.names, self.voices, self.lengths = set(), Counter(), []
        checks = 0
        signature = ""
        for i, master in enumerate(self.bars):
            signature = text(master, "Time", signature)
            meter = 4 * Q(signature)
            if meter <= 0:
                raise ValueError(f"bad meter at m{i+1}")
            pickup = (i == 0 and self.g.find("MasterTrack/Anacrusis") is not None
                      or master.find("Anacrusis") is not None)
            free = master.find("FreeTime") is not None
            parts = text(master, "Bars").split()
            if len(parts) != len(self.staves):
                self.issue("STAFF_COUNT", f"m{i+1} expected {len(self.staves)}, found {len(parts)}")
            totals = []
            for staff, key in zip(self.staves, parts):
                loc = f"m{i+1} T{staff[0]+1} S{staff[1]+1}"
                if key == "-1":
                    continue
                bar = self.resolve("Bar", key, loc)
                if bar is None:
                    continue
                if bar.find("Voices") is None:
                    self.issue("NO_VOICES", loc)
                for vi, vid in enumerate(text(bar, "Voices").split()):
                    if vid == "-1":
                        continue
                    where = f"{loc} V{vi+1}"
                    voice = self.resolve("Voice", vid, where)
                    if voice is None:
                        continue
                    total = self.read_voice(voice, staff, i, vi, where, meter)
                    totals.append((where, total))
                    checks += 1
            used = max((d for _, d in totals), default=meter) if pickup or free else meter
            if pickup and not free and used > meter:
                self.issue("PICKUP", f"m{i+1} {used} > {meter}")
            for where, d in totals:
                if d <= 0 or (not free and d != used):
                    self.issue("DURATION", f"{where} {d} vs {used} quarter notes")
            self.lengths.append(used or meter)
        self.instruments.finish()
        shared = {}
        for kind in ("Bar", "Voice", "Beat", "Note"):
            shared[kind] = sum(n > 1 for n in self.used[kind].values())
            if self.opts.independent and shared[kind]:
                self.issue("SHARED_ID", f"{kind} {shared[kind]} reused definitions")
        for key, entries in self.lexical.items():
            if len(entries) != 1:
                self.issue("CHORD_COUNT", f"Beat {key} has {len(entries)} chord tags")
            if not self.used["Beat"][key]:
                self.issue("ORPHAN_CHORD", f"Beat {key}")
            if any(plain or not content.strip() for plain, content in entries):
                self.issue("CHORD_CDATA", f"Beat {key} needs CDATA")
        if self.opts.expect_bars is not None and len(self.bars) != self.opts.expect_bars:
            self.issue("BAR_TOTAL", f"{len(self.bars)} vs {self.opts.expect_bars}")
        if self.opts.expect_attacks is not None and self.attacks != self.opts.expect_attacks:
            self.issue("ATTACK_TOTAL", f"{self.attacks} vs {self.opts.expect_attacks}")
        self.results.update(comping_attacks=self.attacks, comping_track=self.opts.comping_track,
                            comping_voice=self.opts.comping_voice)
        count = sum(self.labels.values())
        if self.opts.expect_chords is not None and count != self.opts.expect_chords:
            self.issue("LABEL_TOTAL", f"{count} vs {self.opts.expect_chords}")
        self.results.update(bars=len(self.bars), staff_count=len(self.staves), voices_checked=checks,
                            shared_ids=shared, chord_refs=count, chord_definitions=len(self.lexical),
                            labels_by_voice=dict(self.voices), chord_names=len(self.names))

    def check_tab(self, name, rows):
        for t, s in sorted({(t, s) for t, s, n in rows if n == 1}):
            pos = t, s
            if (name, pos) in self.tab_checked or pos not in self.first_note:
                continue
            self.tab_checked.add((name, pos))
            if not self.boards[pos][0]:
                self.issue("TAB_WITHOUT_TUNING", f"{name} {self.first_note[pos]}")
            for problem in self.unmapped[pos]:
                self.issue("TAB_NOTE_UNMAPPED", f"{name} {problem}")

    def check_address(self, obj, field, name, where, expected=None):
        if len(obj[field]) != 1:
            self.issue("GPSV_SEAT_INVALID", f"{name} {where} expected one address")
        row = address(one(obj, field, b""))
        t, s, n = row
        if (t, s) not in self.boards or n not in range(4):
            self.issue("GPSV_SEAT_INVALID", f"{name} {where} {row}")
        elif expected is not None and row != expected:
            self.issue("GPSV_NOTATION_MISMATCH", f"{name} {where} {row} expected {expected}")
        return row

    def check_block(self, name, row, m, raw):
        block = wire(raw)
        slots = self.slots.get((*row[:2], m), 0)
        if len(block[13]) != slots:
            self.issue("GPSV_SLOT_INVALID", f"{name} {row} m{m+1} slots {len(block[13])} vs {slots}")
        for i, node in enumerate([raw] + block[13], -1):
            where = f"m{m+1}" + (f" beat#{i+1}" if i >= 0 else "")
            keys = list(descend(node, 1, 1))
            if len(keys) != 1:
                self.issue("GPSV_SEAT_INVALID", f"{name} {where} expected one object key")
            for key in keys:
                obj = wire(key)
                self.check_address(obj, 2, name, where, row)
                if one(obj, 3) != m:
                    self.issue("GPSV_BAR_INVALID", f"{name} {where} points to bar {one(obj, 3)}")
                if (i < 0 and obj.get(5)) or (i >= 0 and (len(obj[5]) != 1 or
                                                       one(wire(one(obj, 5)), 1) != i)):
                    self.issue("GPSV_SLOT_INVALID", f"{name} {row} {where}")

    def check_system(self, name, raw, rows, cursor, actual):
        system = wire(raw)
        start, count = one(system, 10), one(system, 11)
        where = f"system m{start+1}"
        if start != cursor or count <= 0 or start + count > len(self.bars):
            self.issue("GPSV_SYSTEM_RANGE", f"{name} {where} start/count={start}/{count} expected {cursor}")
        refs = list(descend(raw, 1, 1))
        if len(refs) != 2:
            self.issue("GPSV_SYSTEM_RANGE", f"{name} {where} expected two endpoints")
        for ref, target, number in zip(refs, (rows[0], rows[-1]), (start, count)):
            obj = wire(ref)
            row = self.check_address(obj, 2, name, where)
            if row != target or one(obj, 3) != number:
                self.issue("GPSV_SYSTEM_RANGE", f"{name} {where} endpoint {row} expected {target}")
        lanes = system[13]
        # GP8 prefixes the staff lanes with a system-wide lane. Its empty
        # address is also how protobuf encodes the first standard staff.
        global_lane = bool(lanes and not one(wire(lanes[0]), 9, b"") and len(lanes) > len(rows))
        visible = []
        for i, lane in enumerate(lanes):
            row = self.check_address(wire(lane), 9, name, where)
            is_global = i == 0 and global_lane
            if not is_global:
                visible.append(row)
            for obj in chord_keys(lane):
                target = self.check_address(obj, 2, name, where + " chord", row)
                first = next((r for r in rows if r[:2] == target[:2]), None)
                if is_global or target != first:
                    self.issue("GPSV_NOTATION_MISMATCH", f"{name} {where} chord on {target}")
                m = one(obj, 3)
                slot = one(wire(one(obj, 5, b"")), 1)
                if (one(obj, 1) != b"10" or len(obj[5]) != 1 or not start <= m < start + count
                        or slot >= self.slots.get((*target[:2], m), 0)):
                    self.issue("GPSV_SLOT_INVALID", f"{name} {where} chord bar={m} slot={slot}")
                actual[(*target[:2], m, slot)] += 1
        if visible != rows:
            self.issue("GPSV_NOTATION_MISMATCH", f"{name} {where} lanes={visible} expected {rows}")
        self.check_tab(name, visible)
        return start + count

    def check_view(self, name, view, expected, tracks):
        # GP8 can save a title stub, sometimes with stale staff metadata but no systems.
        if not view[4]:
            if not view.get(2) or view[3] or any(wire(s).get(2) for s in view[5]):
                self.issue("GPSV_SYSTEM_RANGE", f"{name} missing systems")
            return
        rows = [self.check_address(wire(staff), 1, name, "staff") for staff in view[5]]
        if not rows:
            self.issue("GPSV_SEAT_INVALID", f"{name} no staff mapping")
            return
        if (len(rows) != len(set(rows)) or (expected is not None and expected != rows)
                or list(dict.fromkeys(t for t, s, n in rows)) != tracks):
            self.issue("GPSV_NOTATION_MISMATCH", f"{name} rows={rows} expected {expected or tracks}")
        self.check_tab(name, rows)
        for row, staff in zip(rows, view[5]):
            blocks = wire(staff)[2]
            if len(blocks) != len(self.bars):
                self.issue("GPSV_BAR_INVALID", f"{name} {row} has {len(blocks)} bar blocks")
            for m, raw in enumerate(blocks):
                self.check_block(name, row, m, raw)
        if len(view[3]) != len(self.bars):
            self.issue("GPSV_BAR_INVALID", f"{name} expected {len(self.bars)} bars")
        for m, raw in enumerate(view[3]):
            bar = wire(raw)
            if (one(bar, 1), one(bar, 2)) != (m, m + 1):
                self.issue("GPSV_BAR_INVALID", f"{name} master bar {m}")
        cursor, actual = 0, Counter()
        for system in view[4]:
            cursor = self.check_system(name, system, expected or rows, cursor, actual)
        if cursor != len(self.bars):
            self.issue("GPSV_SYSTEM_RANGE", f"{name} ends at {cursor}, expected {len(self.bars)}")
        seats = {row[:2] for row in (expected or rows)}
        wanted = Counter({k: n for k, n in self.labels.items() if k[:2] in seats})
        for diff, code in ((wanted - actual, "GPSV_MISSING"), (actual - wanted, "GPSV_EXTRA")):
            for ti, si, bi, slot in diff.elements():
                self.issue(code, f"{name} T{ti+1} S{si+1} m{bi+1} beat#{slot+1}")
        self.results["gpsv_labels"][name] = sum(actual.values())
        self.results["gpsv_rows"][name] = rows

    def views(self, z):
        self.results.update(gpsv_labels={}, gpsv_rows={})
        self.tab_checked = set()
        names = {f.filename: f.file_size for f in z.infolist()}
        ntracks = len(self.staff_counts)
        try:
            ids = layout.view_ids(self.g, names)
        except ValueError as e:
            self.issue("GPSV_ID_INVALID", str(e))
            ids = [Path(k).stem for k in names if k.endswith(".gpsv")]
        try:
            layout.check_styles(names, ids)
        except ValueError as e:
            self.issue("GPSV_STYLE_INVALID", str(e))
        parts = None
        try:
            if layout.PART in names:
                parts = layout.read_parts(z.read(layout.PART))
                self.results["part_configuration"] = parts._asdict()
                groups = layout.check_parts(parts, ids, ntracks)
            elif ids:
                self.issue("PART_CONFIG_MISSING", "GP8 views require Content/PartConfiguration")
                groups = layout.view_tracks(len(ids), ntracks)
            else:
                return  # Legacy GPIF, no view information.
        except ValueError as e:
            self.issue("PART_CONFIG_INVALID", str(e))
            return
        try:
            shown = layout.visibility(z.read(layout.LAYOUT) if layout.LAYOUT in names else None, groups)
        except ValueError as e:
            self.issue("LAYOUT_CONFIG_INVALID", str(e))
            shown = layout.visibility(None, groups)
        except NotImplementedError as e:
            self.issue("LAYOUT_CONFIG_UNKNOWN", str(e), "WARN")
            shown = layout.visibility(None, groups)
        for i, group in enumerate(groups):
            visible = [t for t, show in zip(group, shown[i]) if show]
            name = f"{ids[i]}.gpsv" if ids else f"PartConfiguration[{i}]"
            expected = None
            if parts:
                masks = parts.masks[i]
                rows = layout.visible_rows(group, masks, self.staff_counts)
                self.check_tab(name, rows)
                if any(m & ~15 for m in masks) or parts.settings[i] not in (0, 1, 255):
                    self.issue("PART_CONFIG_UNKNOWN", f"{name} masks={masks} setting={parts.settings[i]}", "WARN")
                else:
                    expected = [row for row in rows if row[0] in visible]
            if ids:
                try:
                    view = wire(z.read("Content/ScoreViews/" + name))
                    self.check_view(name, view, expected, visible)
                except (TypeError, ValueError, IndexError, KeyError) as e:
                    self.issue("GPSV_UNKNOWN", f"{name} {e}", "WARN")

    def tempo(self, autos):
        changes = defaultdict(list)
        for entry in autos:
            if text(entry, "Type") != "Tempo":
                continue
            bar = int(text(entry, "Bar", "0"))
            pos = number(text(entry, "Position", "0"))
            fields = text(entry, "Value").split()
            unit = int(fields[1]) if len(fields) > 1 else 2
            if not fields or unit not in UNITS or not (0 <= bar < len(self.bars) and 0 <= pos <= 1):
                self.issue("TEMPO", f"m{bar+1} {fields}")
                continue
            qpm = number(fields[0]) * UNITS[unit]
            if qpm <= 0:
                self.issue("TEMPO", f"m{bar+1} {qpm}")
                continue
            changes[bar].append((pos, qpm))
        self.qpm = []
        current = None
        order = simple_order(self.bars)
        seconds = 0.0
        sequence = order if order is not None else list(range(len(self.bars)))
        for i in sequence:
            last = 0.0
            for pos, next_tempo in sorted(changes[i], key=lambda e: e[0]) + [(1, None)]:
                if pos > last:
                    if current is None:
                        self.issue("TEMPO_UNKNOWN", "Assuming 120 quarter notes/min before first tempo", "WARN")
                        current = 120.0
                    seconds += float(self.lengths[i]) * (pos-last) * 60 / current
                if next_tempo is not None:
                    current = next_tempo
                last = pos
        current = None
        for i in range(len(self.bars)):
            for pos, bpm in sorted(changes[i], key=lambda e: e[0]):
                if pos == 0:
                    current = bpm
            self.qpm.append(current)
            if changes[i]:
                current = max(enumerate(changes[i]), key=lambda p: (p[1][0], p[0]))[1][1]
        self.results.update(estimated_seconds=round(seconds, 3), initial_qpm=self.qpm[0],
                            estimated_bars=len(sequence), duration_basis="written" if order is None else "simple_playback")
        if self.opts.audio_seconds and order is not None and seconds > 0:
            ratio = self.opts.audio_seconds / seconds
            self.results["audio_to_notated"] = round(ratio, 4)
            if .45 < ratio < .55 or 1.8 < ratio < 2.2:
                self.issue("HALF_DOUBLE", f"audio / estimate = {ratio:.3f}, check beat unit", "WARN")

    def backing(self, z):
        backing = self.g.find("BackingTrack")
        if backing is None:
            self.issue("NO_BACKING", "No BackingTrack for SyncPoint", "WARN")
            return 0
        if text(backing, "Source") == "Local":
            key = text(backing, "AssetId")
            items = [a for a in self.g.findall("Assets/Asset") if a.get("id") == key]
            path = text(items[0], "EmbeddedFilePath") if len(items) == 1 else ""
            if not path or path not in z.namelist() or z.getinfo(path).file_size == 0:
                self.issue("AUDIO_ASSET", f"Missing local audio asset id={key}")
            else:
                self.results["embedded_bytes"] = z.getinfo(path).file_size
                if not self.asset_paths.get(key, False):
                    self.issue("AUDIO_PATH_CDATA", f"Asset {key} EmbeddedFilePath needs CDATA in GP8")
        return int(text(backing, "FramePadding", "0"))

    def sync(self, autos, z):
        points = [a for a in autos if text(a, "Type") == "SyncPoint"]
        self.results["sync_points"] = len(points)
        if not points and not self.opts.linear:
            if self.g.find("BackingTrack") is not None:
                self.backing(z)
            return
        jumps = any(b.find(tag) is not None for b in self.bars
                    for tag in ("Repeat", "AlternateEndings", "Directions/Jump"))
        if jumps:
            self.issue("SYNC_REPEAT", "Expand repeats, endings and jumps before linear audio sync")
        if not points:
            self.issue("SYNC_EMPTY", "Expected one SyncPoint per bar")
            return
        padding = self.backing(z)
        cumulative = [0.0]
        for length in self.lengths:
            cumulative.append(cumulative[-1] + float(length))
        seen, tempos, starts, prev, previous_pos = {}, [], set(), None, None
        for i, a in enumerate(points):
            try:
                bar = int(text(a, "Bar"))
                pos = number(text(a, "Position", "0"))
                frame = int(text(a, "Value/FrameOffset"))
                bpm = number(text(a, "Value/ModifiedTempo"))
                original = number(text(a, "Value/OriginalTempo"))
                index = int(text(a, "Value/BarIndex"))
                occurrence = text(a, "Value/BarOccurrence")
                if not occurrence:
                    self.issue("SYNC_FIELD", f"#{i+1} missing BarOccurrence")
                    occurrence = text(a, "Value/BarOccurence", "0")
                occurrence = int(occurrence)
            except ValueError as e:
                self.issue("SYNC_INVALID", f"#{i+1} {e}")
                continue
            where = f"#{i+1} m{bar+1}"
            if not (0 <= bar < len(self.bars) and 0 <= pos <= 1):
                self.issue("SYNC_RANGE", f"{where} pos={pos}")
                continue
            if index != bar:
                self.issue("SYNC_INDEX", f"{where} BarIndex={index}")
            if occurrence != 0:
                self.issue("SYNC_OCCURRENCE", f"{where} BarOccurrence={occurrence}")
            for key, n in (("Modified", bpm), ("Original", original)):
                if n <= 0 or not self.opts.min_bpm <= n <= self.opts.max_bpm:
                    self.issue("SYNC_BPM", f"{where} {key}Tempo={n:.4f}")
            if self.opts.linear and i == 0 and bar == 0 and pos == 0 and frame != 0:
                self.issue("SYNC_ORIGIN", "Start FrameOffset at 0 and encode the lead-in in FramePadding")
            if pos == 0:
                starts.add(bar)
                if self.qpm[bar] and abs(original-self.qpm[bar]) > .1:
                    self.issue("ORIGINAL_TEMPO", f"{where} {original} vs {self.qpm[bar]}", "WARN")
            elif self.opts.linear:
                self.issue("SYNC_POSITION", f"{where} Position={pos}")
            subbar = bar in seen and prev and bar == prev[0] and pos > previous_pos and not occurrence
            if subbar and not self.opts.linear and not jumps:
                self.issue("SYNC_SUBBAR", f"{where} repeated Bar with increasing Position={pos}", "WARN")
            elif bar in seen:
                dt = (frame-seen[bar])/CLOCK
                detail = f"if mistaken for one bar: {60*float(self.lengths[bar])/dt:.2f} BPM" if dt > 0 else ""
                self.issue("SYNC_DUP_BAR", f"{where} {dt:.3f}s apart {detail}")
            seen[bar] = frame
            time = cumulative[bar] + pos*float(self.lengths[bar])
            if prev is not None:
                bi, old_frame, old_time, old_bpm = prev
                if bar < bi or (bar == bi and (not subbar or self.opts.linear or jumps)):
                    self.issue("SYNC_ORDER", f"{where} after m{bi+1}")
                if frame <= old_frame:
                    self.issue("FRAME_ORDER", f"{where} {frame} after {old_frame}")
                elif not jumps and time > old_time:
                    inferred = (time-old_time)*60*CLOCK/(frame-old_frame)
                    if not self.opts.min_bpm <= inferred <= self.opts.max_bpm:
                        self.issue("FRAME_BPM", f"m{bi+1}→{bar+1} {inferred:.2f}")
                    if abs(inferred-old_bpm) > max(.1, .005*old_bpm):
                        self.issue("FRAME_TEMPO", f"m{bi+1} calculated {inferred:.3f} vs {old_bpm}", "WARN")
            else:
                self.results["first_sync_s"] = round((frame-padding)/CLOCK, 4)
            previous_pos = pos
            prev = bar, frame, time, bpm
            tempos.append(bpm)
        if self.opts.linear and len(starts) != len(self.bars):
            self.issue("SYNC_GAPS", f"{len(starts)} of {len(self.bars)} bar starts")
        if tempos:
            self.results.update(bar_starts=len(starts), modified_bpm=[round(min(tempos), 3), round(max(tempos), 3)],
                                last_sync_s=round((prev[1]-padding)/CLOCK, 4))
            if prev[3] > 0 and not any(k in self.issues for k in ("SYNC_ORDER","SYNC_REPEAT","FRAME_ORDER")):
                self.results["projected_end_s"] = round((prev[1]-padding)/CLOCK +
                                                        (cumulative[-1]-prev[2])*60/prev[3], 3)

    def run(self, path):
        try:
            with zipfile.ZipFile(path) as z:
                if len(z.namelist()) != len(set(z.namelist())):
                    self.issue("ZIP_DUP", "Duplicate archive members")
                if z.testzip() is not None:
                    raise ValueError("ZIP CRC failed")
                if "VERSION" not in z.namelist() or z.read("VERSION") != CONTAINER_VERSION:
                    self.issue("ZIP_VERSION", "GP8 requires the three bytes 7.0 in the root VERSION entry")
                xml = z.read(layout.SCORE)
                self.asset_paths = {}
                self.cdata_elements = set()
                self.lexical = raw_chords(xml, self.asset_paths, self.cdata_elements)
                self.g = ET.fromstring(xml)
                for node in self.g.iter():
                    node.tag = node.tag.rsplit("}", 1)[-1]
                self.bars = self.g.findall("MasterBars/MasterBar")
                if self.g.tag != "GPIF" or not self.bars:
                    raise ValueError("Expected GPIF with MasterBars")
                self.results["version"] = text(self.g, "GPVersion", "?")
                self.results["revision"] = text(self.g, "GPRevision", "?")
                self.index()
                self.measures()
                self.views(z)
                autos = self.g.findall("MasterTrack/Automations/Automation")
                self.tempo(autos)
                self.sync(autos, z)
        except (OSError, KeyError, ValueError, TypeError, IndexError, ArithmeticError,
                zipfile.BadZipFile, RuntimeError, expat.ExpatError, ET.ParseError, zlib.error) as e:
            self.issue("INVALID_INPUT", f"{type(e).__name__} {e}")
        fail = any(v["level"] == "ERROR" or self.opts.strict for v in self.issues.values())
        self.results.update(status="FAIL" if fail else "WARN" if self.issues else "PASS", issues=self.issues)
        return self.results


def report(r):
    print(f"[{r['status']}] {r['file']}")
    if "bars" in r:
        print(f"  bars={r['bars']} voices={r['voices_checked']} chords={r['chord_refs']} "
              f"by_voice={r['labels_by_voice']} views={r.get('gpsv_labels', {})}")
    if r.get("comping_attacks"):
        print(f"  track[{r['comping_track']}] voice {r['comping_voice']} attacks={r['comping_attacks']}")
    if "estimated_seconds" in r:
        print(f"  {r['duration_basis']} {r['estimated_bars']} bars ≈ {r['estimated_seconds']} s "
              f"start={r['initial_qpm']} QPM sync={r.get('sync_points', 0)}")
    if "modified_bpm" in r:
        print(f"  starts={r['bar_starts']} modified={r['modified_bpm']} BPM "
              f"first/last={r['first_sync_s']}/{r['last_sync_s']} s "
              f"projected_end={r.get('projected_end_s','?')} s")
    for code, group in r["issues"].items():
        print(f"  {group['level']} {code} ×{group['count']}  " + " | ".join(group["examples"]))


def parser():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("files", type=Path, nargs="+")
    ap.add_argument("--json", action="store_true", help="emit a JSON array")
    ap.add_argument("--strict", action="store_true", help="fail on warnings too")
    ap.add_argument("--linear", action="store_true", help="require a sync point at every bar start")
    ap.add_argument("--independent", action="store_true", help="reject shared object references after unfolding")
    ap.add_argument("--expect-bars", type=int, help="require N written bars")
    ap.add_argument("--expect-attacks", type=int, help="require N accompaniment attacks")
    ap.add_argument("--comping-track", type=int, default=0, help="zero-based track, first staff")
    ap.add_argument("--comping-voice", type=int, choices=range(1,5), default=2)
    ap.add_argument("--expect-chords", type=int, metavar="N", help="require N printed chord occurrences")
    ap.add_argument("--audio-seconds", type=float, help="compare audible span against estimated seconds")
    ap.add_argument("--min-bpm", type=float, default=30)
    ap.add_argument("--max-bpm", type=float, default=300)
    return ap


def main():
    ap = parser()
    args = ap.parse_args()
    if min(args.comping_track, args.expect_chords or 0, args.expect_bars or 0, args.expect_attacks or 0) < 0:
        ap.error("negative track/count")
    if not (0 < args.min_bpm < args.max_bpm < math.inf):
        ap.error("invalid BPM limits")
    if args.audio_seconds is not None and not 0 < args.audio_seconds < math.inf:
        ap.error("expected a positive audio duration")
    results = [Audit(p, args).run(p) for p in args.files]
    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=2, allow_nan=False))
    else:
        for r in results:
            report(r)
    return int(any(r["status"] == "FAIL" for r in results))


if __name__ == "__main__":
    sys.exit(main())
