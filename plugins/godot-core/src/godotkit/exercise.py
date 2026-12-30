"""Check seeded gameplay contracts with bounded, game-owned simulations."""

from __future__ import annotations

import argparse
import logging
import subprocess
from pathlib import Path

from godotkit.measure import build_id, invoke, save
from godotkit.output import EXIT_FAILED, EXIT_OK, EXIT_REFUSED, emit
from godotkit.reduce_trace import Counterexample

log = logging.getLogger(__name__)


def add_exercise(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    for mode, unit in (("invariants", "steps"), ("soak", "days")):
        sub = commands.add_parser(mode, help=f"check game rules over simulated {unit}")
        sub.add_argument("--project", type=Path, default=Path.cwd())
        sub.add_argument("--adapter", type=Path, required=True)
        sub.add_argument("--scenario", required=True)
        sub.add_argument("--seed", type=int, default=0)
        sub.add_argument("--seeds", type=int, default=1)
        sub.add_argument("--" + unit, type=int, dest="limit", required=True)
        sub.add_argument("--invariant", dest="rules", action="append", required=True)
        sub.add_argument("--max-idle", type=int, help="maximum ticks between progress events")
        sub.add_argument("--max-growth", type=int, help="maximum managed heap growth in bytes")
        sub.add_argument("--timeout", type=float, default=120)
        sub.add_argument("--out", type=Path)
        sub.add_argument("--attempts", type=int, default=48, help="candidate deletions per failure")
        sub.set_defaults(unit=unit)


def _count(row: dict[str, object], key: str) -> int:
    n = row.get(key)
    if type(n) is not int or n < 0:
        raise ValueError(f"expected nonnegative integer {key}, got {n!r}")
    return n


def judge(
    row: dict[str, object], limit: int, rules: list[str], thresholds: dict[str, int | None]
) -> str:
    status = row.get("status")
    if status == "failed":
        actions = row.get("commands")
        if (
            row.get("failure") not in rules
            or not isinstance(actions, list)
            or not actions
            or not all(isinstance(x, str) and x.strip() for x in actions)
        ):
            raise ValueError("violation needs a requested invariant and a command prefix")
        outcome = row.get("outcome")
        if not isinstance(outcome, str) or not outcome.strip():
            raise ValueError("violation needs a replayable outcome digest")
        return "invariant_failed"
    if status in ("ended", "stalled"):
        return "early_end" if status == "ended" else "stalled"
    if status != "ok":
        raise ValueError(f"unexpected exercise status {status!r}")
    idle = thresholds["max_idle"]
    growth = thresholds["max_growth"]
    if idle is not None and _count(row, "idleTicks") > idle:
        return "stalled"
    if growth is not None and _count(row, "managedEnd") - _count(row, "managedStart") > growth:
        return "memory_growth"
    if _count(row, "progress") != limit or _count(row, "ticks") < limit:
        return "early_end"
    checks = row.get("checks")
    if not isinstance(checks, dict) or any(
        type(checks.get(k)) is not int or checks[k] < limit for k in rules
    ):
        return "missing_checks"
    outcome = row.get("outcome")
    if not isinstance(outcome, str) or not outcome.strip():
        raise ValueError("expected a gameplay outcome digest")
    return "ok"


def exercise(args: argparse.Namespace) -> int:
    try:
        thresholds = {"max_idle": args.max_idle, "max_growth": args.max_growth}
        if (
            args.limit <= 0
            or args.attempts < 0
            or args.seeds <= 0
            or not args.scenario.strip()
            or any(v is not None and v < 0 for v in thresholds.values())
            or len(set(args.rules)) != len(args.rules)
            or not all(k.strip() for k in args.rules)
        ):
            raise ValueError(
                "expected positive duration and seeds, distinct rules and nonnegative limits"
            )
        identity = build_id(args.adapter)
        results: list[dict[str, object]] = []
        reason = "ok"
        for seed in range(args.seed, args.seed + args.seeds):
            request = {
                "op": "exercise",
                "unit": args.unit,
                "limit": args.limit,
                "scenario": args.scenario,
                "seed": seed,
                "invariants": args.rules,
            }
            log.info("exercising %s seed %d", args.scenario, seed)
            try:
                row = invoke(args.adapter, request, args)
                reason = judge(row, args.limit, args.rules, thresholds)
                if reason == "ok" and args.command == "invariants":
                    repeat = invoke(args.adapter, request, args)
                    if judge(repeat, args.limit, args.rules, thresholds) != "ok" or any(
                        row[k] != repeat[k] for k in ("outcome", "ticks", "checks")
                    ):
                        reason = "drift"
            except subprocess.TimeoutExpired:
                row = {}
                reason = "timeout"
            if build_id(args.adapter) != identity:
                raise ValueError("adapter changed during exercise")
            results.append({**row, "seed": seed, "reason": reason})
            if reason != "ok":
                break
        report: dict[str, object] = {
            "cmd": args.command,
            "ok": reason == "ok",
            "reason": reason,
            "build": identity,
            "request": request,
            "results": results,
        }
        if reason == "invariant_failed":
            report["reduction"] = Counterexample(args, request, row).minimize()
            if build_id(args.adapter) != identity:
                raise ValueError("adapter changed during minimization")
        save(args.out, report)
    except (OSError, ValueError, OverflowError) as error:
        log.error("exercise failed: %s", error)
        emit({"cmd": args.command, "ok": False, "reason": "refused", "detail": str(error)})
        return EXIT_REFUSED
    emit(report)
    return EXIT_OK if reason == "ok" else EXIT_FAILED
