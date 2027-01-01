"""Dated notes and explicit local evidence."""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from godotkit.reports import (
    Inbox,
    Record,
    now,
    publish,
    read_bytes,
    read_record,
    save_record,
    timestamp,
    token,
)

NOTE_FIELDS = ("text", "expected", "actual", "category", "impact", "subsystem", "action", "symptom")
EVENT_FIELDS = {"version", "id", "project_id", "report_id", "created_at", "kind"}
PNG_HEADER = b"\x89PNG\r\n\x1a\n"
MAX_ATTACHMENT = 8 * 1024 * 1024


class Events:
    def __init__(self, inbox: Inbox) -> None:
        self.inbox = inbox
        self.directory = inbox.root / "events"

    def validate_event(self, event: Record) -> None:
        if type(event.get("version")) is not int or event["version"] != 1:
            raise ValueError("unsupported report event version")
        token(event.get("id"))
        token(event.get("report_id"))
        timestamp(event.get("created_at"))
        if event.get("project_id") != self.inbox.require_project_id():
            raise ValueError("event belongs to a different project")

    def validate_note(self, event: Record, *, local: bool = False) -> None:
        self.validate_event(event)
        allowed = EVENT_FIELDS | set(NOTE_FIELDS)
        if local:
            allowed.add("attachment_state")
        if event.get("kind") != "note" or event.keys() - allowed or "text" not in event:
            raise ValueError("expected a supported note event with text")
        for field in NOTE_FIELDS:
            if field in event and (
                not isinstance(event[field], str) or not str(event[field]).strip()
            ):
                raise ValueError(f"{field} must be nonblank text")

    def require_report(self, report_id: object) -> None:
        path = self.inbox.root / "occurrences" / (token(report_id) + ".json")
        if not path.is_file():
            raise ValueError(f"unknown occurrence {report_id}")

    def event(self, report_id: str, kind: str) -> Record:
        self.require_report(report_id)
        return {
            "version": 1,
            "id": uuid4().hex,
            "project_id": self.inbox.require_project_id(),
            "report_id": report_id,
            "created_at": now(),
            "kind": kind,
        }

    def note(self, report_id: str, fields: Record, attachment: Path | None) -> Record:
        event = {**self.event(report_id, "note"), **fields}
        self.validate_note(event)
        if attachment is not None:
            try:
                data = read_bytes(attachment, MAX_ATTACHMENT)
                if not data.startswith(PNG_HEADER):
                    raise ValueError("attachment must be a PNG image")
                if not publish(self.attachment_path(event["id"]), data):
                    raise ValueError("attachment ID already exists")
                event["attachment_state"] = "saved"
            except (ValueError, OSError):
                event["attachment_state"] = "unavailable"
        save_record(self.directory, event)
        return event

    def attachment_path(self, event_id: object) -> Path:
        return self.inbox.root / "attachments" / (token(event_id) + ".png")

    def remove_attachment(self, event_id: str) -> None:
        event = read_record(self.directory / (token(event_id) + ".json"))
        self.validate_note(event, local=True)
        self.attachment_path(event_id).unlink(missing_ok=True)

    def list(self) -> list[Record]:
        events = []
        for path in sorted(self.directory.glob("*.json")):
            event = read_record(path)
            self.validate_event(event)
            if event["id"] != path.stem:
                raise ValueError(f"event ID does not match filename {path.name}")
            if event.get("kind") == "note":
                self.validate_note(event, local=True)
            if (
                event.get("attachment_state") == "saved"
                and not self.attachment_path(event["id"]).is_file()
            ):
                event["attachment_state"] = "removed"
            events.append(event)
        return sorted(events, key=lambda item: (timestamp(item["created_at"]), str(item["id"])))

    def import_spool(self, spool: Path) -> Record:
        imported = duplicate = 0
        rejected: list[Record] = []
        directory = spool / "events"
        if directory.is_symlink():
            raise ValueError("spool events directory must be local")
        for path in sorted(directory.glob("*.json")):
            try:
                event = read_record(path)
                self.validate_note(event)
                if path.stem != event["id"]:
                    raise ValueError("event ID does not match filename")
                self.require_report(event["report_id"])
                if save_record(self.directory, event):
                    imported += 1
                else:
                    duplicate += 1
            except ValueError as error:
                detail = str(error)
                identity = sha256(f"event:{path.name}:{detail}".encode()).hexdigest()
                rejection: Record = {"id": identity, "file": path.name, "detail": detail}
                save_record(self.inbox.root / "quarantine", rejection)
                rejected.append(rejection)
        return {
            "events_imported": imported,
            "events_duplicate": duplicate,
            "events_rejected": rejected,
        }
