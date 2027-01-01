"""Offline intake and browsing of human play reports."""

from __future__ import annotations

import argparse
from pathlib import Path
from uuid import uuid4

from godotkit import report_context
from godotkit.locate import GodotNotFound
from godotkit.output import EXIT_OK, EXIT_REFUSED, EXIT_SETUP, emit
from godotkit.report_events import NOTE_FIELDS, Events
from godotkit.report_evidence import EvidenceError, EvidenceStore
from godotkit.report_summary import Analysis, add_parsers
from godotkit.reports import CONTEXT, Inbox, Record, now


def add_parser(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    report = commands.add_parser("report", help="manage local play reports")
    actions = report.add_subparsers(dest="report_action", required=True)
    add = actions.add_parser("add", help="save an observation")
    add.add_argument("text")
    add.add_argument("--source", choices=("cli", "chat"), default="cli")
    for name in CONTEXT:
        add.add_argument(f"--{name}")
    spool = actions.add_parser("import", help="import an explicitly paired game inbox")
    spool.add_argument("spool", type=Path)
    spool.add_argument("--evidence", action="store_true", help="also copy debug evidence")
    listing = actions.add_parser("list", help="list saved observations")
    note = actions.add_parser("note", help="annotate a saved observation")
    note.add_argument("id")
    note.add_argument("text")
    note.add_argument("--attach", type=Path, help="copy an explicitly chosen PNG")
    for name in NOTE_FIELDS[1:]:
        note.add_argument(f"--{name}")
    remove = actions.add_parser("remove-attachment", help="delete a copied PNG by note event ID")
    remove.add_argument("id")
    analysis = (*add_parsers(actions), *report_context.add_parsers(actions))
    for action in (add, spool, listing, note, remove, *analysis):
        action.add_argument("--project", type=Path, default=Path.cwd())
        action.add_argument("--project-id", required=action is spool)


def run(args: argparse.Namespace) -> int:
    result: Record = {"cmd": "report", "action": args.report_action, "ok": True}
    try:
        inbox = Inbox(args.project, args.project_id)
        events = Events(inbox)
        if args.report_action == "add":
            occurrence: Record = {
                "version": 1,
                "id": uuid4().hex,
                "project_id": inbox.require_project_id(),
                "captured_at": now(),
                "source": args.source,
                "text": args.text,
            }
            occurrence.update(
                {name: value for name in CONTEXT if (value := getattr(args, name)) is not None}
            )
            inbox.save(occurrence)
            result["id"] = occurrence["id"]
        elif args.report_action == "import":
            result.update(inbox.import_spool(args.spool))
            result.update(events.import_spool(args.spool))
            if args.evidence:
                result.update(EvidenceStore(events).import_spool(args.spool))
            result["ok"] = not any(
                result.get(key) for key in ("rejected", "events_rejected", "evidence_rejected")
            )
        elif args.report_action == "note":
            fields = {
                name: value for name in NOTE_FIELDS if (value := getattr(args, name)) is not None
            }
            result["event"] = events.note(args.id, fields, args.attach)
        elif args.report_action == "remove-attachment":
            events.remove_attachment(args.id)
            result["id"] = args.id
        elif args.report_action == "summary":
            result.update(Analysis(events).summary(args))
        elif args.report_action in {"group", "split", "status"}:
            result["event"] = Analysis(events).change(args)
        elif args.report_action in {"correlate", "propose-replay"}:
            result.update(report_context.run(args, EvidenceStore(events), inbox.list()))
        else:
            result["reports"] = inbox.list()
            result["events"] = events.list()
    except GodotNotFound as error:
        emit({**result, "ok": False, "reason": "no_godot", "detail": str(error)})
        return EXIT_SETUP
    except EvidenceError as error:
        result.update(ok=False, reason=error.reason, detail=str(error))
    except (ValueError, OSError) as error:
        result.update(ok=False, detail=str(error))
    emit(result)
    return EXIT_OK if result["ok"] else EXIT_REFUSED
