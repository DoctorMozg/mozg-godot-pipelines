"""Fresh processes for repeated, game-owned C# simulation measurements."""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import math
import os
import platform
import subprocess
from pathlib import Path
from typing import TypedDict

from godotkit.output import EXIT_FAILED, EXIT_OK, EXIT_REFUSED, emit
from godotkit.render_profile import render, scene_id

log = logging.getLogger(__name__)


class Sample(TypedDict):
    workload: int
    steps: int
    outcome: str
    metrics: dict[str, float]


class Series(TypedDict):
    scenario: str
    seed: int
    size: int
    steps: int
    environment: dict[str, str]
    build: str
    samples: list[Sample]


def read_sample(item: object) -> Sample:
    if not isinstance(item, dict):
        raise ValueError("expected a measurement object")
    size, steps = item.get("workload"), item.get("steps")
    if type(size) is not int or size <= 0 or type(steps) is not int or steps <= 0:
        raise ValueError(f"invalid workload or steps: {size}, {steps}")
    digest = item.get("outcome")
    if not isinstance(digest, str) or not digest.strip():
        raise ValueError("missing outcome digest")
    metrics = item.get("metrics")
    if not isinstance(metrics, dict) or not metrics:
        raise ValueError("missing metrics")
    for name, value in metrics.items():
        if (
            not name.strip()
            or type(value) not in (float, int)
            or not math.isfinite(value)
            or value < 0
        ):
            raise ValueError(f"invalid metric {name}={value!r}")
    return Sample(workload=size, steps=steps, outcome=digest, metrics=metrics)


def add_measures(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    for name in ("profile", "allocations"):
        sub = commands.add_parser(name, help="measure a trusted .NET scenario in fresh processes")
        add_options(sub)


def add_options(sub: argparse.ArgumentParser) -> None:
    sub.add_argument("--project", type=Path, default=Path.cwd())
    source = sub.add_mutually_exclusive_group(required=True)
    source.add_argument("--adapter", type=Path)
    source.add_argument("--native", action="store_true", help="profile a rendered Godot scene")
    sub.add_argument("--scenario", required=True)
    sub.add_argument("--seed", type=int, default=0)
    sub.add_argument("--size", type=int, required=True, help="required active entities")
    sub.add_argument("--steps", type=int, required=True)
    sub.add_argument("--runs", type=int, default=3)
    sub.add_argument("--timeout", type=float, default=120)
    sub.add_argument("--out", type=Path, help="new JSON report")


def invoke(dll: Path, request: dict[str, object], args: argparse.Namespace) -> dict[str, object]:
    if dll.suffix != ".dll" or not dll.is_file():
        raise ValueError(f"expected an existing adapter DLL: {dll}")
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        raise ValueError("timeout must be positive")
    result = subprocess.run(
        ["dotnet", str(dll.resolve())],
        cwd=args.project,
        input=json.dumps(request, allow_nan=False),
        capture_output=True,
        text=True,
        timeout=args.timeout,
        check=False,
    )
    if result.returncode:
        raise ValueError(f"adapter exited {result.returncode}: {result.stderr[-500:]}")
    response = json.loads(result.stdout)
    if not isinstance(response, dict):
        raise ValueError("adapter must return a JSON object")
    return response


def build_id(dll: Path) -> str:
    digest = hashlib.sha256()
    for file in sorted(dll.parent.glob("*.dll")):
        digest.update(file.name.encode())
        with file.open("rb") as source:
            digest.update(hashlib.file_digest(source, "sha256").digest())
    return f"{dll.name}:{digest.hexdigest()}"


class Measurement:
    def __init__(self, args: argparse.Namespace, adapter: Path | None) -> None:
        if not args.scenario.strip() or min(args.runs, args.size, args.steps) < 1:
            raise ValueError("scenario, positive runs, size and steps required")
        self.args = args
        if not math.isfinite(args.timeout) or args.timeout <= 0:
            raise ValueError("timeout must be positive")
        if args.native and args.command == "allocations":
            raise ValueError("allocations requires a .NET adapter")
        self.source = (adapter or args.project).resolve()
        self.identify = scene_id if args.native else build_id
        env = {
            "system": platform.platform(),
            "arch": platform.machine(),
            "host": platform.node(),
            "cpu_count": str(os.cpu_count()),
            "backend": "native" if args.native else "dotnet",
        }
        self.series = Series(
            scenario=args.scenario,
            seed=args.seed,
            size=args.size,
            steps=args.steps,
            environment=env,
            build=self.identify(self.source),
            samples=[],
        )

    def run(self) -> None:
        args = self.args
        log.info("profiling %s, seed %s on %s", args.scenario, args.seed, self.source)
        request = {
            "op": "profile",
            "scenario": args.scenario,
            "seed": args.seed,
            "size": args.size,
            "steps": args.steps,
        }
        response = (
            render(args, self.source, self.series["environment"])
            if args.native
            else invoke(self.source, request, args)
        )
        context = response.get("context", {})
        if not isinstance(context, dict) or any(
            not isinstance(v, str) or not v for v in context.values()
        ):
            raise ValueError("invalid adapter context")
        if context.keys() - {"runtime", "configuration"}:
            raise ValueError("expected runtime and configuration in adapter context")
        env = self.series["environment"]
        for key in ("runtime", "configuration"):
            if self.series["samples"] and env.get(key) != context.get(key):
                raise ValueError(f"changed adapter context {key}")
        env.update(context)
        sample = read_sample(response)
        if hasattr(os, "getloadavg"):
            sample["metrics"]["host_load_1m"] = os.getloadavg()[0]
        if args.command == "allocations" and "allocated_bytes" not in sample["metrics"]:
            raise ValueError("adapter did not measure allocated_bytes")
        if self.series["build"] != self.identify(self.source):
            raise ValueError("build changed during measurement")
        self.series["samples"].append(sample)


def valid_workload(series: Series) -> bool:
    return all(
        s["workload"] == series["size"] and s["steps"] == series["steps"] for s in series["samples"]
    )


def save(path: Path | None, report: object) -> None:
    if path:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("x", encoding="utf-8") as dest:
            json.dump(report, dest, allow_nan=False, indent=2)


def measure_profile(args: argparse.Namespace) -> int:
    try:
        probe = Measurement(args, args.adapter)
        for _ in range(args.runs):
            probe.run()
        reason = "ok"
        if not valid_workload(probe.series):
            reason = "invalid_workload"
        elif len({row["outcome"] for row in probe.series["samples"]}) != 1:
            reason = "behavior_changed"
        report = {"cmd": args.command, "ok": reason == "ok", "reason": reason, **probe.series}
        save(args.out, report)
    except (OSError, ValueError, OverflowError, subprocess.TimeoutExpired) as error:
        log.error("measurement failed: %s", error)
        emit({"cmd": args.command, "ok": False, "reason": "refused", "detail": str(error)})
        return EXIT_REFUSED
    emit(report)
    return EXIT_OK if reason == "ok" else EXIT_FAILED
