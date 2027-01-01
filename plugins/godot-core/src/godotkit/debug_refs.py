"""Shipped files that name the debug tools statically, and so break without them."""

from __future__ import annotations

import os
import posixpath
import re
from collections.abc import Iterator
from pathlib import Path

from godotkit.debug_config import ADAPTERS, ADDON, RUNTIME, Preset, hiding

SYMBOL = "GODOT_DEBUG_TOOLS"
_SCRIPT = re.compile(r"""(?:\bpreload\s*\(\s*|\bextends\s+)["']([^"'\n]+)["']""")
_RESOURCE = re.compile(r"^\[ext_resource [^\n]*\]", re.M)
_QUOTED = re.compile(r'"\*?((?:res|uid)://[^"\n]+)"')
_UID = re.compile(r"uid://\w+")
_DIRECTIVE = re.compile(r"\s*#\s*(if|elif|else|endif)\b(.*)")
_SKIPPED = frozenset({"bin", "obj"})


def static_references(root: Path, presets: list[Preset]) -> list[str]:
    """Each as '<file> names <target>'; files every public preset leaves out do not count."""
    public = [preset for preset in presets if not preset.playtest]
    uids = _tool_uids(root)
    found = []
    for path in _game_files(root):
        name = path.relative_to(root).as_posix()
        target = next(_targets(path, name, uids), None)
        unshipped = public and all(hiding(preset.exclude, [name]) for preset in public)
        if target is not None and not unshipped:
            found.append(f"{name} names {target}")
    return found


def _game_files(root: Path) -> Iterator[Path]:
    tools = {root / ADDON, root / ADAPTERS}
    for folder, folders, names in os.walk(root):
        if ".gdignore" in names:
            folders.clear()
            continue
        here = Path(folder)
        folders[:] = sorted(
            name
            for name in folders
            if not name.startswith(".") and name not in _SKIPPED and here / name not in tools
        )
        suffixes = (".gd", ".cs", ".tscn", ".tres", "project.godot")
        yield from (here / name for name in sorted(names) if name.endswith(suffixes))


def _tool_uids(root: Path) -> frozenset[str]:
    """IDs Godot gave the tools' own files; a scene may hold one instead of a path."""
    found: set[str] = set()
    for folder in (root / RUNTIME, root / ADAPTERS):
        for path in folder.rglob("*"):
            if path.suffix in (".uid", ".import", ".tscn", ".tres") and path.is_file():
                text = path.read_text(encoding="utf-8", errors="replace")
                # Later lines of a scene list what it uses, which may be game files.
                head = text.partition("\n")[0] if path.suffix in (".tscn", ".tres") else text
                found.update(_UID.findall(head))
    return frozenset(found)


def _targets(path: Path, name: str, uids: frozenset[str]) -> Iterator[str]:
    text = path.read_text(encoding="utf-8", errors="replace")
    if path.suffix == ".cs":
        yield from _unguarded(text)
        return
    if path.suffix == ".gd":
        code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
        named = _SCRIPT.findall(code)
    elif path.suffix == ".godot":
        named = _QUOTED.findall(text)
    else:
        named = _QUOTED.findall("\n".join(_RESOURCE.findall(text)))
    for target in named:
        if target in uids or _is_tool(target, posixpath.dirname(name)):
            yield target


def _is_tool(target: str, folder: str) -> bool:
    if target.startswith("uid://"):
        return False
    path = target.removeprefix("res://")
    if path == target:
        path = posixpath.join(folder, target)
    return posixpath.normpath(path).lower().startswith((f"{RUNTIME}/", f"{ADAPTERS}/"))


def _unguarded(text: str) -> Iterator[str]:
    """DebugTools outside #if GODOT_DEBUG_TOOLS, which a public build cannot compile."""
    branches: list[tuple[bool, str]] = []
    for line in text.splitlines():
        if directive := _DIRECTIVE.match(line):
            keyword, condition = directive[1], directive[2].partition("//")[0].strip()
            if keyword == "if":
                branches.append((_guards(condition), condition))
            elif branches:
                _, opened = branches.pop()
                if keyword == "elif":
                    branches.append((_guards(condition), ""))
                elif keyword == "else":
                    branches.append((opened == f"!{SYMBOL}", ""))
        elif not any(guarded for guarded, _ in branches) and re.search(
            r"\bDebugTools\b", line.partition("//")[0]
        ):
            yield "DebugTools"


def _guards(condition: str) -> bool:
    return "||" not in condition and re.search(rf"(?<!!)\b{SYMBOL}\b", condition) is not None
