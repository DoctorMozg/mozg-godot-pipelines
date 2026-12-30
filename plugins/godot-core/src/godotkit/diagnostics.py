"""Bounded captures from an explicitly selected managed process."""

from __future__ import annotations

import argparse
import csv
import logging
import math
import shutil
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
    parser.add_argument("--provider", help="counter provider or meter (default System.Runtime)")
    parser.add_argument("--out", type=Path, required=True)


def _capture(command: list[str], seconds: int) -> None:
    # SIGINT can discard the counters CSV when the collector runs without a terminal.
    days, remaining = divmod(seconds, 86400)
    hours, remaining = divmod(remaining, 3600)
    minutes, secs = divmod(remaining, 60)
    duration = f"{days:02}:{hours:02}:{minutes:02}:{secs:02}"
    proc = subprocess.run(
        [*command, "--duration", duration],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        timeout=seconds + 10,
    )
    if proc.returncode:
        raise RuntimeError(f"collector exited {proc.returncode}: {proc.stderr[-500:]}")


def _check_counters(path: Path, provider: str) -> None:
    with path.open(encoding="utf-8-sig", newline="") as source:
        for row in csv.reader(source):
            if len(row) >= 5 and row[1] == provider and row[2] and math.isfinite(float(row[-1])):
                return
    raise RuntimeError(
        f"no samples for {provider!r}. Try a longer capture or select a meter with --provider"
    )


def diagnostics(args: argparse.Namespace) -> int:
    tool = f"dotnet-{args.tool}"
    suffix = ".csv" if args.tool == "counters" else ".nettrace"
    out: Path = args.out
    info = {"cmd": "diagnostics", "tool": tool, "pid": args.pid, "out": str(out)}
    if args.provider is not None and (args.tool != "counters" or not args.provider.strip()):
        emit({**info, "ok": False, "reason": "refused", "detail": "expected a counter provider"})
        return EXIT_REFUSED
    provider = args.provider or "System.Runtime"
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
                command.extend(["--format", "csv", "--counters", provider])
            _capture(command, args.seconds)
            if not dest.is_file() or not dest.stat().st_size:
                raise RuntimeError("collector wrote no samples")
            if args.tool == "counters":
                _check_counters(dest, provider)
            with dest.open("rb") as source, out.open("xb") as target:
                shutil.copyfileobj(source, target)
    except (OSError, ValueError, RuntimeError, csv.Error, subprocess.TimeoutExpired) as error:
        log.error("capture failed: %s", error)
        emit({**info, "ok": False, "reason": "capture_failed", "detail": str(error)})
        return EXIT_FAILED
    emit({**info, "ok": True})
    return EXIT_OK
