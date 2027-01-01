"""Debug evidence beside play reports: its contract, its limits and its import."""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from hashlib import sha256
from pathlib import Path

from godotkit.actions import Recording
from godotkit.report_events import MAX_ATTACHMENT, PNG_HEADER, Events
from godotkit.reports import Record, publish, read_bytes, read_record, save_record, token
from godotkit.reports import unique_fields as unique

log = logging.getLogger(__name__)

MAX_CONTEXT = 1024 * 1024
MAX_CHECKPOINT = 256 * 1024
MAX_FRAMES, MAX_ROWS = 36_000, 5_000
MAX_TEXT = 500
# Most entries each list of a context may hold.
LISTS = {"features": 50, "metrics": 120, "spikes": 50, "errors": 50, "commands": 200}
FIELDS = {"version", "report_id", "note_id", "build", "state", "state_hash", "history", *LISTS}
HISTORY = {"anchor", "scene", "seed", "frames", "rows", "truncated", "warnings"}
ERROR_TEXTS = ("kind", "message", "location", "script")


class EvidenceError(ValueError):
    """A refusal with a stable reason code beside its message."""

    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(detail)
        self.reason = reason


def parse_context(data: bytes) -> Record:
    try:
        value: object = json.loads(data, object_pairs_hook=unique)
    except (json.JSONDecodeError, UnicodeDecodeError, RecursionError) as error:
        raise ValueError(f"context is not readable JSON: {type(error).__name__}") from error
    if not isinstance(value, dict) or value.keys() != FIELDS:
        raise ValueError(f"context needs exactly the fields {sorted(FIELDS)}")
    validate(value)
    return value


def validate(context: Record) -> None:
    if type(context["version"]) is not int or context["version"] != 1:
        raise ValueError("unsupported context version")
    for name, limit in LISTS.items():
        rows = context[name]
        if not isinstance(rows, list) or len(rows) > limit:
            raise ValueError(f"{name} must be a list of at most {limit} entries")
    errors = context["errors"]
    if not isinstance(errors, list) or not all(_is_error(error) for error in errors):
        raise ValueError(f"errors need {ERROR_TEXTS} as text of at most {MAX_TEXT} characters")
    if not isinstance(context["state_hash"], str | None):
        raise ValueError("state_hash must be text or null")
    history = context["history"]
    if not isinstance(history, dict) or history.keys() - {"checkpoint"} != HISTORY:
        raise ValueError(f"history needs exactly the fields {sorted(HISTORY)}")
    _validate_history(history)


def recording(history: Record) -> Recording:
    """The history's rows as an actions recording, before any restore row."""
    rows, scene, frames = history["rows"], history["scene"], history["frames"]
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ValueError("history rows must be a list of objects")
    if len(rows) > MAX_ROWS:
        raise ValueError(f"history holds more than {MAX_ROWS} rows")
    if any("hash" in row or "click" in row for row in rows):
        raise ValueError("history rows are input changes and commands only")
    if not isinstance(scene, str | None) or (scene and not scene.startswith("res://")):
        raise ValueError("history scene must be a res:// path or null")
    if type(frames) is not int or not 0 <= frames <= MAX_FRAMES:
        raise ValueError(f"history frames must be 0 to {MAX_FRAMES}")
    named = ((f"history row {number}", row) for number, row in enumerate(rows, start=1))
    return Recording.from_rows(scene, frames, None, named)


