"""audiokit command line: one JSON line on stdout per run, logs on stderr."""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

from audiokit.audit import Audit, Levels, LoudnessCheck, Tools
from audiokit.buses import BusLint
from audiokit.doctor import doctor, find_tool
from audiokit.ingest import Register, RegisterRequest
from audiokit.kits import Kit, ToolFailed, ToolMissing
from audiokit.loops import LoopCheck, write_loop
from audiokit.policy import load_policy
from audiokit.preview import Preview, PreviewRequest
from audiokit.records import CueSheet, Finding, RecordsError
from audiokit.synth import synthesize

EXIT_OK, EXIT_FAILED, EXIT_SETUP, EXIT_REFUSED = 0, 1, 2, 3


def _parser(
    parser_type: type[argparse.ArgumentParser] = argparse.ArgumentParser,
) -> argparse.ArgumentParser:
    parser = parser_type(prog="audiokit", description=__doc__)
    parser.add_argument("--project", type=Path, default=Path.cwd(), help="Godot project folder")
    parser.add_argument("-v", "--verbose", action="store_true")
    # Accepted after the command too, as godotkit takes it; SUPPRESS keeps the top-level value.
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument("--project", type=Path, default=argparse.SUPPRESS)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser(
        "doctor", parents=[shared], help="report Python and the optional tools audiokit can use"
    )
    commands.add_parser(
        "lint", parents=[shared], help="check audio/cues.json and the files under audio/"
    )
    commands.add_parser(
        "audit", parents=[shared], help="header facts of every cue file against the policy"
    )
    commands.add_parser(
        "levels",
        parents=[shared],
        help="peak, RMS, clipping, DC and edge silence of every cue file",
    )
    commands.add_parser(
        "loops", parents=[shared], help="loop seams and each cue file's .import settings"
    )
    commands.add_parser(
        "buses", parents=[shared], help="the bus layout and the buses scenes and scripts name"
    )
    synth = commands.add_parser(
        "synth", parents=[shared], help="render a procedural cue's files from its seed"
    )
    synth.add_argument("cue")
    register = commands.add_parser(
        "register", parents=[shared], help="add a fal result or a cue's files as a version"
    )
    register.add_argument("cue")
    register.add_argument("--ledger", type=Path, help="a falkit ledger export (fal results)")
    register.add_argument("--request-id", help="the fal request to register from the ledger")
    register.add_argument("--file", help="which fetched file, when the call has several")
    register.add_argument("--prompt", help="the prompt sent, recorded as provenance")
    register.add_argument("--license", help="SPDX id or LicenseRef-<name> for a new asset")
    loudness = commands.add_parser(
        "loudness", parents=[shared], help="BS.1770 loudness and true peak of cue files"
    )
    loudness.add_argument("--ffmpeg", action="store_true", help="also report ffmpeg's ebur128")
    loop = commands.add_parser(
        "loop", parents=[shared], help="write a cue's loop points into its files' .import"
    )
    loop.add_argument("cue")
    preview = commands.add_parser(
        "preview", parents=[shared], help="two registered versions of a cue, for A/B in the game"
    )
    preview.add_argument("cue")
    preview.add_argument("--versions", nargs=2, required=True, metavar=("A", "B"))
    preview.add_argument("--out", type=Path, help="folder for <cue>/; default debug/audio")
    return parser


def emit(payload: Mapping[str, object]) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")


