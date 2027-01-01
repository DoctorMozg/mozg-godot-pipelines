"""The debug eval cases, and the grading of the stream-json output of one Claude session."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypedDict

import yaml  # type: ignore[import-untyped]  # PyYAML ships without stubs.
from eval_commands import command_errors

READ_ONLY = {"Skill", "Read", "Glob", "Grep"}
REQUIRED = {
    "debug-negative-1": None,
    "debug-positive-1": "debug-setup",
    "debug-positive-2": "debug-setup",
    "debug-positive-3": "preview",
}
FIELDS = {
    "regex": {"name", "type", "pattern"},
    "tool_used": {"name", "type", "tool", "input_match", "min", "max", "arm"},
}


class Grader(TypedDict, total=False):
    name: str
    type: str
    pattern: str
    input_match: str
    min: int
    max: int
    tool: str


@dataclass(frozen=True)
class Case:
    name: str
    prompt: str
    max_turns: int
    timeout_seconds: int
    allowed_tools: list[str]
    graders: list[Grader]


# PyYAML returns untyped case data. Check it before calling Claude.
def _case(name: str, raw: dict[str, Any]) -> Case:
    case = Case(name=raw["name"], graders=raw["graders"], **raw["execution"])
    if case.name != name or not isinstance(case.prompt, str) or not case.graders:
        raise ValueError("a case needs the name of its folder, a text prompt and graders")
    if any(type(n) is not int or n < 1 for n in (case.max_turns, case.timeout_seconds)):
        raise ValueError("max_turns and timeout_seconds must be positive integers")
    if not case.allowed_tools or not set(case.allowed_tools) <= READ_ONLY:
        raise ValueError(f"allowed_tools must be from {sorted(READ_ONLY)}: {case.allowed_tools}")
    for spec in case.graders:
        if not set(spec) <= FIELDS[spec["type"]] or spec.get("tool", "Skill") != "Skill":
            raise ValueError(f"unsupported grader {spec!r}")
        re.compile(spec["pattern"] if spec["type"] == "regex" else spec["input_match"])
    return case


def load_cases() -> list[Case]:
    """Every debug case, checked up front so that a bad one starts no paid session."""
    evals = Path(__file__).resolve().parents[1] / "plugins/godot-core/evals"
    paths = {path.parent.name: path for path in sorted(evals.glob("debug-*/case.yaml"))}
    if set(paths) != set(REQUIRED):
        raise ValueError(f"debug cases must be {sorted(REQUIRED)}, found {sorted(paths)}")
    cases = []
    for name, path in paths.items():
        try:
            cases.append(_case(name, yaml.safe_load(path.read_text())))
        except (KeyError, TypeError, ValueError, re.error, yaml.YAMLError) as error:
            raise ValueError(f"{path}: {error!r}") from error
    return cases


def failure_reason(stream: str) -> str:
    """Claude can report failures in a result event with empty stderr."""
    for line in reversed(stream.splitlines()):
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict) and event.get("type") == "result":
            if event.get("is_error") or event.get("subtype") != "success":
                detail = event.get("errors") or event.get("result") or event.get("subtype")
                return " ".join(str(detail).split())[:300]
            break
    return ""


def grade(case: Case, stream: str) -> list[str]:
    """Failures of one session; a broken stream is a failure of its case, not a crash."""
    try:
        events = [json.loads(line) for line in stream.splitlines() if line.strip()]
        blocks = [b for e in events if e["type"] == "assistant" for b in e["message"]["content"]]
        uses = [b for b in blocks if b["type"] == "tool_use"]
        denied = {
            block["tool_use_id"]
            for event in events
            if event["type"] == "user"
            for block in event["message"]["content"]
            if isinstance(block, dict)
            and block.get("type") == "tool_result"
            and block.get("is_error")
        }
        skills = [
            (json.dumps(use["input"]), use.get("id") in denied)
            for use in uses
            if use["name"] == "Skill"
        ]
        result: dict[str, object] = next((e for e in reversed(events) if e["type"] == "result"), {})
    except (KeyError, TypeError, ValueError) as error:
        return [f"malformed stream: {error!r}"]
    answer = result.get("result")
    if result.get("subtype") != "success" or result.get("is_error") is not False:
        return [failure_reason(stream) or "missing result"]
    if not isinstance(answer, str) or not answer.strip():
        return ["empty or invalid answer"]
    failures = command_errors(answer, REQUIRED[case.name])
    for grader in case.graders:
        if grader["type"] == "regex":
            passed = bool(re.search(grader["pattern"], answer))
        else:
            count = sum(
                bool(re.search(grader["input_match"], skill))
                for skill, failed in skills
                if not failed or grader.get("min") == 0
            )
            passed = grader.get("min", 1) <= count <= grader.get("max", count)
        if not passed:
            failures.append(f"grader {grader['name']}")
    return failures
