"""Durable local inbox for human observations."""

from __future__ import annotations

import json
import math
import os
import re
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4

Record = dict[str, object]
MAX_RECORD = 65536
TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
CONTEXT = ("session", "build", "scene", "platform", "renderer", "checkpoint", "subsystem")


def token(value: object) -> str:
    if not isinstance(value, str) or not TOKEN.fullmatch(value):
        raise ValueError("report identifiers must be safe tokens of at most 64 characters")
    return value


def now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def timestamp(value: object) -> str:
    if not isinstance(value, str) or not value.endswith("Z") or "T" not in value:
        raise ValueError("timestamp must be an ISO 8601 UTC value ending in Z")
    return datetime.fromisoformat(value).isoformat()


def read_bytes(path: Path, limit: int) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"expected a regular file at {path}")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"file exceeds {limit} bytes: {path}")
    return data


def read_record(path: Path) -> Record:
    value: object = json.loads(read_bytes(path, MAX_RECORD), object_pairs_hook=unique_fields)
    if not isinstance(value, dict):
        raise ValueError("expected a JSON object")
    return dict(value)


def unique_fields(pairs: list[tuple[str, object]]) -> Record:
    result: Record = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate field {key}")
        result[key] = value
    return result


def publish(path: Path, data: bytes) -> bool:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent) as temporary:
        temporary.write(data)
        temporary.flush()
        os.fsync(temporary.fileno())
        try:
            os.link(temporary.name, path)
        except FileExistsError:
            return False
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    return True


def save_record(directory: Path, record: Record) -> bool:
    path = directory / (token(record.get("id")) + ".json")
    data = json.dumps(record, ensure_ascii=True, allow_nan=False, sort_keys=True).encode()
    if len(data) > MAX_RECORD:
        raise ValueError("record exceeds the inbox size limit")
    stored = publish(path, data + b"\n") if len(data) < MAX_RECORD else publish(path, data)
    if not stored and read_record(path) != record:
        raise ValueError(f"conflicting report record {path.stem}")
    return stored


def validate(record: Record, project_id: str) -> None:
    if type(record.get("version")) is not int or record["version"] != 1:
        raise ValueError("unsupported report version")
    token(record.get("id"))
    if record.get("project_id") != project_id:
        raise ValueError("report belongs to a different project")
    timestamp(record.get("captured_at"))
    if record.get("source") not in ("chat", "cli", "game"):
        raise ValueError("unknown report source")
    if "marker" in record and type(record["marker"]) is not bool:
        raise ValueError("marker must be boolean")
    note = record.get("text")
    if "text" in record and (not isinstance(note, str) or not note.strip()):
        raise ValueError("report text must be nonblank")
    if "text" not in record and record.get("marker") is not True:
        raise ValueError("report needs text or a marker")
    for field in CONTEXT:
        if field in record and (
            not isinstance(record[field], str) or not str(record[field]).strip()
        ):
            raise ValueError(f"{field} must be nonblank text")
    elapsed = record.get("game_time")
    if "game_time" in record and (
        not isinstance(elapsed, (int, float))
        or isinstance(elapsed, bool)
        or (isinstance(elapsed, float) and not math.isfinite(elapsed))
        or elapsed < 0
    ):
        raise ValueError("game_time must be a finite nonnegative number")
    seed = record.get("seed")
    if "seed" in record and (type(seed) is not int and not isinstance(seed, str)):
        raise ValueError("seed must be an integer or string")
    allowed = {
        "version",
        "id",
        "project_id",
        "captured_at",
        "source",
        "text",
        "marker",
        "seed",
        "game_time",
        *CONTEXT,
    }
    if record.keys() - allowed:
        raise ValueError("unexpected report fields")


class Inbox:
    def __init__(self, project: Path, project_id: str | None) -> None:
        if not (project / "project.godot").is_file():
            raise ValueError(f"project.godot is missing in {project}")
        self.root = project / ".godotkit" / "reports"
        if self.root.is_symlink() or self.root.parent.is_symlink():
            raise ValueError("report inbox must be inside the project")
        pairing = self.root / "project-id"
        if project_id is not None:
            project_id = token(project_id)
            publish(self.root / ".gitignore", b"*\n!.gitignore\n")
            publish(pairing, project_id.encode())
        self.project_id = token(read_bytes(pairing, 64).decode()) if pairing.exists() else None
        if project_id is not None and self.project_id != project_id:
            raise ValueError("project inbox is already paired with a different project ID")

    def require_project_id(self) -> str:
        if self.project_id is None:
            raise ValueError("specify --project-id to pair the report inbox")
        return self.project_id

    def save(self, occurrence: Record) -> bool:
        validate(occurrence, self.require_project_id())
        return save_record(self.root / "occurrences", occurrence)

    def list(self) -> list[Record]:
        reports = []
        for path in sorted((self.root / "occurrences").glob("*.json")):
            record = read_record(path)
            validate(record, self.require_project_id())
            if path.stem != record["id"]:
                raise ValueError(f"record ID does not match filename {path.name}")
            reports.append(record)
        return sorted(reports, key=lambda item: (timestamp(item["captured_at"]), str(item["id"])))

    def import_spool(self, spool: Path) -> Record:
        if not spool.is_dir() or spool.is_symlink():
            raise ValueError(f"invalid report spool directory: {spool}")
        imported = duplicate = 0
        rejected: list[Record] = []
        for path in sorted(spool.glob("*.json")):
            try:
                record = read_record(path)
                if path.stem != record.get("id"):
                    raise ValueError("record ID does not match filename")
                if self.save(record):
                    imported += 1
                else:
                    duplicate += 1
            except ValueError as error:
                rejection: Record = {"id": uuid4().hex, "file": path.name, "detail": str(error)}
                save_record(self.root / "quarantine", rejection)
                rejected.append(rejection)
        return {"imported": imported, "duplicate": duplicate, "rejected": rejected}
