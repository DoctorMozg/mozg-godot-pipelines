"""Seeded simulation batches from an explicitly supplied .NET adapter."""

from __future__ import annotations

import argparse
import json
import logging
import math
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from statistics import mean
from typing import TypedDict

from designkit.contracts import Json

log = logging.getLogger(__name__)
# Local process and request limits for the batch protocol, 2026-12-31.
MAX_JOBS, MAX_SEEDS, MAX_CANDIDATES, TIMEOUT = 8, 100000, 100, 300


class Row(TypedDict):
    seed: int
    policy: str
    completed: bool
    metrics: dict[str, float]


Means = dict[str, dict[str, float]]


def _parse(line: str, seeds: range) -> Row:
    row = json.loads(line)
    if not isinstance(row, dict) or row.get("completed") is not True:
        raise ValueError(f"expected a completed observation, got {line[:120]}")
    seed, policy, metrics = row.get("seed"), row.get("policy"), row.get("metrics")
    if (
        type(seed) is not int
        or seed not in seeds
        or not isinstance(policy, str)
        or not policy.strip()
    ):
        raise ValueError(f"invalid seed or policy: {seed!r}, {policy!r}")
    if not isinstance(metrics, dict) or not metrics:
        raise ValueError(f"no metrics for {policy} seed {seed}")
    for key, value in metrics.items():
        if not key.strip() or type(value) not in (int, float) or not math.isfinite(value):
            raise ValueError(f"bad metric {key!r}={value!r} for {policy} seed {seed}")
    return Row(seed=seed, policy=policy, completed=True, metrics=metrics)


class Lab:
    def __init__(self, args: argparse.Namespace) -> None:
        if not args.adapter or not args.adapter.is_file() or args.adapter.suffix != ".dll":
            raise ValueError(f"--adapter needs an existing .dll: {args.adapter}")
        if not args.scenario or not args.scenario.strip():
            raise ValueError("--scenario needs a name")
        if not args.seeds or not 1 <= args.seeds <= MAX_SEEDS:
            raise ValueError(f"--seeds must be in 1..{MAX_SEEDS}, got {args.seeds}")
        if args.jobs is not None and not 1 <= args.jobs <= MAX_JOBS:
            raise ValueError(f"--jobs must be in 1..{MAX_JOBS}, got {args.jobs}")
        if args.design or getattr(args, "runs", None) is not None:
            raise ValueError("--design and --runs apply only to built-in models")
        self.args = args
        self.jobs = min(args.jobs or 2, args.seeds)
        self.policies: set[str] = set()
        self.metrics: set[str] = set()
        self.rows: list[Row] = []

    def _batch(self, seeds: range, parameters: dict[str, int]) -> list[Row]:
        request = {"scenario": self.args.scenario, "seeds": list(seeds), "parameters": parameters}
        done = subprocess.run(
            ["dotnet", str(self.args.adapter.resolve())],
            cwd=self.args.project,
            input=json.dumps(request),
            text=True,
            capture_output=True,
            timeout=TIMEOUT,
            check=False,
        )
        if done.returncode:
            raise ValueError(f"adapter exited {done.returncode}: {done.stderr[-500:]}")
        return [_parse(line, seeds) for line in done.stdout.splitlines()]

    def _observe(self, seeds: range, parameters: dict[str, int]) -> Means:
        log.info("simulating %s with %s for %s", self.args.scenario, parameters, seeds)
        groups = [seeds[i :: self.jobs] for i in range(self.jobs)]
        samples: dict[str, dict[int, Row]] = {}
        with ThreadPoolExecutor(max_workers=self.jobs) as pool:
            for batch in pool.map(lambda group: self._batch(group, parameters), groups):
                for row in batch:
                    seed, policy = row["seed"], row["policy"]
                    if seed in samples.setdefault(policy, {}):
                        raise ValueError(f"duplicate {policy} seed {seed}")
                    samples[policy][seed] = row
                    if not self.metrics:
                        self.metrics = set(row["metrics"])
                    if self.metrics != row["metrics"].keys():
                        raise ValueError(f"metric set changed for {policy} seed {seed}")
        if not self.policies:
            self.policies = set(samples)
        if not samples or self.policies != samples.keys():
            raise ValueError(f"empty or changed policy set: {sorted(samples)}")
        result: Means = {}
        for policy, entries in sorted(samples.items()):
            if len(entries) != len(seeds):
                missing = next(s for s in seeds if s not in entries)
                raise ValueError(f"missing {policy} seed {missing}")
            result[policy] = {
                key: mean(entries[s]["metrics"][key] for s in seeds) for key in sorted(self.metrics)
            }
        self.rows = [samples[p][s] for s in seeds for p in result]
        return result

    def _score(self, policies: Means) -> float:
        key, target = self.args.metric, float(self.args.target)
        if key not in self.metrics:
            raise ValueError(f"adapter did not report metric {key!r}")
        if any(not 0 <= row["metrics"][key] <= 1 for row in self.rows):
            raise ValueError(f"metric {key!r} must be a fraction in [0, 1]")
        return mean(abs(metrics[key] - target) for metrics in policies.values())

    def _sweep(self, train: range) -> dict[str, Json]:
        args = self.args
        if not args.parameter.strip() or not 0 <= args.target <= 1:
            raise ValueError(f"expected a parameter and fractional target, got {args.target}")
        try:
            low, high = map(int, args.range.split(":"))
        except ValueError as error:
            raise ValueError(f"expected --range LO:HI, got {args.range!r}") from error
        if not 1 <= high - low + 1 <= MAX_CANDIDATES:
            raise ValueError(f"--range {args.range} must have 1..{MAX_CANDIDATES} integers")
        errors = {
            value: self._score(self._observe(train, {args.parameter: value}))
            for value in range(low, high + 1)
        }
        winner = min(errors, key=errors.__getitem__)
        holdout = range(train.stop, train.stop + len(train))
        baseline = self._observe(holdout, {})
        before = self._score(baseline)
        selected = self._observe(holdout, {args.parameter: winner})
        after = self._score(selected)
        return {
            "parameter": args.parameter,
            "target": args.target,
            "metric": args.metric,
            "training_errors": errors,
            "winner": winner,
            "holdout_start": holdout.start,
            "baseline": baseline,
            "policies": selected,
            "baseline_error": before,
            "holdout_error": after,
            "improved": after < before,
        }

    def run(self) -> dict[str, Json]:
        args = self.args
        train = range(args.seed, args.seed + args.seeds)
        report: dict[str, Json] = {
            "scenario": args.scenario,
            "seed": args.seed,
            "seeds": args.seeds,
        }
        if args.command == "sweep":
            report.update(self._sweep(train))
        else:
            start = time.monotonic()
            policies = self._observe(train, {})
            report["policies"] = policies
            elapsed = (time.monotonic() - start) * 1000
            if "ticks" in self.metrics:
                ticks = sum(row["metrics"]["ticks"] for row in self.rows)
                if ticks > 0:
                    report["wall_ms_per_tick"] = elapsed / ticks
            if "win" in self.metrics:
                if any(row["metrics"]["win"] not in (0, 1) for row in self.rows):
                    raise ValueError("win must be a binary outcome")
                wins = {r["seed"] for r in self.rows if r["metrics"]["win"]}
                report["all_policies_lost"] = [s for s in train if s not in wins]
                best = max(values["win"] for values in policies.values())
                report["best_win_rate"] = [
                    policy for policy, values in policies.items() if values["win"] == best
                ]
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            with Path(args.out).open("x", encoding="utf-8") as output:
                for row in self.rows:
                    output.write(json.dumps(row, sort_keys=True) + "\n")
        return report
