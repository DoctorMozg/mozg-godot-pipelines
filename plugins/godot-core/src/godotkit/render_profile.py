"""Translate an instrumented Godot scene into the same metrics as a managed run."""

import argparse
import os
from dataclasses import replace
from pathlib import Path

from godotkit.display import NoDisplay, find_display
from godotkit.locate import GodotLocator, GodotNotFound
from godotkit.perf import PerfConfig, ScaleProbe
from godotkit.receipts import tree_hash
from godotkit.runner import GodotRunner
from godotkit.worktree import GitError


def scene_id(root: Path) -> str:
    try:
        return tree_hash(root)
    except GitError as error:
        raise ValueError(f"native profiling needs a Git project: {error}") from error


def render(args: argparse.Namespace, root: Path, environment: dict[str, str]) -> dict[str, object]:
    config = PerfConfig.read(root)
    if not config or not config.workload:
        raise ValueError("native profiles require perf.workload in godotkit.json")
    workload = config.workload
    config = replace(config, sizes=(args.size,), frames=args.steps)
    env = dict(os.environ, GODOTKIT_SEED=str(args.seed), GODOTKIT_SCENARIO=args.scenario)
    try:
        display = find_display(env)
        engine = GodotLocator(env).locate()
    except (NoDisplay, GodotNotFound) as error:
        raise ValueError(str(error)) from error
    outcome = ScaleProbe(GodotRunner(engine, env)).run(root, config, args.timeout, display)
    if outcome.reason not in ("ok", "over_budget"):
        raise ValueError(f"invalid rendered sample: {outcome.reason}")
    row = outcome.results[0]
    if not row.get("digest"):
        raise ValueError("scene must supply game/outcome each frame")
    frame = row["timings"].get("frame_ms", {})
    if frame.get("count") != args.steps:
        raise ValueError("scene time sample count differs from requested frames")
    current = {
        **{k: str(v) for k, v in row["environment"].items()},
        "renderer": row["renderer"],
        "display": display.name,
        "warmup": str(config.warmup),
        "workload": workload,
        "budgets": str(sorted(config.budget.items())),
    }
    if any(k in environment and environment[k] != v for k, v in current.items()):
        raise ValueError("renderer or environment changed between samples")
    environment.update(current)
    metrics = row["metrics"].copy()
    metrics.pop("game/outcome", None)
    metrics["budget_breaches"] = len(row["breaches"])
    for name, stats in row["timings"].items():
        for key in ("p50", "p95", "p99", "max"):
            metrics[name.removesuffix("_ms") + "_" + key + "_ms"] = stats[key]
    if "missed" in frame:
        metrics["frame_missed"] = frame["missed"]
    actual = row["workload"]["min"]
    if actual is None or actual != args.size:
        raise ValueError("unverified native workload")
    return {
        "workload": int(actual),
        "steps": int(frame["count"]),
        "outcome": row["digest"],
        "metrics": metrics,
    }
