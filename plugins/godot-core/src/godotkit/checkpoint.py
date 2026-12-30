"""Deterministic command traces for a game-owned .NET snapshot adapter."""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import math
import re
import subprocess
import tempfile
from pathlib import Path

from godotkit.contracts import Json
from godotkit.output import EXIT_FAILED, EXIT_OK, EXIT_REFUSED, emit

log = logging.getLogger(__name__)
NAME = re.compile(r"[\w-]+")
FAILURE = "last-failure"


def add_scenario_parser(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    scenario = commands.add_parser("scenario", help="exercise a deterministic .NET game adapter")
    actions = scenario.add_subparsers(dest="op", required=True)
    for op in ("run", "resume", "replay"):
        sub = actions.add_parser(op)
        sub.add_argument("--project", type=Path, default=Path.cwd())
        sub.add_argument("--adapter", type=Path, required=True, help="trusted .NET adapter DLL")
        sub.add_argument("--timeout", type=float, default=120, help="seconds per adapter call")
        if op == "replay":
            sub.add_argument("--last-failure", action="store_true", required=True)
        else:
            sub.add_argument("name")
        if op == "resume":
            sub.add_argument("--verify", action="store_true", help="also run from the start")


def _hash(value: object) -> str:
    return hashlib.sha256(json.dumps(value, allow_nan=False, sort_keys=True).encode()).hexdigest()


def _read(path: Path) -> dict[str, Json]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path}: expected an object")
    return data


def _label(value: object) -> str:
    if not isinstance(value, str) or not NAME.fullmatch(value) or value == FAILURE:
        raise ValueError(f"invalid checkpoint name {value!r}")
    return value


def _versioned(data: dict[str, Json]) -> bool:
    return type(data.get("version")) is int and data["version"] == 1


def _steps(spec: dict[str, Json]) -> list[dict[str, Json]]:
    steps = spec.get("steps")
    if type(spec.get("seed")) is not int or not _versioned(spec):
        raise ValueError("scenario needs version 1 and an integer seed")
    if not isinstance(steps, list) or not steps:
        raise ValueError("expected nonempty steps")
    names: set[str] = set()
    for i, step in enumerate(steps, 1):
        if not isinstance(step, dict) or set(step) - {"command", "expect", "checkpoint"}:
            raise ValueError(f"step {i}: invalid fields")
        for field in ("command", "expect") if "expect" in step else ("command",):
            if not isinstance(step.get(field), dict) or not step[field]:
                raise ValueError(f"step {i}: expected a nonempty {field} object")
        if "checkpoint" in step:
            name = _label(step["checkpoint"])
            if name in names:
                raise ValueError(f"duplicate checkpoint {name}")
            names.add(name)
    if not any("expect" in step for step in steps):
        raise ValueError("scenario needs at least one expectation")
    return steps


def _history(frames: list[dict[str, Json]]) -> list[str]:
    return [_hash([frame["tick"], frame["state"]]) for frame in frames]


