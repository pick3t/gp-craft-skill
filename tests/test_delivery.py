"""All fixtures are generated locally. Real user files and the system trash are never used."""
import argparse
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import sys
import tempfile
import shutil
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

import math
import struct
import wave
from collections import Counter

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
import audition_check as aud
import finalize as fin
import gp8_validate as gp
import gpsv_views as gv


class Delivery(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)/'job'
        self.root.mkdir()
        self.work = self.root/'proof'
        self.work.mkdir()
        (self.work/'a').write_text('input')
        self.keep = {'song.gp': 'delivery'}
        self.args = argparse.Namespace(manifest=self.root.parent/'ledger.json',
                                       record=['proof','proof/a'],apply=False)
        fake = patch.object(fin, 'deliverables', return_value=(self.root,self.keep))
        fake.start()
        self.addCleanup(fake.stop)
        self.run_action()
        self.args.record = None

    def run_action(self):
        with redirect_stdout(io.StringIO()):
            fin.run(self.args)

    def test_unlisted_files_never_moved(self):
        (self.root/'private').write_text('untouched')
        with patch('subprocess.run') as run, patch('shutil.which',return_value='gio'):
            self.run_action()
            run.assert_not_called()
            self.args.apply = True
            self.run_action()
            run.assert_called_once_with(['gio','trash','--',str(self.work)],check=True)

    def test_unlisted_descendant(self):
        (self.work/'unknown').touch()
        with self.assertRaises(ValueError):
            self.run_action()

    def test_changed_intermediate(self):
        (self.work/'a').write_text('edited')
        with self.assertRaises(ValueError):
            self.run_action()

    def test_changed_delivery(self):
        self.keep['song.gp']='new'
        with self.assertRaises(ValueError):
            self.run_action()

    def test_path_guards(self):
        (self.root/'link').symlink_to(self.work)
        for path in ('link/a','../other','/tmp/example','','.','song.gp','proof/../a'):
            with self.assertRaises(ValueError):
                fin.inventory(self.root,[path],self.keep)

    def test_album_assets_protected(self):
        (self.root / "_album_shared").mkdir()
        for path in ("_album_shared", "proof/_album_shared/a"):
            with self.assertRaisesRegex(ValueError, "shared album"):
                fin.inventory(self.root, [path], self.keep)

    def test_missing_manifest(self):
        self.args.manifest=self.root.parent/'missing'
        with self.assertRaises(FileNotFoundError):
            self.run_action()

    def test_no_delete_fallback(self):
        self.args.apply=True
        with patch('shutil.which',return_value=None),self.assertRaises(ValueError):
            self.run_action()


    def test_discrepancies_protected(self):
        (self.root/'discrepancies.md').write_text('# Notes\n', encoding='utf8')
        with self.assertRaises(ValueError):
            fin.inventory(self.root, ['discrepancies.md'], self.keep)


class Score(unittest.TestCase):
    def test_cdata(self):
        parts=gp.raw_chords(b'<Beats><Beat id="1"><Chord><![CDATA[2]]></Chord></Beat><Beat id="2"><Chord>3</Chord></Beat></Beats>')
        self.assertEqual(parts['1'],[[False,'2']])
        self.assertEqual(parts['2'],[[True,'3']])

    def test_repeat_order(self):
        bars=ET.fromstring('<Bars><B><Repeat start="true"/></B><B><AlternateEndings>1</AlternateEndings><Repeat end="true" count="2"/></B><B><AlternateEndings>2</AlternateEndings></B></Bars>')
        self.assertEqual(gp.simple_order(list(bars)),[0,1,0,2])

    def test_gpsv_views_roundtrip(self):
        bar_beats = {(0, 0): 2, (0, 1): 1, (1, 0): 1, (1, 1): 2}
        chords = {(0, 0, 1), (1, 1, 0)}
        rows = [(0, 2)]
        full = gv.build_score_view('Full score', [0, 1], bar_beats, chords, rows, 2)
        part0 = gv.build_score_view('Lead', [0], bar_beats, chords, rows, 2)
        part1 = gv.build_score_view('Rhythm', [1], bar_beats, chords, rows, 2)
        self.assertEqual(Counter(gp.glyphs(gp.wire(full))), Counter({(0, 0, 0, 1): 1, (1, 0, 1, 0): 1}))
        self.assertEqual(Counter(gp.glyphs(gp.wire(part0))), Counter({(0, 0, 0, 1): 1}))
        self.assertEqual(Counter(gp.glyphs(gp.wire(part1))), Counter({(1, 0, 1, 0): 1}))
        self.assertEqual(gv.build_part_configuration([2, 1, 1])[:4], struct.pack('>I', 3))
        self.assertEqual(gv.build_layout_configuration(3)[:6], bytes.fromhex('000000030100'))
        single_gpif = (
            b'<GPIF><Score><ScoreSystemsLayout>1</ScoreSystemsLayout></Score>'
            b'<MasterTrack><Tracks>0</Tracks></MasterTrack>'
            b'<Tracks><Track id="0"><Name>Solo</Name></Track></Tracks>'
            b'<MasterBars><MasterBar><Bars>0</Bars></MasterBar></MasterBars>'
            b'<Bars><Bar id="0"><Voices>0 -1 -1 -1</Voices></Bar></Bars>'
            b'<Voices><Voice id="0"><Beats>0</Beats></Voice></Voices>'
            b'<Beats><Beat id="0"><Chord><![CDATA[0]]></Chord></Beat></Beats></GPIF>'
        )
        views = gv.build_views_from_gpif(single_gpif, include_single_part=True)
        self.assertIn('Content/ScoreViews/1.gpsv', views)
        self.assertIn('Content/ScoreViews/2.gpsv', views)
        self.assertEqual(Counter(gp.glyphs(gp.wire(views['Content/ScoreViews/2.gpsv']))), Counter({(0, 0, 0, 0): 1}))


@unittest.skipUnless(shutil.which("ffprobe") and shutil.which("ffmpeg"), "FFmpeg tools required")
class Audition(unittest.TestCase):
    def _write_wav(self, path: Path, amp_l: float, amp_r: float, sr: int = 8000, n: int = 800):
        with wave.open(str(path), 'wb') as w:
            w.setnchannels(2)
            w.setsampwidth(2)
            w.setframerate(sr)
            frames = bytearray()
            for i in range(n):
                s = math.sin(2 * math.pi * 440 * i / sr)
                l = max(-32768, min(32767, int(round(s * amp_l * 32767))))
                r = max(-32768, min(32767, int(round(math.sin(2 * math.pi * 660 * i / sr) * amp_r * 32767))))
                frames += struct.pack('<hh', l, r)
            w.writeframes(bytes(frames))

    def test_audition_clean_clip_and_silent(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            clean, clipped, silent = p/'clean.wav', p/'clip.wav', p/'silent.wav'
            self._write_wav(clean, 0.5, 0.4)
            self._write_wav(clipped, 1.0, 0.4)
            self._write_wav(silent, 0.5, 0.0)
            self.assertTrue(aud.inspect_audition(clean, sample_rate=8000)['ok'])
            self.assertFalse(aud.inspect_audition(clipped, sample_rate=8000)['ok'])
            self.assertFalse(aud.inspect_audition(silent, sample_rate=8000)['ok'])
            self.assertFalse(
                aud.inspect_audition(clean, sample_rate=8000, end_sec=0.01, max_right_tail_db=-40.0)['ok']
            )
