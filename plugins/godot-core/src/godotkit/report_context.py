"""Suggests related reports and turns a report's session history into a replay proposal."""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import tempfile
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

from godotkit.actions import Gesture, Recording
from godotkit.locate import GodotLocator
from godotkit.oracle import normalize
from godotkit.replay import ReplayProbe, ReplayRequest
from godotkit.report_evidence import EvidenceError, EvidenceStore, recording
from godotkit.reports import Record
from godotkit.runner import GodotRunner, RunRequest, RunResult

log = logging.getLogger(__name__)

RESTORE = "__debug_restore"
# What evidence.gd writes in place of private arguments and home folders.
REDACTED, HOME = "<redacted>", "<home>"
ATTEMPTS = 2
MAX_SPIKES = 5
HOME_PATH = re.compile(r"(?:/home/|/Users/|[A-Za-z]:[\\/]+Users[\\/]+)[^/\\\s\"':]+")
ERROR_LINE = re.compile(r"^(?:[A-Z]+ )?ERROR: (?P<text>.*)$")
ENGINE_AT = re.compile(r"^\s+at: .*\((?P<at>[^()]*:\d+)\)$")
SCRIPT_AT = re.compile(r"^\s+\[0\] .*\((?P<at>[^()]*:\d+)\)$")


def add_parsers(
    actions: argparse._SubParsersAction[argparse.ArgumentParser],
) -> tuple[argparse.ArgumentParser, ...]:
    correlate = actions.add_parser("correlate", help="suggest reports of one error in one scene")
    propose = actions.add_parser("propose-replay", help="write a replay from a report's evidence")
    propose.add_argument("id")
    propose.add_argument("--run", action="store_true", help="replay it twice and compare")
    propose.add_argument("--timeout", type=float, default=300.0, help="seconds per replay")
    return correlate, propose


class SeenError(NamedTuple):
    """An error without the numbers that change between runs, and where it was raised."""

    message: str
    location: str


@dataclass(frozen=True)
class Proposal:
    recording: Recording
    error: SeenError | None

    @property
    def criterion(self) -> Record | None:
        if self.error is not None:
            return {"kind": "error", **self.error._asdict()}
        hashes = self.recording.hashes
        return {"kind": "state", "hash": next(iter(hashes.values()))} if hashes else None


class _LoggedRunner(GodotRunner):
    """Keeps the last log: script locations are in backtraces, which a verdict leaves out."""

    output = ""

    def run(self, request: RunRequest) -> RunResult:
        result = super().run(request)
        self.output = result.output
        return result


def expected_error(context: Record) -> SeenError | None:
    """The latest engine or script error; its presence makes this an error report."""
    errors = context["errors"]
    assert isinstance(errors, list)
    engine = [error for error in errors if error["kind"] != "managed_exception"]
    if not engine:
        return None
    last = engine[-1]
    return SeenError(normalize(last["message"]), last["script"] or last["location"])


def logged_errors(output: str) -> set[SeenError]:
    """Every error of a log, once per location it names: the engine's and the script's."""
    found: set[SeenError] = set()
    message = None
    for line in output.splitlines():
        if error := ERROR_LINE.match(line):
            message = normalize(_without_home(error["text"]))
        elif message and (place := ENGINE_AT.match(line) or SCRIPT_AT.match(line)):
            found.add(SeenError(message, _without_home(place["at"])))
        elif line.startswith("WARNING:"):
            message = None
    return found


def propose(context: Record) -> Proposal:
    history = context["history"]
    assert isinstance(history, dict)
    made = recording(history)
    if history["truncated"]:
        raise EvidenceError("insufficient_history", "the history outgrew its limit")
    private = json.dumps([history["rows"], history.get("checkpoint")])
    if REDACTED in private or HOME in private:
        raise EvidenceError("redacted_input", "the history holds a private argument or home path")
    done = made.frames or 0
    restore = _restore(history)
    # A call after the last tick needs one more frame, and the captured hash already shows it.
    last = max([done, *(call.frame for call in made.gestures)])
    if last == 0 and restore is None:
        raise EvidenceError("insufficient_history", "the report was made before the first tick")
    shift = 0 if restore is None else 1
    value = context["state_hash"]
    hashes = {done + shift: str(value)} if value and last == done else {}
    return Proposal(
        Recording(
            made.scene,
            last + shift,
            None,
            tuple((act[0] + shift, *act[1:]) for act in made.acts),
            hashes,
            (
                *(() if restore is None else (restore,)),
                *(Gesture(c.frame + shift, c.kind, c.target, c.args) for c in made.gestures),
            ),
        ),
        expected_error(context),
    )


