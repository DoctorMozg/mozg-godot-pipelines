"""Shorten a failing command sequence while preserving its invariant identity."""

from __future__ import annotations

import argparse
import json
import logging
import subprocess
from pathlib import Path

from godotkit.measure import build_id, invoke
from godotkit.output import EXIT_FAILED, EXIT_REFUSED, emit

log = logging.getLogger(__name__)


def add_reproduce(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    parser = commands.add_parser("reproduce", help="repeat an invariant counterexample")
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--adapter", type=Path, required=True)
    parser.add_argument("--project", type=Path, default=Path.cwd())
    parser.add_argument("--timeout", type=float, default=120)


class Counterexample:
    def __init__(
        self, args: argparse.Namespace, request: dict[str, object], failure: dict[str, object]
    ) -> None:
        actions = failure.get("commands")
        if (
            not isinstance(actions, list)
            or not actions
            or not all(isinstance(a, str) and a.strip() for a in actions)
        ):
            raise ValueError("missing command trace")
        rules = request.get("invariants")
        if (
            not isinstance(rules, list)
            or failure.get("failure") not in rules
            or request.get("op") != "exercise"
            or type(request.get("seed")) is not int
        ):
            raise ValueError("invalid failure request")
        self.commands: list[str] = actions
        self.rule = failure["failure"]
        self.request = request
        self.args = args
        self.digest = failure.get("outcome")

    def replay(self, commands: list[str]) -> str | None:
        result = invoke(self.args.adapter, {**self.request, "commands": commands}, self.args)
        if (
            result.get("status") != "failed"
            or result.get("failure") != self.rule
            or result.get("commands") != commands
        ):
            return None
        digest = result.get("outcome")
        if not isinstance(digest, str) or not digest.strip():
            raise ValueError("failed replay needs an outcome digest")
        return digest

    def minimize(self) -> dict[str, object]:
        actions = self.commands
        digest = self.digest
        attempts = 0
        complete = True
        try:
            if not digest or self.replay(actions) != digest:
                raise ValueError("original failure diverged")
            width = max(1, len(actions) // 2)
            while width:
                changed = False
                for index in range(0, len(actions), width):
                    smaller = actions[:index] + actions[index + width :]
                    if not smaller:
                        continue
                    if attempts >= self.args.attempts:
                        complete = False
                        break
                    attempts += 1
                    replayed = self.replay(smaller)
                    if replayed is not None:
                        actions, digest = smaller, replayed
                        changed = True
                        break
                if not complete:
                    break
                if not changed:
                    width //= 2
            if self.replay(actions) != digest or self.replay(actions) != digest:
                raise ValueError("reduced trace diverged")
        except (OSError, ValueError, subprocess.TimeoutExpired) as error:
            log.warning("preserving original trace: %s", error)
            return {
                "verified": False,
                "complete": False,
                "attempts": attempts,
                "detail": str(error),
            }
        return {
            "verified": True,
            "complete": complete,
            "attempts": attempts,
            "commands": actions,
            "outcome": digest,
            "failure": self.rule,
        }


def reproduce(args: argparse.Namespace) -> int:
    try:
        data = json.loads(args.report.read_text())
        if not isinstance(data, dict) or data.get("reason") != "invariant_failed":
            raise ValueError("expected an invariant failure report")
        if data.get("build") != build_id(args.adapter):
            raise ValueError("the adapter changed, run the original seed again")
        request, results = data.get("request"), data.get("results")
        if not isinstance(request, dict) or not isinstance(results, list) or not results:
            raise ValueError("missing request or results")
        reduced = data.get("reduction")
        original = results[-1]
        if not isinstance(original, dict):
            raise ValueError("invalid original failure")
        chosen = original
        if isinstance(reduced, dict) and reduced.get("verified") is True:
            if reduced.get("failure") != original.get("failure"):
                raise ValueError("reduced failure disagrees with original")
            chosen = reduced
        trace = Counterexample(args, request, chosen)
        reproduced = bool(trace.digest) and trace.replay(trace.commands) == trace.digest
        if data["build"] != build_id(args.adapter):
            raise ValueError("the adapter changed during replay")
    except (ValueError, OSError, subprocess.TimeoutExpired) as error:
        log.error("replay refused: %s", error)
        emit({"cmd": "reproduce", "ok": False, "reason": "refused", "detail": str(error)})
        return EXIT_REFUSED
    emit(
        {
            "cmd": "reproduce",
            "ok": False,
            "reason": "invariant_failed" if reproduced else "drift",
            "seed": request["seed"],
            "failure": trace.rule,
            "reproduced": reproduced,
        }
    )
    return EXIT_FAILED