class Trace:
    def __init__(self, args: argparse.Namespace) -> None:
        self.root = args.project.resolve()
        self.folder = self.root / ".godotkit/scenarios"
        self.adapter = args.adapter.resolve()
        self.timeout = args.timeout
        if self.adapter.suffix.lower() != ".dll" or not self.adapter.is_file():
            raise ValueError(f"expected an adapter DLL, got {self.adapter}")
        if not math.isfinite(self.timeout) or self.timeout <= 0:
            raise ValueError(f"invalid timeout {self.timeout}")
        self.saved: dict[str, Json] = {}
        if args.op != "run":
            key = FAILURE if args.op == "replay" else _label(args.name)
            self.saved = _read(self.folder / f"{key}.json")
            if (
                self.saved.pop("checksum", None) != _hash(self.saved)
                or self.saved.get("key") != key
            ):
                raise ValueError(f"corrupt record {key}")
        self.name = self.saved.get("scenario") if self.saved else args.name
        if not isinstance(self.name, str) or not all(
            NAME.fullmatch(p) for p in self.name.split("/")
        ):
            raise ValueError(f"invalid scenario {self.name!r}")
        self.path = self.root / "playtest/scenarios" / f"{self.name}.json"
        spec = _read(self.path)
        self.steps = _steps(spec)
        self.seed = spec["seed"]
        self.identity = self._identity()
        if self.saved:
            self._check_saved(args.op)

    def _check_saved(self, op: str) -> None:
        if self.saved.get("identity") != self.identity:
            raise ValueError("project, scenario or adapter build changed")
        index = self.saved.get("index")
        hashes = self.saved.get("hashes")
        tick = self.saved.get("tick")
        if type(index) is not int or not 1 <= index <= len(self.steps):
            raise ValueError(f"invalid stored step {index!r}")
        if type(tick) is not int or tick < 0 or _hash(self.saved.get("seed")) != _hash(self.seed):
            raise ValueError("invalid stored tick or seed")
        stop = index if op == "replay" else len(self.steps)
        if not isinstance(hashes, list) or len(hashes) != stop + 1:
            raise ValueError("incomplete frame history")
        if op == "resume" and self.steps[index - 1].get("checkpoint") != self.saved["key"]:
            raise ValueError("checkpoint label mismatch")
        state = self.saved.get("actual" if op == "replay" else "snapshot")
        if not isinstance(state, dict) or _hash([tick, state]) != hashes[index]:
            raise ValueError("stored state disagrees with frame history")

    def _identity(self) -> str:
        # A game can ship its simulation in a separate assembly beside the adapter.
        files = [self.path, self.adapter, *sorted(self.adapter.parent.glob("*.dll"))]
        return _hash(
            [(str(p), hashlib.sha256(p.read_bytes()).hexdigest()) for p in dict.fromkeys(files)]
        )

    def _invoke(self, start: int, stop: int) -> list[dict[str, Json]]:
        req = {
            "version": 1,
            "scenario": self.name,
            "seed": self.seed,
            "snapshot": self.saved["snapshot"] if start else None,
            "commands": [step["command"] for step in self.steps[start:stop]],
        }
        log.info("scenario %s steps %s through %s", self.name, start + 1, stop)
        result = subprocess.run(
            ["dotnet", self.adapter],
            cwd=self.root,
            input=json.dumps(req),
            text=True,
            capture_output=True,
            timeout=self.timeout,
            check=False,
        )
        if result.returncode:
            raise ValueError(f"adapter exited {result.returncode}: {result.stderr[-500:]}")
        data = json.loads(result.stdout)
        if not isinstance(data, dict) or not _versioned(data):
            raise ValueError("adapter must reply with version 1")
        frames = data.get("frames")
        if not isinstance(frames, list) or len(frames) != stop - start + 1:
            raise ValueError("adapter must return initial state and one frame per command")
        previous = -1
        for i, frame in enumerate(frames):
            if not isinstance(frame, dict) or not isinstance(frame.get("state"), dict):
                raise ValueError(f"frame {i}: missing state")
            if type(frame.get("tick")) is not int or frame["tick"] <= previous:
                raise ValueError(f"frame {i}: expected increasing ticks")
            if "screenshot" in frame and not isinstance(frame["screenshot"], str):
                raise ValueError(f"frame {i}: invalid screenshot path")
            previous = frame["tick"]
        if self.identity != self._identity():
            raise ValueError("inputs changed while the scenario ran")
        return frames

    def _save(self, key: str, record: dict[str, Json]) -> None:
        record.update(key=key, scenario=self.name, identity=self.identity, seed=self.seed)
        record["checksum"] = _hash(record)
        self.folder.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", dir=self.folder, delete=False) as tmp:
            json.dump(record, tmp)
        Path(tmp.name).replace(self.folder / f"{key}.json")

    def run(self, op: str, verify: bool) -> dict[str, Json]:
        replay = op == "replay"
        start = self.saved["index"] if op == "resume" else 0
        stop = self.saved["index"] if replay else len(self.steps)
        frames = self._invoke(start, stop)
        hashes = _history(frames)
        if self.saved and hashes != self.saved["hashes"][start:]:
            return {"reason": "drift", "scenario": self.name}
        if verify and _history(self._invoke(0, stop)) != self.saved["hashes"]:
            return {"reason": "drift", "scenario": self.name}
        for index in range(start + 1, stop + 1):
            step, frame = self.steps[index - 1], frames[index - start]
            wanted, state = step.get("expect", {}), frame["state"]
            if any(k not in state or _hash(state[k]) != _hash(v) for k, v in wanted.items()):
                failure = {
                    "reason": "assertion_failed",
                    "scenario": self.name,
                    "index": index,
                    "seed": self.seed,
                    "tick": frame["tick"],
                    "actual": state,
                    "expected": wanted,
                    "screenshot": frame.get("screenshot"),
                    "commands": [s["command"] for s in self.steps[:index]],
                    "reproduced": replay,
                }
                if not replay:
                    history = self.saved["hashes"] if start else hashes
                    self._save(FAILURE, {**failure, "hashes": history[: index + 1]})
                return failure
            if op == "run" and "checkpoint" in step:
                self._save(
                    step["checkpoint"],
                    {
                        "snapshot": state,
                        "tick": frame["tick"],
                        "index": index,
                        "hashes": hashes,
                    },
                )
        return {
            "reason": "drift" if replay else "ok",
            "scenario": self.name,
            "tick": frames[-1]["tick"],
            "steps": stop - start,
            "seed": self.seed,
        }


def scenario(args: argparse.Namespace) -> int:
    try:
        report = Trace(args).run(args.op, getattr(args, "verify", False))
    except (OSError, ValueError, subprocess.TimeoutExpired, RecursionError) as exc:
        log.error("scenario failed: %s", exc)
        emit({"cmd": "scenario", "ok": False, "reason": "refused", "detail": str(exc)})
        return EXIT_REFUSED
    ok = report["reason"] == "ok"
    emit({"cmd": "scenario", "ok": ok, **report})
    return EXIT_OK if ok else EXIT_FAILED