def correlate(store: EvidenceStore, reports: list[Record]) -> list[Record]:
    """Reports that share a scene and an error, as suggestions; nothing is grouped."""
    alike: dict[tuple[str, SeenError], dict[str, list[object]]] = defaultdict(dict)
    for report in reports:
        report_id = str(report["id"])
        try:
            context = store.context(report_id)
        except EvidenceError:
            continue
        error = expected_error(context)
        if error is not None and "scene" in report:
            spikes = context["spikes"]
            assert isinstance(spikes, list)
            alike[str(report["scene"]), error][report_id] = spikes[-MAX_SPIKES:]
    return [
        {"ids": sorted(spikes), "scene": scene, "error": error._asdict(), "spikes": spikes}
        for (scene, error), spikes in sorted(alike.items())
        if len(spikes) > 1
    ]


def write(path: Path, made: Recording) -> None:
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError(f"proposals must be local files: {path}")
    if not path.exists():
        made.write(path)
        return
    with tempfile.TemporaryDirectory() as folder:
        fresh = Path(folder) / path.name
        made.write(fresh)
        if fresh.read_bytes() != path.read_bytes():
            raise EvidenceError("edited_proposal", f"{path} was edited; move or delete it first")


def confirm(project: Path, proposal: Proposal, timeout_s: float) -> Record:
    """Two independent replays; an error in the first never skips the second."""
    if proposal.criterion is None:
        return {"status": "proposed", "reason": "no_criterion", "attempts": []}
    runner = _LoggedRunner(GodotLocator(os.environ).locate())
    made = proposal.recording
    frames = made.frames or 1
    request = ReplayRequest(
        project, frames, frames, 1, made.scene, recording=made, timeout_s=timeout_s
    )
    attempts: list[Record] = []
    reason = "ok"
    for number in range(1, ATTEMPTS + 1):
        outcome = ReplayProbe(runner).run(request)
        if proposal.error is None:
            matched, failure = outcome.ok, outcome.reason
        else:
            matched = proposal.error in logged_errors(runner.output)
            failure = "error_not_reproduced"
        log.info("proposal attempt %d: %s, matched %s", number, outcome.reason, matched)
        attempts.append({"matched": matched, "reason": outcome.reason})
        if not matched and reason == "ok":
            reason = failure
    status = "confirmed" if reason == "ok" else "proposed"
    return {"status": status, "reason": reason, "attempts": attempts}


def run(args: argparse.Namespace, store: EvidenceStore, reports: list[Record]) -> Record:
    if args.report_action == "correlate":
        return {"suggestions": correlate(store, reports)}
    proposal = propose(store.context(args.id))
    path = store.root.parent / "proposals" / f"{args.id}.jsonl"
    write(path, proposal.recording)
    result: Record = {
        "id": args.id,
        "proposal": path.relative_to(args.project).as_posix(),
        "criterion": proposal.criterion,
        "status": "proposed",
    }
    if args.run:
        result.update(confirm(args.project.resolve(), proposal, args.timeout))
    return result


def _restore(history: Record) -> Gesture | None:
    if history["anchor"] == "checkpoint":
        setup: Record = {"id": "checkpoint.load", "args": {"data": history["checkpoint"]}}
    elif history["seed"] is not None:
        setup = {"id": "seed.set", "args": {"seed": history["seed"]}}
    else:
        return None
    return Gesture(1, "do", RESTORE, setup)


def _without_home(text: str) -> str:
    home = str(Path.home())
    if len(home) > 3:
        text = text.replace(home, HOME)
    return HOME_PATH.sub(HOME, text)
