"""Compare matched samples and retain accepted and rejected experiments."""

from __future__ import annotations

import argparse
import json
import logging
import math
import re
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from statistics import median

from godotkit.measure import Measurement, Series, add_options, read_sample, save, valid_workload
from godotkit.output import EXIT_FAILED, EXIT_OK, EXIT_REFUSED, emit

log = logging.getLogger(__name__)


def add_benchmarks(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    history = commands.add_parser("optimizations", help="search local optimization history")
    history.add_argument("--project", type=Path, default=Path.cwd())
    history.add_argument("query", nargs="?", default="")
    compare = commands.add_parser("perf-diff", help="compare two saved performance reports")
    compare.add_argument("--before", type=Path, required=True)
    compare.add_argument("--after", type=Path, required=True)
    compare.add_argument("--project", type=Path, default=Path.cwd())
    compare.add_argument("--out", type=Path)
    bench = commands.add_parser(
        "benchmark", help="compare with a baseline DLL or saved profile name"
    )
    add_options(bench)
    bench.add_argument(
        "--baseline",
        required=True,
        help="DLL, native project path, profile JSON or name under .godotkit/benchmarks/",
    )
    for sub in (bench, compare):
        sub.add_argument("--metric", help="default frame_ms for native, tick_ms for managed")
        sub.add_argument("--higher", action="store_true", help="larger values are better")
        sub.add_argument(
            "--tolerance", type=float, default=0, help="absolute margin in metric units"
        )
        sub.add_argument("--note", default="", help="what changed and why")


def _read(path: Path) -> Series:
    data = json.loads(path.read_text())
    if not isinstance(data, dict):
        raise ValueError(f"{path}: expected a profile")
    for key in ("scenario", "build"):
        if not isinstance(data.get(key), str) or not data[key].strip():
            raise ValueError(f"{path}: invalid {key}")
    for key in ("size", "seed", "steps"):
        if type(data.get(key)) is not int or (key != "seed" and data[key] < 1):
            raise ValueError(f"{path}: invalid {key}")
    env = data.get("environment")
    if (
        not isinstance(env, dict)
        or not env
        or not all(isinstance(v, str) and v for v in env.values())
    ):
        raise ValueError(f"{path}: missing measurement environment")
    samples = data.get("samples")
    if not isinstance(samples, list) or not samples:
        raise ValueError(f"{path}: expected nonempty samples")
    return Series(
        scenario=data["scenario"],
        build=data["build"],
        steps=data["steps"],
        seed=data["seed"],
        size=data["size"],
        environment=env,
        samples=[read_sample(s) for s in samples],
    )


def _pair(args: argparse.Namespace) -> tuple[Series, Series]:
    if args.command == "perf-diff":
        return _read(args.before), _read(args.after)
    candidate = Measurement(args, args.adapter)
    named = re.fullmatch(r"[\w-]+", args.baseline)
    if named or args.baseline.endswith(".json"):
        path = (
            args.project / ".godotkit/benchmarks" / f"{args.baseline}.json"
            if named
            else Path(args.baseline)
        )
        before = _read(path)
        for _ in range(args.runs):
            candidate.run()
        return before, candidate.series
    baseline = Measurement(args, Path(args.baseline))
    for index in range(args.runs):
        # Alternate order so a steadily warming host does not always favor the candidate.
        first, second = (baseline, candidate) if index % 2 == 0 else (candidate, baseline)
        first.run()
        second.run()
    return baseline.series, candidate.series


def _compare(before: Series, after: Series, args: argparse.Namespace) -> dict[str, object]:
    if (
        not valid_workload(before)
        or not valid_workload(after)
        or before["size"] != after["size"]
        or before["steps"] != after["steps"]
        or before["scenario"] != after["scenario"]
        or before["seed"] != after["seed"]
    ):
        return {"reason": "invalid_workload"}
    if len(before["samples"]) != len(after["samples"]):
        return {"reason": "invalid_workload", "detail": "unpaired samples"}
    if before["environment"] != after["environment"]:
        return {"reason": "inconclusive", "detail": "environment mismatch"}
    samples = before["samples"] + after["samples"]
    if len({s["outcome"] for s in samples}) != 1:
        return {"reason": "behavior_changed"}
    metric = args.metric
    if any(metric not in s["metrics"] for s in samples):
        raise ValueError(f"missing metric {metric!r}")
    a = [s["metrics"][metric] for s in before["samples"]]
    b = [s["metrics"][metric] for s in after["samples"]]
    report: dict[str, object] = {
        "before": median(a),
        "after": median(b),
        "deltas": [y - x for x, y in zip(a, b, strict=True)],
        "reason": "inconclusive",
    }
    # Conservative policy for the Petproj noisy-host cases, 2026-12-31.
    if len(a) < 3:
        report["detail"] = "need at least three pairs"
    elif min(a) - max(b) > args.tolerance:
        report["reason"] = "regressed" if args.higher else "improved"
    elif min(b) - max(a) > args.tolerance:
        report["reason"] = "improved" if args.higher else "regressed"
    else:
        report["detail"] = "sample ranges overlap or fall within tolerance"
    return report


def benchmark(args: argparse.Namespace) -> int:
    history = args.project / ".godotkit/optimization-history.jsonl"
    try:
        if args.command == "optimizations":
            lines = history.read_text().splitlines() if history.exists() else []
            matches = [
                json.loads(line) for line in lines if args.query.casefold() in line.casefold()
            ]
            emit({"cmd": args.command, "ok": True, "matches": matches})
            return EXIT_OK
        if args.tolerance < 0 or not math.isfinite(args.tolerance):
            raise ValueError("expected nonnegative finite tolerance")
        before, after = _pair(args)
        if not args.metric:
            args.metric = (
                "frame_ms" if after["environment"].get("backend") == "native" else "tick_ms"
            )
        verdict = _compare(before, after, args)
        ok = verdict["reason"] == "improved"
        summary = {
            "cmd": args.command,
            "ok": ok,
            "time": datetime.now(UTC).isoformat(),
            "scenario": after["scenario"],
            "seed": after["seed"],
            "size": after["size"],
            "steps": after["steps"],
            "metric": args.metric,
            "higher": args.higher,
            "tolerance": args.tolerance,
            "note": args.note,
            "baseline": before["build"],
            "build": after["build"],
            **verdict,
        }
        report = {**summary, "control": before, "candidate": after}
        save(args.out, report)
        history.parent.mkdir(parents=True, exist_ok=True)
        with history.open("a", encoding="utf-8") as dest:
            print(json.dumps(summary, allow_nan=False), file=dest)
        emit(report)
        return EXIT_OK if ok else EXIT_FAILED
    except (OSError, ValueError, OverflowError, subprocess.TimeoutExpired) as error:
        log.error("comparison failed: %s", error)
        emit({"cmd": args.command, "ok": False, "reason": "refused", "detail": str(error)})
        return EXIT_REFUSED
