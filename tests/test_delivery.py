"""All fixtures are generated locally. Real user files and the system trash are never used."""
import argparse
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
import finalize as fin
import gp8_validate as gp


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

    def test_missing_manifest(self):
        self.args.manifest=self.root.parent/'missing'
        with self.assertRaises(FileNotFoundError):
            self.run_action()

    def test_no_delete_fallback(self):
        self.args.apply=True
        with patch('shutil.which',return_value=None),self.assertRaises(ValueError):
            self.run_action()


class Score(unittest.TestCase):
    def test_cdata(self):
        parts=gp.raw_chords(b'<Beats><Beat id="1"><Chord><![CDATA[2]]></Chord></Beat><Beat id="2"><Chord>3</Chord></Beat></Beats>')
        self.assertEqual(parts['1'],[[False,'2']])
        self.assertEqual(parts['2'],[[True,'3']])

    def test_repeat_order(self):
        bars=ET.fromstring('<Bars><B><Repeat start="true"/></B><B><AlternateEndings>1</AlternateEndings><Repeat end="true" count="2"/></B><B><AlternateEndings>2</AlternateEndings></B></Bars>')
        self.assertEqual(gp.simple_order(list(bars)),[0,1,0,2])