class EvidenceStore:
    def __init__(self, events: Events) -> None:
        self._events = events
        self._inbox = events.inbox
        self.root = events.inbox.root / "evidence"

    def context(self, report_id: str) -> Record:
        try:
            self._events.require_report(report_id)
        except ValueError as error:
            raise EvidenceError("unknown_report", str(error)) from error
        path = self.root / report_id / "context.json"
        if not path.exists():
            raise EvidenceError("no_context", f"report {report_id} has no imported evidence")
        return parse_context(read_bytes(path, MAX_CONTEXT))

    def import_spool(self, spool: Path) -> Record:
        """Imports each folder on its own, so one bad file never hides the others."""
        source = spool / "evidence"
        if source.is_symlink() or self.root.is_symlink():
            raise ValueError("evidence folders must be local")
        counts = {True: 0, False: 0}
        rejected: list[Record] = []
        for folder in sorted(source.iterdir()) if source.is_dir() else ():
            for path, result in self._import_report(source, folder):
                if isinstance(result, bool):
                    counts[result] += 1
                    continue
                name = path.relative_to(source).as_posix()
                identity = sha256(f"evidence:{name}:{result}".encode()).hexdigest()
                rejection: Record = {"id": identity, "file": name, "detail": str(result)}
                save_record(self._inbox.root / "quarantine", rejection)
                rejected.append(rejection)
        log.info("evidence: %d new, %d known, %d rejected", *counts.values(), len(rejected))
        return {
            "evidence_imported": counts[True],
            "evidence_duplicate": counts[False],
            "evidence_rejected": rejected,
        }

    def _import_report(
        self, source: Path, folder: Path
    ) -> Iterator[tuple[Path, bool | ValueError]]:
        try:
            _require_folder(folder)
            self._events.require_report(folder.name)
        except ValueError as error:
            yield folder, error
            return
        yield from self._import_files(source, folder, folder.name, "")
        notes = folder / "notes"
        if notes.is_symlink():
            yield notes, ValueError("expected a local folder")
            return
        for note in sorted(notes.iterdir()) if notes.is_dir() else ():
            try:
                _require_folder(note)
                self._require_note(folder.name, note.name)
            except ValueError as error:
                yield note, error
                continue
            yield from self._import_files(source, note, folder.name, note.name)

    def _require_note(self, report_id: str, note_id: str) -> None:
        path = self._events.directory / f"{token(note_id)}.json"
        if not path.is_file() or read_record(path).get("report_id") != report_id:
            raise ValueError(f"report {report_id} has no note {note_id}")

    def _import_files(
        self, source: Path, folder: Path, report_id: str, note_id: str
    ) -> Iterator[tuple[Path, bool | ValueError]]:
        for name in ("context.json", "frame.png"):
            path = folder / name
            if not path.exists() and not path.is_symlink():
                continue
            try:
                if name == "context.json":
                    data = read_bytes(path, MAX_CONTEXT)
                    context = parse_context(data)
                    if (context["report_id"], context["note_id"]) != (report_id, note_id):
                        raise ValueError("context names another report or note than its folder")
                else:
                    data = read_bytes(path, MAX_ATTACHMENT)
                    if not data.startswith(PNG_HEADER):
                        raise ValueError("frame must be a PNG image")
                yield path, self._store(self.root / path.relative_to(source), data)
            except ValueError as error:
                yield path, error

    def _store(self, target: Path, data: bytes) -> bool:
        if publish(target, data):
            return True
        if read_bytes(target, MAX_ATTACHMENT) != data:
            raise ValueError("evidence differs from the copy already imported")
        return False


def _require_folder(folder: Path) -> None:
    token(folder.name)
    if folder.is_symlink() or not folder.is_dir():
        raise ValueError("expected a local folder")


def _is_error(error: object) -> bool:
    return isinstance(error, dict) and all(
        isinstance(error.get(key), str) and len(error[key]) <= MAX_TEXT for key in ERROR_TEXTS
    )


def _validate_history(history: Record) -> None:
    anchor, seed, checkpoint = history["anchor"], history["seed"], history.get("checkpoint")
    if anchor not in ("launch", "checkpoint"):
        raise ValueError("history anchor must be launch or checkpoint")
    if anchor == "checkpoint" and (
        not isinstance(checkpoint, str) or len(checkpoint.encode()) > MAX_CHECKPOINT
    ):
        raise ValueError(f"a checkpoint anchor needs checkpoint text of at most {MAX_CHECKPOINT} B")
    if seed is not None and type(seed) is not int:
        raise ValueError("history seed must be an integer or null")
    if type(history["truncated"]) is not bool or not isinstance(history["warnings"], list):
        raise ValueError("history needs truncated as a flag and warnings as a list")
    recording(history)
