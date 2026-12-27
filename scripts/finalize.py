#!/usr/bin/env python3
"""Verify GP deliverables. Trash only explicitly registered, unchanged task artifacts."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys


def checked_path(root, name):
    if not isinstance(name, str) or not name or '\x00' in name:
        raise ValueError("invalid manifest path")
    rel = Path(name)
    if "_album_shared" in root.parts or "_album_shared" in rel.parts:
        raise ValueError("shared album assets cannot enter a song manifest")
    if rel.is_absolute() or '..' in rel.parts or not rel.parts or str(rel) != name:
        raise ValueError(f"unsafe relative path {name!r}")
    p = root
    for part in rel.parts:
        p = p / part
        if p.is_symlink() or p.is_mount():
            raise ValueError(f"link or mount refused: {p}")
    return p


def fingerprint(p):
    st = p.lstat()
    if stat.S_ISDIR(st.st_mode):
        return "directory"
    if not stat.S_ISREG(st.st_mode):
        raise ValueError(f"special file refused: {p}")
    h = hashlib.sha256()
    with p.open('rb') as f:
        for block in iter(lambda: f.read(1024*1024), b''):
            h.update(block)
    return h.hexdigest()


def deliverables(args):
    score = args.score
    if score.is_symlink() or score.suffix.lower() != '.gp' or not score.is_file():
        raise ValueError("expected a regular .gp file")
    root = score.resolve().parent
    if root in (Path(root.anchor), Path.home().resolve()):
        raise ValueError("use a dedicated task directory")
    names = {score.name}
    if args.preview:
        names.add('preview.pdf')
    if args.comping:
        names.add('comping.pdf')
    if args.discrepancies:
        names.add('discrepancies.md')
    if args.atlas:
        if Path(args.atlas).name != args.atlas or args.atlas in ('.', '..'):
            raise ValueError("--atlas expects a filename prefix")
        names.update(args.atlas+'_5zone_fretboard.'+ext for ext in ('html', 'pdf'))
    keep = {}
    for name in sorted(names):
        p = checked_path(root, name)
        if not p.is_file() or not p.stat().st_size:
            raise ValueError(f"missing or empty delivery: {name}")
        if p.suffix == '.pdf':
            with p.open('rb') as f:
                if f.read(5) != b'%PDF-':
                    raise ValueError(f"invalid PDF header: {name}")
                f.seek(max(0,p.stat().st_size-2048))
                if b'%%EOF' not in f.read():
                    raise ValueError(f"missing PDF end: {name}")
        elif p.suffix == '.html':
            body = p.read_text(encoding='utf8').lower()
            if '<html' not in body or '</html>' not in body:
                raise ValueError(f"incomplete HTML: {name}")
        elif p.suffix == '.md':
            if not p.read_text(encoding='utf8').strip():
                raise ValueError(f"empty Markdown: {name}")
        keep[name] = fingerprint(p)
    cmd = [sys.executable, str(Path(__file__).with_name('gp8_validate.py')), '--strict']
    if args.linear:
        cmd.append('--linear')
    if getattr(args, 'independent', False):
        cmd.append('--independent')
    for key in ('expect_bars', 'expect_chords', 'expect_attacks', 'comping_track', 'comping_voice',
                'min_bpm', 'max_bpm', 'audio_seconds'):
        n = getattr(args, key, None)
        if n is not None:
            cmd.extend(['--'+key.replace('_','-'),str(n)])
    subprocess.run([*cmd, str(score.resolve())], check=True)
    return root, keep


def inventory(root, names, keep):
    result = {}
    for rel in names:
        p = checked_path(root, rel)
        if rel in keep or p.name in ('preview.pdf','comping.pdf','discrepancies.md') and p.parent == root:
            raise ValueError(f"protected output: {rel}")
        if p.parent == root and p.name.endswith(('_5zone_fretboard.html','_5zone_fretboard.pdf')):
            raise ValueError(f"protected atlas: {rel}")
        if rel in result:
            raise ValueError(f"duplicate: {rel}")
        result[rel] = fingerprint(p)
    return result


def boundaries(root, entries):
    """A registered directory is movable only if every descendant was registered too."""
    tops = []
    for rel, kind in sorted(entries.items()):
        if any(str(parent) in entries for parent in Path(rel).parents):
            continue
        path = checked_path(root, rel)
        if kind == "directory":
            # Explicit iteration propagates permission errors rather than skipping subtrees.
            stack = [path]
            while stack:
                for child in stack.pop().iterdir():
                    key = str(child.relative_to(root))
                    if child.is_symlink() or child.is_mount() or key not in entries:
                        raise ValueError(f"unregistered descendant or link: {key}")
                    if child.is_dir():
                        stack.append(child)
        tops.append(rel)
    return tops


def run(args):
    root, keep = deliverables(args)
    print("KEEP", *sorted(keep), sep="\n  ")
    manifest = args.manifest
    if manifest.is_symlink() or manifest.resolve().is_relative_to(root):
        raise ValueError("store the manifest outside the task directory")
    header = dict(version=1, root=str(root), keep=keep)
    if args.record:
        entries = inventory(root, args.record, keep)
        boundaries(root, entries)
        with manifest.open('x', encoding='utf8') as file:
            json.dump(dict(header, items=entries), file, ensure_ascii=False, indent=2)
        print("Registered",len(entries),"entries. No files moved.")
        return
    data = json.loads(manifest.read_text(encoding='utf8'))
    if not isinstance(data, dict) or any(data.get(k) != v for k,v in header.items()):
        raise ValueError("manifest version, root or delivery hash mismatch")
    entries = data.get('items')
    if not isinstance(entries,dict) or not entries:
        raise ValueError("empty or invalid inventory")
    actual = inventory(root, entries, keep)
    if entries != actual:
        raise ValueError("changed: "+str([k for k in actual if entries[k]!=actual[k]][:5]))
    tops = boundaries(root, entries)
    size = sum((root/k).stat().st_size for k,v in entries.items() if v!='directory')
    print("PLAN",*tops,sep="\n  ")
    print(f"{len(entries)} entries, {len(tops)} trash moves, {size} file bytes")
    unknown = sorted(p.name for p in root.iterdir() if p.name not in keep and p.name not in tops)
    if unknown:
        print("Untouched:", unknown)
    if not args.apply:
        print("Dry run. Nothing moved.")
        return
    gio = shutil.which("gio")
    if not gio:
        raise ValueError("gio not installed; no permanent-delete fallback")
    for rel in tops:
        subset = {k:v for k,v in entries.items() if k==rel or k.startswith(rel+os.sep)}
        if inventory(root, subset, keep) != subset or boundaries(root, subset) != [rel]:
            raise ValueError(f"contents changed during cleanup: {rel}")
        print("TRASH",rel,flush=True)
        subprocess.run([gio,'trash','--',str(root/rel)],check=True)
    print("Trash complete. No permanently deleted files.")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('score', type=Path)
    ap.add_argument('--manifest', required=True, type=Path)
    ap.add_argument('--preview', action='store_true')
    ap.add_argument('--comping', action='store_true')
    ap.add_argument('--discrepancies', action='store_true',
                    help='protect discrepancies.md when printed conflicts/doubts exist')
    ap.add_argument('--atlas', metavar='SONG')
    ap.add_argument('--linear', action='store_true')
    ap.add_argument('--independent', action='store_true')
    for option in ('expect-bars','expect-chords','expect-attacks','comping-track','comping-voice'):
        ap.add_argument('--'+option, type=int)
    for option in ('min-bpm','max-bpm','audio-seconds'):
        ap.add_argument('--'+option, type=float)
    op = ap.add_mutually_exclusive_group()
    op.add_argument('--record', nargs='+', metavar='RELATIVE_PATH',
                    help='register reviewed paths individually, including any directory descendants')
    op.add_argument('--dry-run', action='store_true', help='default')
    op.add_argument('--apply', action='store_true')
    ap.add_argument('--gp8-confirmed', action='store_true', help='only after the user confirms desktop acceptance')
    args = ap.parse_args()
    if args.apply and not args.gp8_confirmed:
        ap.error("user confirmation in GP8 required before --apply")
    try:
        run(args)
    except (OSError, ValueError, subprocess.CalledProcessError) as e:
        ap.error(str(e))


if __name__ == '__main__':
    main()
