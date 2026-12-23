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


def raw_chords(xml):
    """ElementTree loses CDATA boundaries. Use lexical events for Beat/Chord."""
    p = expat.ParserCreate(namespace_separator="}")
    stack, values = [], defaultdict(list)
    active = False
    beat = None

    def start(tag, attrs):
        nonlocal beat
        stack.append(tag.rsplit("}", 1)[-1])
        if stack[-2:] == ["Beats", "Beat"]:
            beat = attrs.get("id")
        if stack[-3:] == ["Beats", "Beat", "Chord"]:
            values[beat].append([False, ""])

    def characters(data):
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
    return msg.get(key, [default])[0]


def descend(blob, *path):
    if not path:
        yield blob
    else:
        for child in wire(blob)[path[0]]:
            yield from descend(child, *path[1:])


def seat(blob):
    ref = wire(blob)
    return one(ref, 1), one(ref, 2)


def glyphs(view):
    # GP8 type 10 uses a zero-based track/staff, master bar, beat slot address.
    for system in view[4]:
        for lane in wire(system)[13]:
            for side in (11, 12):
                for item in descend(lane, side, 11, 9):
                    if one(wire(item), 9) != 10:
                        continue
                    for key in descend(item, 1, 1):
                        ref = wire(key)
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
        self.staves = []
        ids = text(self.g, "MasterTrack/Tracks").split() or list(self.tables["Track"])
        for ti, key in enumerate(ids):
            track = self.resolve("Track", key, "MasterTrack")
            if track is None:
                continue
            for si, staff in enumerate(track.findall("Staves/Staff") or [track]):
                items = 'Properties/Property[@name="DiagramCollection"]/Items/Item'
                palette = {}
                for item in staff.findall(items) or track.findall(items):
                    cid = item.get("id", "")
                    if not cid or cid in palette:
                        self.issue("DIAGRAM_ID", f"T{ti+1} S{si+1} id={cid!r}")
                    palette[cid] = item
                self.staves.append((ti, si, palette))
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
                self.issue("GRACE_CHORD", where, "WARN")
            if cid not in palette:
                self.issue("DIAGRAM_REF", f"{where} id={cid!r}")
                continue
            item = palette[cid]
            self.names.add(item.get("name", ""))
            if not item.get("name", "").strip() or item.find("Diagram") is None:
                self.issue("DIAGRAM_EMPTY", where)
            if item.find('Diagram/Property[@name="ShowName"][@value="false"]') is not None:
                self.issue("NAME_HIDDEN", where)

    def read_voice(self, v, staff, i, vi, where, meter):
        refs = text(v, "Beats").split()
        length = Q(0)
        for slot, key in enumerate(refs):
            loc = f"{where} beat#{slot+1}"
            beat = self.resolve("Beat", key, loc)
            if beat is None:
                continue
            self.labels_at(beat, staff, i, vi, slot, loc)
            comp = (staff[:2] == (self.opts.comping_track, 0)
                    and vi+1 == self.opts.comping_voice and beat.find("GraceNotes") is None
                    and beat.find("Slashed") is None)
            attacked = False
            for note in text(beat, "Notes").split():
                item = self.resolve("Note", note, loc)
                if (comp and item is not None and item.find('Tie[@destination="true"]') is None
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

    def views(self, z):
        checked, found, matches, diffs = set(), {}, set(), []
        for name in z.namelist():
            if not name.endswith(".gpsv"):
                continue
            try:
                view = wire(z.read(name))
                if not view[4]:  # GP also writes name-only view stubs.
                    continue
                seats = {seat(one(wire(staff), 1, b"")) for staff in view[5]}
                if not seats:
                    raise ValueError("no staff mapping")
                actual = Counter(glyphs(view))
                checked |= seats
                expected = Counter({k: n for k, n in self.labels.items() if k[:2] in seats})
                found[Path(name).name] = sum(actual.values())
                missing, extra = expected - actual, actual - expected
                matches |= seats - {key[:2] for key in (*missing, *extra)}
                diffs.extend([(name, missing, "GPSV_MISSING"), (name, extra, "GPSV_EXTRA")])
            except (TypeError, ValueError, IndexError) as e:
                self.issue("GPSV_UNKNOWN", f"{name} {e}", "WARN")
        for name, diff, code in diffs:
            for ti, si, bi, slot in diff.elements():
                loc = f"{name} T{ti+1} S{si+1} m{bi+1} beat#{slot+1}"
                if (ti, si) in matches:
                    self.issue("GPSV_INCONSISTENT", loc, "WARN")
                else:
                    self.issue(code, loc)
        for ti, si in {key[:2] for key in self.labels} - checked:
            self.issue("GPSV_UNCHECKED", f"T{ti+1} S{si+1} no populated score view", "WARN")
        self.results["gpsv_labels"] = found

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
                xml = z.read("Content/score.gpif")
                self.lexical = raw_chords(xml)
                self.g = ET.fromstring(xml)
                for node in self.g.iter():
                    node.tag = node.tag.rsplit("}", 1)[-1]
                self.bars = self.g.findall("MasterBars/MasterBar")
                if self.g.tag != "GPIF" or not self.bars:
                    raise ValueError("Expected GPIF with MasterBars")
                self.results["version"] = text(self.g, "GPVersion", "?")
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
              f"by_voice={r['labels_by_voice']} views={r['gpsv_labels']}")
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


def main():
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
