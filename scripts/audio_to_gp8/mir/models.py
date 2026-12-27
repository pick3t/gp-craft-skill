"""Optional one-time setup in audio-core. Inference never calls this downloader."""

import argparse
import shutil
import tempfile
from pathlib import Path
from urllib.request import urlopen

from ..common import check_model

BEAT = "beat_this-final0.ckpt"
DEMUCS = "5c90dfd2-34c22ccb.th"
HASHES = {
    BEAT: "8c328b45f59d8dd3dff219253ff6a8d6482be57d0133a29140e2febbf8eb8331",
    DEMUCS: "34c22ccb381c6f9fdbf324f04e1e2fe21aaaf293f5ded163a162697ff9a02ddd",
}


def stage(folder, separate):
    from beat_this.inference import CHECKPOINT_URL

    urls = {BEAT: CHECKPOINT_URL + "/final0.ckpt"}
    if separate:
        from demucs.pretrained import ROOT_URL

        urls[DEMUCS] = ROOT_URL + "hybrid_transformer/" + DEMUCS
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    for name, url in urls.items():
        target = folder / name
        if not target.exists():
            with tempfile.TemporaryDirectory(dir=folder) as tmp:
                path = Path(tmp) / name
                with urlopen(url, timeout=180) as src, path.open("xb") as dest:
                    shutil.copyfileobj(src, dest)
                check_model(path, HASHES[name])
                path.replace(target)
        check_model(target, HASHES[name])
        print("Verified", name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--no-separate", action="store_true")
    args = parser.parse_args()
    stage(args.directory, not args.no_separate)
