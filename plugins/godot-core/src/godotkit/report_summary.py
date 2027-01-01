"""Group and rank human observations without inferring reproduction or exposure."""

from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import date
from html import escape
from typing import TypedDict

from godotkit.report_events import Events
from godotkit.reports import Record, save_record, timestamp

STATES = (
    "inbox",
    "investigating",
    "planned",
    "awaiting verification",
    "verified",
    "deferred",
    "dismissed",
)
SEVERE = {"blocker", "data loss", "loss of progress", "progression blocker"}


class Group(TypedDict):
    id: str
    ids: list[str]
    observations: int
    known_sessions: int
    first_seen: str
    last_seen: str
    builds: list[str]
    impact: list[str]
    status: str
    reason: str
    recurrence: bool
    priority: str
    label: str


def add_parsers(
    actions: argparse._SubParsersAction[argparse.ArgumentParser],
) -> tuple[argparse.ArgumentParser, ...]:
    summary = actions.add_parser("summary", help="summarize human observations")
    summary.add_argument("--build")
    summary.add_argument("--since", type=date.fromisoformat)
    summary.add_argument("--until", type=date.fromisoformat)
    summary.add_argument("--subsystem")
    summary.add_argument("--category")
    summary.add_argument("--status", choices=STATES)
    status = actions.add_parser("status", help="set a group's status by occurrence ID")
    group = actions.add_parser("group", help="move an occurrence into another occurrence's group")
    split = actions.add_parser("split", help="move an occurrence into its own group")
    for action in (status, group, split):
        action.add_argument("id")
        action.add_argument("--reason", required=True)
    status.add_argument("value", choices=STATES)
    group.add_argument("target")
    return summary, status, group, split


class Analysis:
    def __init__(self, events: Events) -> None:
        self.events = events
        self.reports = {str(report["id"]): report for report in events.inbox.list()}
        self.history = events.list()
        self.membership = {report_id: report_id for report_id in self.reports}
        self.notes: dict[str, Record] = {}
        self.statuses: dict[str, Record] = {}
        for event in self.history:
            report_id = str(event["report_id"])
            if event["kind"] == "note":
                self.notes.setdefault(report_id, {}).update(event)
            elif event["kind"] == "group":
                self.membership[report_id] = str(event["value"])
            elif event["kind"] == "status":
                self.statuses[str(event["group"])] = event

    def change(self, args: argparse.Namespace) -> Record:
        if not args.reason.strip():
            raise ValueError("give a nonblank reason")
        if args.report_action == "status":
            event = self.events.event(args.id, "status")
            event.update(value=args.value, group=self.membership[args.id], reason=args.reason)
        else:
            event = self.events.event(args.id, "group")
            # Splitting the original member must leave its old group behind.
            target = str(event["id"])
            if args.report_action == "group":
                self.events.require_report(args.target)
                target = self.membership[args.target]
            event.update(value=target, reason=args.reason)
        save_record(self.events.directory, event)
        return event

    def summary(self, args: argparse.Namespace) -> Record:
        if args.since and args.until and args.since > args.until:
            raise ValueError("--since must be on or before --until")
        visible: dict[str, list[Record]] = defaultdict(list)
        members: dict[str, list[Record]] = defaultdict(list)
        hints: dict[tuple[str, ...], list[str]] = defaultdict(list)
        for report_id, report in self.reports.items():
            group = self.membership[report_id]
            item = {**report, **self.notes.get(report_id, {}), "id": report_id}
            members[group].append(item)
            if not matches(item, args):
                continue
            visible[group].append(item)
            hint = tuple(
                str(item.get(field, "")).strip().casefold()
                for field in ("subsystem", "scene", "action", "expected", "symptom")
            )
            if sum(bool(value) for value in hint) >= 2:
                hints[hint].append(report_id)
        groups: list[Group] = []
        for group, items in visible.items():
            status = self.statuses.get(group, {})
            recurrence = status.get("value") == "verified" and any(
                timestamp(item["captured_at"]) > timestamp(status["created_at"])
                for item in members[group]
            )
            state = "inbox" if recurrence else str(status.get("value", "inbox"))
            if args.status and state != args.status:
                continue
            first, last = items[0], items[-1]
            impacts = values(items, "impact")
            severe = any(impact.casefold() in SEVERE for impact in impacts)
            groups.append(
                {
                    "id": group,
                    "ids": [str(item["id"]) for item in items],
                    "observations": len(items),
                    "known_sessions": len(values(items, "session")),
                    "first_seen": str(first["captured_at"]),
                    "last_seen": str(last["captured_at"]),
                    "builds": values(items, "build"),
                    "impact": impacts,
                    "status": state,
                    "reason": str(status.get("reason", "")),
                    "recurrence": recurrence,
                    "priority": "severe" if severe else "standard",
                    "label": str(first.get("symptom", first.get("text", "Unannotated marker"))),
                }
            )
        groups.sort(
            key=lambda group: (group["priority"] != "severe", -group["observations"], group["id"])
        )
        shown = {report_id for group in groups for report_id in group["ids"]}
        suggestions = [
            sorted(report_id for report_id in ids if report_id in shown)
            for _, ids in sorted(hints.items())
        ]
        return {
            "groups": groups,
            "suggestions": [ids for ids in suggestions if len(ids) > 1],
            "markdown": markdown(groups),
        }


def values(items: list[Record], field: str) -> list[str]:
    return sorted({str(item[field]) for item in items if field in item})


def matches(item: Record, args: argparse.Namespace) -> bool:
    captured = date.fromisoformat(timestamp(item["captured_at"])[:10])
    return (
        (args.since is None or captured >= args.since)
        and (args.until is None or captured <= args.until)
        and all(
            (value := getattr(args, field)) is None or item.get(field) == value
            for field in ("build", "subsystem", "category")
        )
    )


def safe_text(value: str) -> str:
    text = escape(" ".join(value.split()))
    return text.translate({ord(char): "\\" + char for char in "\\`*_[]|!#"})


def markdown(groups: list[Group]) -> str:
    lines = [
        "# Human play reports",
        "",
        "Exposure unknown. Counts represent observations. Reproduction requires controlled runs.",
        "Severe impacts rank first, then observation count, then group ID.",
        "",
    ]
    for group in groups:
        label = safe_text(group["label"])
        ids = ", ".join(group["ids"])
        builds = safe_text(", ".join(group["builds"])) or "unknown"
        impact = safe_text(", ".join(group["impact"])) or "unknown"
        lines.extend(
            (
                f"## {label}",
                f"- {group['observations']} observations, {group['known_sessions']} known sessions",
                f"- Occurrences: {ids}",
                f"- Observed: {group['first_seen']} through {group['last_seen']}",
                f"- Builds: {builds}. Observed impact: {impact}.",
                f"- Status: {group['status']}.",
            )
        )
        if group["reason"]:
            lines.append(f"- Last triage reason: {safe_text(group['reason'])}")
        if group["recurrence"]:
            lines.append("- A new occurrence after verification reopened review.")
        lines.append("")
    return "\n".join(lines)
