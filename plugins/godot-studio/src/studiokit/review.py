"""Plan a game review from the diff and validate the returned evidence."""

from __future__ import annotations

import argparse
import json
import logging
import math
import re
import subprocess
from pathlib import Path

log = logging.getLogger(__name__)
ROUTES = {
    "gameplay": r".",
    "gamedev-test": r".",
    "simulation": r"core/|simulat|save|order|rng|tick|world|pathfind|\.cs$",
    "godot-csharp": r"\.(cs|csproj|props|targets|sln)$",
    "rendering": r"render|visual|camera|sprite|light|mesh|\.((gd)?shader|tscn|tres|glb|png)$",
    "balance": r"econom|combat|balanc|damage|reward|design|item|upgrad|\.json$",
    "player-experience": r"input|player|menu|hud|ui/|control|\.tscn$|\.csv$",
}


def _changes(root: Path, branch: str) -> list[str]:
    def git(*args: str) -> str:
        result = subprocess.run(
            ["git", *args], cwd=root, capture_output=True, text=True, check=False
        )
        if result.returncode:
            raise ValueError(result.stderr.strip())
        return result.stdout

    ref = git("rev-parse", "--verify", "--end-of-options", f"{branch}^{{commit}}").strip()
    base = git("merge-base", ref, "HEAD").strip()
    changed = git("diff", "--relative", "--no-renames", "--name-only", "-z", base, "--", ".")
    untracked = git("ls-files", "--others", "--exclude-standard", "-z", "--", ".")
    return sorted(set((changed + untracked).split("\0")) - {""})


def _text(item: dict[str, object], field: str) -> str:
    value = item.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"expected nonempty {field}")
    return value


def _validate(root: Path, item: dict[str, object]) -> None:
    for field in ("impact", "reproduce", "evidence", "fix", "test"):
        _text(item, field)
    path = (root / _text(item, "file")).resolve()
    line = item.get("line")
    if (
        not path.is_relative_to(root)
        or not path.is_file()
        or type(line) is not int
        or not 1 <= line <= len(path.read_bytes().splitlines())
    ):
        raise ValueError(f"invalid evidence location {path}:{line}")
    if item.get("confidence") not in ("confirmed", "hypothesis"):
        raise ValueError("expected confirmed or hypothesis")
    if item.get("severity") not in ("high", "medium", "low"):
        raise ValueError("expected high, medium or low severity")
    if item.get("kind") not in ("correctness", "performance", "design"):
        raise ValueError("unknown finding kind")
    if item["kind"] == "performance" and item["confidence"] == "confirmed":
        for key in ("metric", "workload", "unit"):
            _text(item, key)
        for key in ("before", "after"):
            value = item.get(key)
            if (
                isinstance(value, bool)
                or not isinstance(value, int | float)
                or not math.isfinite(value)
                or value < 0
            ):
                raise ValueError(f"missing or invalid measurement {key}")


def _unique(entries: list[tuple[str, object]]) -> dict[str, object]:
    data = dict(entries)
    if len(data) != len(entries):
        raise ValueError("duplicate field or reviewer in report")
    return data


def review(args: argparse.Namespace) -> dict[str, object]:
    root = args.project.resolve()
    paths = _changes(root, args.branch)
    if args.focus is not None:
        reviewers = set(args.focus.split(","))
        if "performance" in reviewers:
            reviewers.remove("performance")
            reviewers.update(("simulation", "godot-csharp", "rendering"))
        if unknown := reviewers - ROUTES.keys():
            raise ValueError(f"unknown reviewers {sorted(unknown)}")
    elif args.deep:
        reviewers = set(ROUTES)
    else:
        if not paths:
            raise ValueError("no changes found, choose --branch, --focus or --deep")
        reviewers = {
            name
            for name, pattern in ROUTES.items()
            if any(re.search(pattern, p, re.I) for p in paths)
        }
    log.info("reviewing %d paths with %s", len(paths), sorted(reviewers))
    result: dict[str, object] = {"ok": True, "paths": paths, "reviewers": sorted(reviewers)}
    if not args.report:
        return {**result, "phase": "plan"}
    data = json.loads(args.report.read_text(), object_pairs_hook=_unique)
    if not isinstance(data, dict) or data.keys() != reviewers:
        raise ValueError(f"expected one list for each of {sorted(reviewers)}")
    confirmed: list[dict[str, object]] = []
    hypotheses: list[dict[str, object]] = []
    for name, rows in data.items():
        if not isinstance(rows, list):
            raise ValueError(f"expected an array for {name}")
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError(f"invalid finding from {name}")
            _validate(root, row)
            target = confirmed if row["confidence"] == "confirmed" else hypotheses
            target.append({**row, "reviewer": name})
    return {
        **result,
        "phase": "report",
        "ok": not confirmed,
        "findings": confirmed,
        "hypotheses": hypotheses,
    }