def rows(findings: list[Finding]) -> list[dict[str, str]]:
    return [{"file": f.file, "rule": f.rule, "detail": f.detail} for f in findings]


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.WARNING,
        format="%(levelname)s %(name)s: %(message)s",
        stream=sys.stderr,
    )
    if args.command == "doctor":
        emit({"cmd": "doctor", "ok": True, **doctor(os.environ)})
        return EXIT_OK
    try:
        sheet = CueSheet(args.project.resolve())
        tools = Tools(find_tool("ffmpeg", os.environ), find_tool("ffprobe", os.environ))
        if args.command == "register":
            kit = Kit("assetkit", "godot-assets", os.environ)
            request = RegisterRequest(
                args.cue, args.ledger, args.request_id, args.file, args.prompt, args.license
            )
            emit({"cmd": "register", "ok": True, **Register(sheet, kit, tools).run(request)})
            return EXIT_OK
        if args.command == "preview":
            kit = Kit("assetkit", "godot-assets", os.environ)
            first, second = args.versions
            wanted = PreviewRequest(args.cue, (first, second), args.out)
            emit({"cmd": "preview", "ok": True, **Preview(sheet, kit, tools.ffprobe).run(wanted)})
            return EXIT_OK
        if args.command == "synth":
            rendered = synthesize(sheet, args.cue)
            emit({"cmd": "synth", "ok": True, "cue": args.cue, "files": rendered})
            return EXIT_OK
        if args.command == "buses":
            findings, unresolved = BusLint(sheet).run()
            emit(
                {
                    "cmd": "buses",
                    "ok": not findings,
                    "problems": rows(findings),
                    "unresolved": unresolved,
                }
            )
            return EXIT_FAILED if findings else EXIT_OK
        if args.command in ("loops", "loop"):
            check = LoopCheck(sheet, load_policy(sheet.project), tools)
            if args.command == "loop":
                written = write_loop(sheet, args.cue, check.rates())
                emit({"cmd": "loop", "ok": True, "cue": args.cue, "written": written})
                return EXIT_OK
            loops = check.run()
            seams = {source: s.as_json() for source, s in loops.seams.items()}
            emit(
                {
                    "cmd": "loops",
                    "ok": not loops.problems,
                    "seams": seams,
                    "problems": rows(loops.problems),
                    "note": "measured, not heard",
                }
            )
            return EXIT_FAILED if loops.problems else EXIT_OK
        if args.command == "loudness":
            if args.ffmpeg and tools.ffmpeg is None:
                raise RecordsError("--ffmpeg asks for ffmpeg, which is not installed")
            found = LoudnessCheck(sheet, load_policy(sheet.project), tools).run(args.ffmpeg)
            emit(
                {
                    "cmd": "loudness",
                    "ok": not found.problems,
                    "files": found.files,
                    "problems": rows(found.problems),
                    "note": "measured, not heard",
                }
            )
            return EXIT_FAILED if found.problems else EXIT_OK
        if args.command == "levels":
            levels = Levels(sheet, load_policy(sheet.project), tools).run()
            measured = {source: m.as_json() for source, m in levels.files.items()}
            emit(
                {
                    "cmd": "levels",
                    "ok": not levels.problems,
                    "files": measured,
                    "problems": rows(levels.problems),
                    "note": "measured, not heard",
                }
            )
            return EXIT_FAILED if levels.problems else EXIT_OK
        if args.command == "audit":
            report = Audit(
                sheet, load_policy(sheet.project), find_tool("ffprobe", os.environ)
            ).run()
            files = {source: info.as_json() for source, info in report.files.items()}
            emit(
                {
                    "cmd": "audit",
                    "ok": not report.problems,
                    "files": files,
                    "problems": rows(report.problems),
                }
            )
            return EXIT_FAILED if report.problems else EXIT_OK
        findings = sheet.lint()
        emit(
            {"cmd": "lint", "ok": not findings, "cues": len(sheet.cues), "problems": rows(findings)}
        )
        return EXIT_FAILED if findings else EXIT_OK
    except RecordsError as error:
        emit({"cmd": args.command, "ok": False, "reason": "refused", "detail": str(error)})
        return EXIT_REFUSED
    except ToolMissing as error:
        emit({"cmd": args.command, "ok": False, "reason": "setup", "detail": str(error)})
        return EXIT_SETUP
    except ToolFailed as error:
        emit({"cmd": args.command, "ok": False, "reason": "tool_failed", "detail": str(error)})
        return EXIT_FAILED
