"""Preview project-local instructions without running project tools."""

from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import os
import re
from pathlib import Path

from godotkit.output import EXIT_REFUSED, emit
from godotkit.profiles import IGNORED, PROFILE, discover, load_groups

TEMPLATE = Path(__file__).resolve().parents[2] / "data/guidance.md"
HOSTS = ("AGENTS.md", "CLAUDE.md")
START = "<!-- godotkit:begin "
END = "<!-- godotkit:end -->"
IMPORT = re.compile(r"^@(?:\./)?AGENTS\.md[ \t]*$", re.M)


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def survey(root: Path) -> set[Path]:
    files = set[Path]()
    for folder, dirs, names in os.walk(root):
        dirs[:] = sorted(set(dirs) - IGNORED - {".venv", "node_modules"})
        for name in names:
            path = Path(folder) / name
            if path.is_symlink():
                if name in (*HOSTS, "AGENTS.override.md", "project.godot"):
                    raise ValueError(f"linked instructions or project: {path}")
                continue
            files.add(path.relative_to(root))
    return files


def render(files: set[Path], game: Path, checks: list[str]) -> str:
    suffixes = {p.suffix for p in files}
    lines = [TEMPLATE.read_text().strip(), "", f"Game root: `{game}`."]
    if {".cs", ".csproj"} & suffixes:
        projects = sorted(str(p) for p in files if p.suffix == ".csproj")
        lines.append("C# rules stay independent of Godot nodes. Keep interop in adapters.")
        if projects:
            lines.append("Projects: " + ", ".join(f"`{p}`" for p in projects))
    if ".gd" in suffixes:
        lines.append("Use typed GDScript. Connect signals at scene boundaries and test re-entry.")
    if {".tres", ".res"} & suffixes:
        lines.append("Use typed Resources for reusable editor-authored definitions.")
    if any(
        p.suffix == ".json"
        and p.name not in (PROFILE, "godotkit.json", "architecture.json")
        and not p.name.startswith(".")
        for p in files
    ):
        lines.append(
            "For existing JSON content shared with simulation, map validated rows to typed values."
        )
    for path in sorted(files):
        if path.name in ("architecture.json", "DECISIONS.md", "GDD.md"):
            lines.append(f"Respect `{path}` before changing ownership or dependencies.")
    return "\n".join(
        lines + (checks or ["Gap: no confirmed test runner. Identify it before claiming coverage."])
    )


def commands(root: Path, files: set[Path]) -> list[str]:
    checks = []
    for profile in sorted(files):
        if profile.name == PROFILE:
            groups = load_groups(root / profile.parent)
            checks.append(
                f"Run `godotkit test --project '{profile.parent}' --full` for {', '.join(groups)}."
            )
        if profile.name == "godotkit.json":
            checks.append(
                f"Inspect `godotkit test --project '{profile.parent}' --list` and check counts."
            )
    if not checks:
        groups_found = discover(root)["groups"]
        if isinstance(groups_found, dict):
            for group in groups_found.values():
                if group["kind"] == "sdk":
                    checks.append(f"Run `dotnet test '{group['target']}'`.")
    return checks


def section(body: str) -> str:
    return f"{START}{digest(body)} -->\n{body}\n{END}"


def update(old: str, body: str) -> str:
    if "godotkit:" not in old:
        return old + ("\n\n" if old else "") + section(body) + "\n"
    before, _, rest = old.partition(START)
    tag, _, rest = rest.partition(" -->\n")
    current, sep, after = rest.partition("\n" + END)
    if not sep or old.count("godotkit:") != 2 or digest(current) != tag:
        raise ValueError("malformed or manually edited guidance block")
    return before + section(body) + after


def preview(root: Path, body: str, separate: bool) -> dict[str, str]:
    old = {
        name: (root / name).read_bytes().decode() if (root / name).exists() else ""
        for name in HOSTS
    }
    agents, claude = (text.replace("\r\n", "\n") for text in old.values())
    if re.search(r"^@(?:\./)?CLAUDE\.md", agents, re.M) or len(IMPORT.findall(claude)) > 1:
        raise ValueError("cyclic or duplicate instruction import")
    if separate and IMPORT.search(claude):
        raise ValueError("remove the existing AGENTS.md import before separating guides")
    if not separate and not IMPORT.search(claude):
        if (agents.strip() and not agents.startswith(START)) or "godotkit:" in claude:
            raise ValueError(
                "review both hosts and preview --separate to keep other instructions local"
            )
        claude += ("\n\n" if claude else "") + "@AGENTS.md\n"
    new = {
        "AGENTS.md": update(agents, body),
        "CLAUDE.md": update(claude, body) if separate else claude,
    }
    return {k: v.replace("\n", "\r\n") if "\r\n" in old[k] else v for k, v in new.items()}


def guidance(args: argparse.Namespace) -> int:
    try:
        project = args.project.resolve()
        root = next((p for p in (project, *project.parents) if (p / ".git").exists()), project)
        files = survey(root)
        games = [p.parent for p in files if p.name == "project.godot"]
        if len(games) != 1 or project not in (root, root / games[0]):
            raise ValueError(f"expected one game at this root, found {games}")
        guides = sorted(str(p) for p in files if p.name in (*HOSTS, "AGENTS.override.md"))
        if any(p.name == "AGENTS.override.md" for p in files):
            raise ValueError(f"review effective instruction overrides: {guides}")
        body = render(files, games[0], commands(root, files))
        proposed = preview(root, body, args.separate)
        diffs = {}
        for name, text in proposed.items():
            path = root / name
            old = path.read_bytes().decode() if path.exists() else ""
            if old != text:
                diffs[name] = "".join(
                    difflib.unified_diff(old.splitlines(True), text.splitlines(True), name, name)
                )
        token = digest(json.dumps([str(root), guides, proposed, diffs], sort_keys=True))
        emit({"ok": True, "root": str(root), "guides": guides, "diff": diffs, "approval": token})
        return 0
    except (OSError, ValueError) as error:
        emit({"ok": False, "detail": str(error)})
        return EXIT_REFUSED
