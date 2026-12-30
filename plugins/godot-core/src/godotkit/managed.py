"""Select reviewed test groups and share builds only within one batch."""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import sys
from contextlib import nullcontext
from dataclasses import replace
from fnmatch import fnmatchcase
from pathlib import Path

from godotkit.consolehost import ConsoleHost, console_host
from godotkit.coretest import Build, CoreRequest, CoreRunner, core_report
from godotkit.display import NoDisplay, find_display
from godotkit.importer import ImportRequest, ProjectImporter
from godotkit.locate import GodotLocator, GodotNotFound
from godotkit.logjudge import LogJudge
from godotkit.output import EXIT_FAILED, EXIT_OK, EXIT_REFUSED, EXIT_SETUP, emit
from godotkit.profiles import PROFILE, Group, load_groups
from godotkit.runner import GodotRunner, RunRequest
from godotkit.session import Watch, exclusive, record
from godotkit.testing import changed_since
from godotkit.worktree import GitError


def matches(path: str, pattern: str) -> bool:
    parts, rules = path.split("/"), pattern.split("/")

    def match(i: int, j: int) -> bool:
        if j == len(rules):
            return i == len(parts)
        if rules[j] == "**":
            return any(match(k, j + 1) for k in range(i, len(parts) + 1))
        return i < len(parts) and fnmatchcase(parts[i], rules[j]) and match(i + 1, j + 1)

    return match(0, 0)


def affected(groups: list[Group], changed: set[str]) -> list[Group]:
    names: set[str] = set()
    for path in changed:
        found = {g.name for g in groups if any(matches(path, p) for p in g.paths)}
        if (
            not found
            or Path(path).suffix.lower() in {".csproj", ".props", ".targets", ".sln", ".slnx"}
            or Path(path).name.lower() in {PROFILE, "global.json", "nuget.config"}
        ):
            return [replace(g, filter=None) for g in groups]
        names.update(found)
    return [g for g in groups if g.name in names]


class Batch:
    def __init__(self, dotnet: str, timeout: float, host: ConsoleHost | None) -> None:
        self.host = host
        self.dotnet = dotnet
        self.timeout = timeout
        self.builds: dict[tuple[Path, bool], Build] = {}
        self.engines: dict[Path, GodotRunner] = {}

    def run(self, group: Group) -> dict[str, object]:
        console = None
        if group.check and group.summary:
            console = (re.compile(group.check), re.compile(group.summary))
        request = CoreRequest(group.target, group.filter, console, self.timeout)
        runner = CoreRunner(self.dotnet, request, self.host)
        debug = group.kind == "scene"
        key = (group.target, debug)
        shared = key in self.builds
        if not shared:
            self.builds[key] = runner.build(debug=debug)
        build = self.builds[key]
        result = self._scene(group, build) if debug else core_report(runner.run(build))
        return {"name": group.name, "shared_build": shared, **result}

    def _scene(self, group: Group, build: Build) -> dict[str, object]:
        project = group.target.parent
        data: dict[str, object] = {
            "ok": False,
            "build_ms": build.duration_ms,
            "diagnostics": build.diagnostics,
        }
        if build.code != 0:
            return {
                **data,
                "reason": "build_failed",
                "output_tail": build.output.splitlines()[-20:],
            }
        if project not in self.engines:
            binary = GodotLocator(os.environ).locate()
            if "mono" not in binary.version.lower():
                raise ValueError("managed scenes require GODOT_BIN pointing to Godot .NET")
            engine = GodotRunner(binary)
            imported = ProjectImporter(engine).run(ImportRequest(project, self.timeout, True))
            if not imported.verdict.ok:
                return {**data, "reason": "import_failed", "detail": imported.result.output[-1500:]}
            self.engines[project] = engine
        display = find_display(os.environ) if group.native else None
        assert group.scene
        assert group.summary
        run = self.engines[project].run(RunRequest(project, (group.scene,), self.timeout, display))
        marker = re.compile(group.summary, re.MULTILINE)
        judge = LogJudge(marker) if marker.groupindex else LogJudge()
        verdict = judge.judge(run.output, run.exit_code, run.timed_out)
        reason = verdict.reason
        if verdict.ok and not marker.search(run.output):
            reason = "missing_summary"
        return {
            **data,
            "ok": reason == "ok",
            "reason": reason,
            "test_ms": round(run.duration_s * 1000, 2),
            "output_tail": [] if reason == "ok" else run.output.splitlines()[-20:],
        }


