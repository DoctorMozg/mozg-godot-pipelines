"""Sample playtest reports, logs and local evidence."""

import json
from copy import deepcopy
from pathlib import Path
from typing import Any

Json = dict[str, Any]

CONTEXT: Json = {
    "version": 1,
    "report_id": "r1",
    "note_id": "",
    "build": {"id": "1.2", "engine": "4.7.2", "debug": True},
    "features": ["debug"],
    "metrics": [],
    "spikes": [],
    "errors": [],
    "commands": [],
    "state": None,
    "state_hash": "h3",
    "history": {
        "anchor": "launch",
        "scene": "res://main.tscn",
        "seed": None,
        "frames": 3,
        "rows": [
            {"f": 1, "action": "walk", "pressed": True, "strength": 1.0},
            {"f": 2, "do": "wave.start", "args": {"wave": 2}},
        ],
        "truncated": False,
        "warnings": [],
    },
}
ERROR = {
    "kind": "error",
    "message": "Lost door 17",
    "location": "a.cpp:4",
    "script": "res://m.gd:9",
}


def error_log(message: str = "Lost door 99", script: str = "res://m.gd:9") -> str:
    return (
        f"ERROR: {message}\n   at: push_error (a.cpp:4)\n"
        f"   GDScript backtrace (most recent call first):\n       [0] open ({script})\n"
    )


class Spool:
    """A game's report folder: marks, notes and the evidence beside them."""

    def __init__(self, root: Path) -> None:
        self.root = root
        root.mkdir()

    def mark(self, folder: str = "r1", **changes: object) -> Path:
        record = {
            "version": 1,
            "id": folder,
            "project_id": "game",
            "captured_at": "2027-01-01T10:00:00Z",
            "source": "game",
            "marker": True,
            "scene": "res://main.tscn",
        }
        (self.root / f"{folder}.json").write_text(json.dumps(record))
        return self.evidence(folder, **changes)

    def note(self, report_id: str, note_id: str) -> Path:
        event = {
            "version": 1,
            "id": note_id,
            "project_id": "game",
            "report_id": report_id,
            "created_at": "2027-01-01T10:01:00Z",
            "kind": "note",
            "text": "stuck",
        }
        (self.root / "events").mkdir(exist_ok=True)
        (self.root / "events" / f"{note_id}.json").write_text(json.dumps(event))
        folder = self.root / "evidence" / report_id / "notes" / note_id
        return self._write(folder, {"report_id": report_id, "note_id": note_id})

    def evidence(self, folder: str, **changes: object) -> Path:
        return self._write(self.root / "evidence" / folder, {"report_id": folder, **changes})

    def _write(self, folder: Path, changes: Json) -> Path:
        context = deepcopy(CONTEXT)
        context["history"].update(changes.pop("history", {}))
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "context.json").write_text(json.dumps({**context, **changes}))
        return folder
