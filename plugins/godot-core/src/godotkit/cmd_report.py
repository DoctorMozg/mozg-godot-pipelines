"""Offline intake and browsing of human play reports."""

from __future__ import annotations

import argparse
from pathlib import Path
from uuid import uuid4

from godotkit.output import EXIT_OK, EXIT_REFUSED, emit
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
    listing = actions.add_parser("list", help="list saved observations")
    for action in (add, spool, listing):
        action.add_argument("--project", type=Path, default=Path.cwd())
        action.add_argument("--project-id", required=action is spool)


def run(args: argparse.Namespace) -> int:
    result: Record = {"cmd": "report", "action": args.report_action, "ok": True}
    try:
        inbox = Inbox(args.project, args.project_id)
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
            result["ok"] = not result["rejected"]
        else:
            result["reports"] = inbox.list()
    except (ValueError, OSError) as error:
        result.update(ok=False, detail=str(error))
    emit(result)
    return EXIT_OK if result["ok"] else EXIT_REFUSED
