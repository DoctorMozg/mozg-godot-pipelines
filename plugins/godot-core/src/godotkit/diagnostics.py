"""Bounded captures from an explicitly selected managed process."""

from __future__ import annotations

import argparse
import logging
import shutil
import signal
import subprocess
import tempfile
from pathlib import Path

from godotkit.output import EXIT_FAILED, EXIT_OK, EXIT_REFUSED, EXIT_SETUP, emit

log = logging.getLogger(__name__)


def add_diagnostics(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    parser = commands.add_parser("diagnostics", help="collect managed counters or a CPU trace")
    parser.add_argument("tool", choices=["trace", "counters"])
    parser.add_argument("--pid", type=int, required=True)
    parser.add_argument("--seconds", type=int, required=True)
    parser.add_argument("--out", type=Path, required=True)


def _capture(command: list[str], seconds: int) -> None:
    with subprocess.Popen(
        command, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True
    ) as proc:
        try:
            _, error = proc.communicate(timeout=seconds)
        except subprocess.TimeoutExpired:
            # Let the collector flush its output on Ctrl+C, then bound shutdown too.
            try:
                proc.send_signal(signal.SIGINT)
                _, error = proc.communicate(timeout=10)
            except (subprocess.TimeoutExpired, ValueError, OSError):
                proc.kill()
                raise
        if proc.returncode:
            raise RuntimeError(f"collector exited {proc.returncode}: {error[-500:]}")


def diagnostics(args: argparse.Namespace) -> int:
    tool = f"dotnet-{args.tool}"
    suffix = ".csv" if args.tool == "counters" else ".nettrace"
    out: Path = args.out
    info = {"cmd": "diagnostics", "tool": tool, "pid": args.pid, "out": str(out)}
    if args.pid < 1 or args.seconds < 1 or out.suffix != suffix or out.exists():
        emit(
            {
                **info,
                "ok": False,
                "reason": "refused",
                "detail": f"need positive pid, seconds and a new {suffix} file",
            }
        )
        return EXIT_REFUSED
    binary = shutil.which(tool)
    if not binary:
        emit({**info, "ok": False, "reason": "missing_tool"})
        return EXIT_SETUP
    log.info("collecting %s from PID %d", tool, args.pid)
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=out.parent) as scratch:
            dest = Path(scratch) / out.name
            command = [binary, "collect", "--process-id", str(args.pid), "--output", str(dest)]
            if args.tool == "counters":
                command.extend(["--format", "csv", "--counters", "System.Runtime"])
            _capture(command, args.seconds)
            if not dest.is_file() or not dest.stat().st_size:
                raise RuntimeError("collector wrote no samples")
            with dest.open("rb") as source, out.open("xb") as target:
                shutil.copyfileobj(source, target)
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as error:
        log.error("capture failed: %s", error)
        emit({**info, "ok": False, "reason": "capture_failed", "detail": str(error)})
        return EXIT_FAILED
    emit({**info, "ok": True})
    return EXIT_OK
