"""Preview project-local instructions without running project tools."""

from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import logging
import os
import re
import tempfile
from pathlib import Path

from godotkit.debug_config import DebugError, checked_required
from godotkit.output import EXIT_REFUSED, emit
from godotkit.profiles import IGNORED, PROFILE, discover, load_groups
from godotkit.testing import EntryCatalog

LOG = logging.getLogger(__name__)
DATA = Path(__file__).resolve().parents[2] / "data"
# The SessionStart hook prints the routing file too, so it stays separate.
TEMPLATES = (DATA / "guidance.md", DATA / "debug-routing.md")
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


def debug_tools(root: Path, game: Path, files: set[Path]) -> list[str]:
    config = game / "godotkit.json"
    if config not in files:
        return []
    try:
        data = json.loads((root / config).read_text())
        if not isinstance(data, dict):
            raise ValueError("expected an object")
    except ValueError as error:
        raise ValueError(f"cannot read {config}: {error}") from error
    if "debug" not in data:
        return []
    debug = data["debug"]
    required = debug.get("required") if isinstance(debug, dict) else None
    try:
        required = checked_required(required)
    except DebugError as error:
        raise ValueError(f"{config}: {error}") from error
    LOG.info("guidance names %d required debug tools from %s", len(required), config)
    names = ", ".join(f"`{name}`" for name in required)
    return [
        f"Required debug tools: {names}. Keep their adapters under `res://debug/` working.",
        f"Run `godotkit debug-check --project '{game}'` after changing them; the gate runs it too.",
    ]


def render(files: set[Path], game: Path, checks: list[str]) -> str:
    suffixes = {p.suffix for p in files}
    guide = "\n\n".join(path.read_text().strip() for path in TEMPLATES)
    lines = [guide, "", f"Game root: `{game}`."]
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
        if profile.name == "project.godot" and any(
            not entry.skip for entry in EntryCatalog(root / profile.parent).entries()
        ):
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


def read(root: Path) -> dict[str, str]:
    for name in HOSTS:
        path = root / name
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise ValueError(f"expected ordinary instruction file: {path}")
    return {
        name: (root / name).read_bytes().decode() if (root / name).exists() else ""
        for name in HOSTS
    }


def publish(root: Path, old: dict[str, str], new: dict[str, str]) -> None:
    with tempfile.TemporaryDirectory(dir=root) as scratch:
        staged = Path(scratch)
        paths = [root / name for name in HOSTS if new[name] != old[name]]
        saved: dict[Path, Path] = {}
        for path in paths:
            temp = staged / path.name
            temp.write_bytes(new[path.name].encode())
            if path.exists():
                saved[path] = temp.with_suffix(".original")
                saved[path].write_bytes(old[path.name].encode())
                for file in (temp, saved[path]):
                    file.chmod(path.stat().st_mode & 0o777)
        if read(root) != old:
            raise ValueError("instructions changed during review")
        written = []
        try:
            for path in paths:
                (staged / path.name).replace(path)
                written.append(path)
        except OSError:
            for path in written:
                if path in saved:
                    saved[path].replace(path)
                else:
                    path.unlink()
            raise


def preview(old: dict[str, str], body: str, separate: bool) -> dict[str, str]:
    for name, text in old.items():
        if "\r" in text.replace("\r\n", "") or (
            "\r\n" in text and "\n" in text.replace("\r\n", "")
        ):
            raise ValueError(f"mixed line endings in {name}")
    agents, claude = (text.replace("\r\n", "\n") for text in old.values())
    if re.search(r"^@(?:\./)?CLAUDE\.md", agents, re.M) or len(IMPORT.findall(claude)) > 1:
        raise ValueError("cyclic or duplicate instruction import")
    if IMPORT.search(claude) and "godotkit:" in claude:
        raise ValueError("duplicate managed guidance and import")
    if separate and IMPORT.search(claude):
        raise ValueError("remove the existing AGENTS.md import before separating guides")
    if not separate and not IMPORT.search(claude):
        managed_only = agents.startswith(START) and agents.rstrip().endswith(END)
        if (agents.strip() and not managed_only) or "godotkit:" in claude:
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
        body = "\n".join([body, *debug_tools(root, games[0], files)])
        original = read(root)
        proposed = preview(original, body, args.separate)
        if len(proposed["AGENTS.md"].encode()) > 32 * 1024:
            raise ValueError("check Codex project_doc_max_bytes before appending to this guide")
        diffs = {}
        for name, text in proposed.items():
            old = original[name]
            if old != text:
                diffs[name] = "".join(
                    difflib.unified_diff(old.splitlines(True), text.splitlines(True), name, name)
                )
        evidence = {name: digest((root / name).read_bytes().decode()) for name in guides}
        token = digest(json.dumps([str(root), evidence, proposed, diffs], sort_keys=True))
        if args.apply is not None:
            if args.apply != token:
                raise ValueError("stale approval, review the current preview")
            if diffs:
                publish(root, original, proposed)
        emit(
            {
                "ok": True,
                "applied": args.apply is not None,
                "root": str(root),
                "guides": guides,
                "scope": (
                    "Both hosts receive the same managed section independently."
                    if args.separate
                    else "Launch Claude at the root for @AGENTS.md. For nested sessions "
                    "preview --separate before adding an import."
                ),
                "diff": diffs,
                "approval": token,
            }
        )
        return 0
    except (OSError, ValueError) as error:
        emit({"ok": False, "detail": str(error)})
        return EXIT_REFUSED