def _failures(path: Path) -> dict[str, bool]:
    if not path.exists():
        return {}
    raw = json.loads(path.read_text())
    if not isinstance(raw, dict) or not all(isinstance(b, bool) for b in raw.values()):
        raise ValueError(f"invalid failure list in {path}")
    return raw


def select(
    args: argparse.Namespace, groups: dict[str, Group], failed: dict[str, bool]
) -> list[Group]:
    if args.group is not None:
        if args.group not in groups:
            raise ValueError(f"unknown group {args.group!r}")
        return [groups[args.group]]
    if args.command == "dev" and not args.changed:
        return list(groups.values())
    if args.failed:
        return [
            replace(g, filter=None) if failed[g.name] else g
            for g in groups.values()
            if g.name in failed
        ]
    if args.full:
        return [replace(g, filter=None) for g in groups.values()]
    changed = args.changed
    if changed is None:
        changed = changed_since(args.project, args.since or "HEAD")
    paths = {p for p in changed if not p.startswith(".godotkit/")}
    return affected(list(groups.values()), paths)


def execute(args: argparse.Namespace, host: ConsoleHost | None) -> int:
    root = args.project.resolve()
    path = root / ".godotkit/failed.json"
    groups = load_groups(root)
    failed = {k: v for k, v in _failures(path).items() if k in groups}
    chosen = select(args, groups, failed)
    if not chosen:
        raise ValueError("no matching groups to run")
    if args.list:
        emit({"cmd": "test", "ok": True, "groups": [g.name for g in chosen]})
        return EXIT_OK
    dotnet = shutil.which("dotnet")
    if not dotnet:
        emit({"cmd": "test", "ok": False, "reason": "no_dotnet"})
        return EXIT_SETUP
    batch = Batch(dotnet, args.timeout, host)
    # A broad fallback strips filters, which can collapse several groups onto the same suite.
    runs: dict[Group, dict[str, object]] = {}
    rows: list[dict[str, object]] = []
    for group in chosen:
        key = replace(group, name="", paths=())
        if key in runs:
            row = {
                "name": group.name,
                "same_as": runs[key]["name"],
                "ok": runs[key]["ok"],
                "reason": runs[key]["reason"],
            }
        else:
            try:
                row = batch.run(group)
            except (OSError, ValueError, GodotNotFound, NoDisplay) as error:
                row = {
                    "name": group.name,
                    "ok": False,
                    "reason": "setup_failed",
                    "detail": str(error),
                }
            runs[key] = row
        rows.append(row)
    for g, row in zip(chosen, rows, strict=True):
        if not row["ok"]:
            failed[g.name] = failed.get(g.name, False) or g.filter is None
        elif g.filter is None or not failed.get(g.name):
            failed.pop(g.name, None)
    path.parent.mkdir(exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(failed, sort_keys=True))
    temp.replace(path)
    record(root, rows)
    ok = all(row["ok"] for row in rows)
    emit({"cmd": "test", "ok": ok, "ran": len(runs), "results": rows})
    return EXIT_OK if ok else EXIT_FAILED


def managed_test(args: argparse.Namespace) -> int:
    try:
        if args.require_run and args.list:
            raise ValueError("--require-run cannot be combined with --list")
        if not args.affected and (args.changed or args.since):
            raise ValueError("use --affected to specify changed files")
        if args.log_dir or args.native:
            raise ValueError("use native in the managed scene profile; logs are in results")
        watch = Watch(args.project) if args.command == "dev" and not args.once else None
        host_mode = args.command == "dev" and args.host
        if not math.isfinite(args.timeout) or args.timeout <= 0:
            raise ValueError("--timeout must be positive")
        with console_host(args.timeout) if host_mode else nullcontext() as host:
            while True:
                with nullcontext() if args.list else exclusive(args.project.resolve()):
                    status = execute(args, host)
                if watch is None or status == EXIT_SETUP:
                    return status
                sys.stdout.flush()
                args.changed = watch.next_edit()
    except KeyboardInterrupt:
        return 130
    except (ValueError, OSError, GitError, GodotNotFound, NoDisplay) as error:
        emit({"cmd": "test", "ok": False, "reason": "refused", "detail": str(error)})
        return EXIT_REFUSED
