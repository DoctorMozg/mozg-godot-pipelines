"""Compare completed observations from the same policy and seed."""

from __future__ import annotations

import json
import logging
import math
from dataclasses import dataclass
from pathlib import Path
from statistics import mean

from designkit.contracts import Json

log = logging.getLogger(__name__)
EXAMPLES = 5


class CompareError(ValueError):
    """The input cannot produce a valid comparison."""


@dataclass(frozen=True)
class Observation:
    completed: bool
    value: int | float | None


def _read(path: Path, metric: str) -> dict[str, dict[int, Observation]]:
    policies: dict[str, dict[int, Observation]] = {}
    with path.open(encoding="utf-8") as source:
        for number, line in enumerate(source, 1):
            try:
                row = json.loads(line)
                if not isinstance(row, dict):
                    raise CompareError("expected a JSON object")
                seed, policy = row.get("seed"), row.get("policy")
                completed, metrics = row.get("completed"), row.get("metrics")
                if type(seed) is not int or not isinstance(policy, str) or not policy.strip():
                    raise CompareError("expected an integer seed and a nonempty policy")
                if not isinstance(completed, bool) or not isinstance(metrics, dict):
                    raise CompareError("expected boolean completed and an object of metrics")
                for name, value in metrics.items():
                    if type(value) not in (int, float) or not math.isfinite(value):
                        raise CompareError(f"metric {name!r} must be a finite number")
                observations = policies.setdefault(policy, {})
                if seed in observations:
                    raise CompareError(f"duplicate seed {seed} for policy {policy!r}")
                value = metrics.get(metric)
                observations[seed] = Observation(completed, value)
            except (ValueError, OverflowError, RecursionError) as error:
                raise CompareError(f"{path}:{number}: {error}") from error
    if not policies:
        raise CompareError(f"{path}: expected at least one observation")
    log.info("read %s with %d policies", path, len(policies))
    return policies


def _policy(
    before: dict[int, Observation], after: dict[int, Observation], tolerance: float
) -> dict[str, Json]:
    findings: dict[str, Json] = {}
    deltas: list[int | float] = []

    def record(reason: str, example: dict[str, Json]) -> None:
        finding = findings.setdefault(reason, {"count": 0, "examples": []})
        finding["count"] += 1
        if len(finding["examples"]) < EXAMPLES:
            finding["examples"].append(example)

    for seed in sorted(before.keys() | after.keys()):
        first, second = before.get(seed), after.get(seed)
        if first is None or second is None:
            record("unpaired", {"seed": seed, "missing": "before" if first is None else "after"})
            continue
        if not first.completed or not second.completed:
            record(
                "incomplete", {"seed": seed, "before": first.completed, "after": second.completed}
            )
        example = {"seed": seed, "before": first.value, "after": second.value}
        if (first.value is None) != (second.value is None):
            record("entry_mismatch", example)
        if (
            not first.completed
            or not second.completed
            or first.value is None
            or second.value is None
        ):
            continue
        delta = second.value - first.value
        if not math.isfinite(delta):
            raise CompareError(f"paired delta for seed {seed} exceeds the numeric range")
        deltas.append(delta)
        if abs(delta) > tolerance:
            record("drift", {**example, "delta": delta})
    if not deltas:
        findings["no_pairs"] = {"count": 1, "examples": []}

    first_values = [row.value for row in before.values() if row.completed and row.value is not None]
    second_values = [row.value for row in after.values() if row.completed and row.value is not None]
    deltas.sort()
    middle = len(deltas) // 2
    return {
        "entrants": {"before": len(first_values), "after": len(second_values)},
        "means": {
            "before": mean(first_values) if first_values else None,
            "after": mean(second_values) if second_values else None,
        },
        "pairs": len(deltas),
        "median_paired_delta": (
            mean(deltas[(len(deltas) - 1) // 2 : middle + 1]) if deltas else None
        ),
        "findings": findings,
    }


def compare(before: Path, after: Path, metric: str, tolerance_text: str) -> dict[str, Json]:
    """Return results grouped by policy, with after-minus-before paired deltas."""
    try:
        tolerance = float(tolerance_text)
    except ValueError as error:
        raise CompareError(f"invalid tolerance {tolerance_text!r}") from error
    if not math.isfinite(tolerance) or tolerance < 0:
        raise CompareError(f"tolerance must be finite and nonnegative, got {tolerance_text!r}")
    if not metric.strip():
        raise CompareError("metric must be nonempty")
    first, second = _read(before, metric), _read(after, metric)
    policies = {
        name: _policy(first.get(name, {}), second.get(name, {}), tolerance)
        for name in sorted(first.keys() | second.keys())
    }
    return {"metric": metric, "tolerance": tolerance, "policies": policies}
