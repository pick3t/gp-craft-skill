"""Host launcher for anonymous recording preparation, analysis and verified GP8 drafts."""

import argparse
import os
import subprocess
import sys
from pathlib import Path

from .common import digest, verify_job, write_json
from .media import command, preflight, prepare

PACKAGE = Path(__file__).resolve().parent
ROOT = PACKAGE.parent.parent


def code_hashes():
    files = sorted(p for p in (ROOT / "scripts").rglob("*") if p.suffix in (".py", ".cjs", ".html"))
    return {p.relative_to(ROOT).as_posix(): digest(p) for p in files}


def launch(args, verify_only=False):
    job = args.job.resolve()
    verify_job(job)
    cmd = [
        str(args.core_python.absolute()),
        "-B",
        "-m",
        "scripts.audio_to_gp8.worker",
        "--job",
        "/" if args.sandbox else str(job),
        "--device",
        args.device,
    ]
    if verify_only:
        cmd.append("--verify-only")
    else:
        cmd += [
            "--basic-python",
            str(args.basic_python.absolute()),
            "--checkpoints",
            str(args.checkpoints.resolve()),
        ]
        preferred = os.environ.get("GP_GUITAR_PLUGIN")
        config = args.guitar_plugin or (
            Path(preferred) if preferred and not args.no_separate else None
        )
        if config:
            config = config.expanduser().absolute()
            if (
                args.sandbox
                and config.exists()
                and not config.resolve().is_relative_to(args.sandbox.resolve())
            ):
                raise ValueError("put the guitar plugin in the read-only sandbox runtime")
            cmd += [
                "--guitar-plugin" if args.guitar_plugin else "--prefer-guitar-plugin",
                str(config),
            ]
    if args.no_separate:
        cmd.append("--no-separate")
    if args.sandbox:
        from .sandbox import launch as isolate

        isolate(ROOT, job, args.sandbox, cmd, args.device != "cpu")
    else:
        subprocess.run(cmd, cwd=ROOT, stdin=subprocess.DEVNULL, check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    cmds = parser.add_subparsers(dest="action", required=True)
    cmds.add_parser("preflight", help="test host codecs and alphaTab in memory")
    review = cmds.add_parser(
        "cards", help="blind review against synchronized guitar events (JSON) or audio"
    )
    review.add_argument("job", type=Path)
    review.add_argument("alternate", type=Path)
    review.add_argument("destination", type=Path)
    review.add_argument(
        "--right", action="store_true", help="use the alternate audition’s right channel"
    )
    review.add_argument(
        "--events", type=Path, help="first event JSON (default: out/guitar_events.json)"
    )
    review.add_argument(
        "--stem", type=Path, help="independent guitar audio (default: work/stems/guitar.wav)"
    )
    review.add_argument("--limit", type=int, default=10)
    for action in ("prepare", "run", "finish"):
        p = cmds.add_parser(action)
        if action != "finish":
            p.add_argument("source", type=Path)
        p.add_argument("job", type=Path, help="job directory (new for prepare and run)")
        if action == "run":
            p.add_argument("--core-python", type=Path, default=Path(sys.executable))
            p.add_argument("--basic-python", type=Path, required=True)
            p.add_argument("--checkpoints", type=Path, required=True)
            p.add_argument("--device", choices=["cpu", "cuda", "auto"], default="auto")
            source = p.add_mutually_exclusive_group()
            source.add_argument("--no-separate", action="store_true")
            source.add_argument(
                "--guitar-plugin",
                type=Path,
                help="require a trusted local six-stem adapter manifest",
            )
            p.add_argument(
                "--sandbox",
                type=Path,
                help="Linux bwrap: dedicated read-only directory containing runtimes and weights",
            )
    args = parser.parse_args()
    if os.environ.get("GP_WORKER_ONLY"):
        parser.error("inside the sandbox use python -m scripts.audio_to_gp8.worker --job /")
    try:
        if args.action == "cards":
            from .cards import cards

            cards(
                args.job,
                args.alternate,
                args.destination,
                right=args.right,
                limit=args.limit,
                events=args.events,
                stem=args.stem,
            )
            return
        codecs = preflight()
        command(["node", str(PACKAGE / "readback.cjs")], timeout=30)
        if args.action == "preflight":
            print("Host round-trip frames", codecs, "alphaTab loaded")
            return
        if args.action != "finish":
            prepare(args.source, args.job)
            write_json(args.job / "code.json", code_hashes())
            if args.action == "prepare":
                return
            launch(args)
        from .report import finish

        finish(args.job, codecs, code_hashes())
        print(args.job / "out/draft.gp")
    except (RuntimeError, ValueError, OSError, KeyError, subprocess.CalledProcessError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
