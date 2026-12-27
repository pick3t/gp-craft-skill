"""Analysis entry point. Only the mounted job and local model paths are inputs."""

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

from .common import SEEDS, read_json, verify_job, write_json
from .compiler import PARTS, compile_score

STAGES = (
    "groove",
    "features",
    "decode",
    "inventory",
    "ensemble",
    "lattice",
    "melody",
    "expression",
    "polyphony",
    "refine",
    "harmony",
    "adaptive",
    "diagnose",
)


def compile_job(job):
    import numpy as np

    from .mir.refine import held_strings

    work = job / "work"
    grid = read_json(work / "grid.json")
    parts = {k: read_json(work / (k + ".events.json")) for k, *_ in PARTS}

    def sustain(rows):
        if read_json(work / "refinement.json")["enabled"]:
            with np.load(work / "evidence.npz") as evidence:
                held_strings(rows, np.asarray(grid["grid"]), dict(evidence))

    result = compile_score(
        grid,
        parts,
        (job / "input/backing.mp3").read_bytes(),
        job / "out/draft.gp",
        read_json(work / "chords.json"),
        scale=read_json(work / "adaptation.json")["factor"],
        sustain=sustain,
    )
    write_json(work / "score.json", result)


def run(job, basic_python, checkpoints, device, separate, plugin=None, required=False):
    work = job / "work"
    if any(work.iterdir()) or any((job / "out").iterdir()):
        raise ValueError("work and out must be empty. Prepare a new job on the host")
    # The worker is started in the code root. Stages only read/write job-relative data.
    env = dict(
        os.environ,
        PYTHONPATH=str(Path.cwd()),
        PYTHONNOUSERSITE="1",
        PYTHONHASHSEED=str(SEEDS["hash"]),
        PYTHONUTF8="1",
        CUBLAS_WORKSPACE_CONFIG=":4096:8",
        HF_HUB_OFFLINE="1",
        TRANSFORMERS_OFFLINE="1",
        GP_DEVICE=device,
        GP_SEPARATE=str(int(separate)),
        GP_PLUGIN_FILE=str(plugin.absolute()) if plugin else "",
        GP_PLUGIN_REQUIRED=str(int(required)),
        GP_CHECKPOINTS=str(checkpoints),
        OMP_NUM_THREADS="4",
        OPENBLAS_NUM_THREADS="4",
    )
    times = {}

    def stage(name, probe=False):
        key = name + ("_probe" if probe else "")
        python = basic_python if name == "basicpitch" else sys.executable
        cmd = [str(python), "-B", "-m", f"scripts.audio_to_gp8.mir.{name}"]
        if probe:
            cmd.append("probe")
        start = time.monotonic()
        print(f"Audio-to-GP8 · {key}", flush=True)
        log = work / (key + ".log")
        with log.open("xb") as output:
            result = subprocess.run(
                cmd,
                cwd=work,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.STDOUT,
            )
        if result.returncode:
            group = "audio-basicpitch" if name == "basicpitch" else "audio-core"
            detail = log.read_text(encoding="utf-8", errors="replace")[-1800:]
            raise RuntimeError(f"{group} {key} failed ({result.returncode})\n{detail}")
        times[key] = round(time.monotonic() - start, 3)

    for name in ("extract", "basicpitch"):
        stage(name, probe=True)
    for name in ("extract", "basicpitch", *STAGES):
        stage(name)
    compile_job(job)
    stage("audition")
    write_json(work / "elapsed.json", times)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--job", type=Path, required=True, help="prepared job root, / inside bwrap")
    parser.add_argument("--basic-python", type=Path)
    parser.add_argument("--checkpoints", type=Path)
    parser.add_argument("--device", choices=("auto", "cpu", "cuda"), default="auto")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--no-separate", action="store_true")
    source.add_argument("--guitar-plugin", type=Path)
    source.add_argument("--prefer-guitar-plugin", type=Path)
    parser.add_argument(
        "--verify-only", action="store_true", help="check mounts and PCM without loading any models"
    )
    args = parser.parse_args()
    try:
        job = args.job.resolve()
        verify_job(job)
        if args.verify_only:
            print("Verified anonymous input and timeline")
            return
        if not (args.basic_python and args.checkpoints):
            parser.error("provide --basic-python and --checkpoints or use the host run command")
        run(
            job,
            args.basic_python.absolute(),
            args.checkpoints.resolve(),
            args.device,
            not args.no_separate,
            args.guitar_plugin or args.prefer_guitar_plugin,
            args.guitar_plugin is not None,
        )
    except (ValueError, RuntimeError, OSError, KeyError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
