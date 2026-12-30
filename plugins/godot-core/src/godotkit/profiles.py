"""Dry C# test discovery and validation of the reviewed, repository-relative project map."""

from __future__ import annotations

import json
import logging
import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath

log = logging.getLogger(__name__)
PROFILE = "godotkit.dev.json"
IGNORED = {
    ".git",
    ".godot",
    ".godotkit",
    ".mz",
    ".tools",
    ".worktrees",
    "bin",
    "obj",
    "TestResults",
}
TEST_DIRS = {"tests", "test"}
OPTIONS = {
    "sdk": {"filter"},
    "console": {"filter", "check", "summary"},
    "scene": {"scene", "summary", "native"},
}


@dataclass(frozen=True)
class Group:
    name: str
    kind: str
    target: Path
    paths: tuple[str, ...]
    filter: str | None = None
    check: str | None = None
    summary: str | None = None
    scene: str | None = None
    native: bool = False


def _relative(text: object) -> str:
    if (
        not isinstance(text, str)
        or not text.strip()
        or "\x00" in text
        or "\\" in text
        or PureWindowsPath(text).anchor
        or any(p in ("", ".", "..") for p in text.split("/"))
    ):
        raise ValueError(f"expected a relative path inside the project, got {text!r}")
    return text


def _file(base: Path, text: object, suffix: str) -> Path:
    file = (base / _relative(text)).resolve()
    if not file.is_relative_to(base) or not file.is_file() or file.suffix != suffix:
        raise ValueError(f"expected an existing {suffix} inside {base}, got {text!r}")
    return file


def _marker(field: str, text: object) -> str:
    if not isinstance(text, str) or not text.strip():
        raise ValueError(f"provide a {field} regex for this group")
    try:
        if re.search(text, ""):
            raise ValueError(f"{field} matches the empty string: {text}")
    except re.error as error:
        raise ValueError(f"bad {field} regex {text!r}: {error}") from error
    return text


def _group(root: Path, name: str, item: object) -> Group:
    if not name.strip() or not isinstance(item, dict):
        raise ValueError("expected a named group object")
    kind = item.get("kind")
    if not isinstance(kind, str) or kind not in OPTIONS:
        raise ValueError(f"unknown kind {kind!r}")
    extra = item.keys() - OPTIONS[kind] - {"kind", "paths", "target"}
    if extra:
        raise ValueError(f"unexpected settings for {kind}: {sorted(extra)}")
    target = _file(root, item.get("target"), ".csproj")
    paths = item.get("paths")
    if not isinstance(paths, list) or not paths:
        raise ValueError("paths must be a nonempty list of repository globs")
    patterns = tuple(_relative(path) for path in paths)
    if kind == "scene":
        scene = item.get("scene")
        if not isinstance(scene, str) or not scene.startswith("res://"):
            raise ValueError(f"expected res:// scene, got {scene!r}")
        _file(target.parent, scene[6:], ".tscn")
        native = item.get("native", False)
        if not isinstance(native, bool) or not (target.parent / "project.godot").is_file():
            raise ValueError(
                "scene needs a boolean native flag and project.godot beside its target"
            )
        return Group(
            name,
            kind,
            target,
            patterns,
            summary=_marker("summary", item.get("summary")),
            scene=scene,
            native=native,
        )
    selector = item.get("filter")
    if "filter" in item and (not isinstance(selector, str) or not selector.strip()):
        raise ValueError(f"expected a nonempty filter, got {selector!r}")
    if kind == "sdk":
        return Group(name, kind, target, patterns, selector)
    return Group(
        name,
        kind,
        target,
        patterns,
        selector,
        _marker("check", item.get("check")),
        _marker("summary", item.get("summary")),
    )


def _unique(items: list[tuple[str, object]]) -> dict[str, object]:
    obj = dict(items)
    if len(obj) != len(items):
        raise ValueError(f"{PROFILE} has duplicate keys")
    return obj


def load_groups(root: Path) -> dict[str, Group]:
    root = root.resolve()
    file = _file(root, PROFILE, ".json")
    data = json.loads(file.read_text(encoding="utf-8"), object_pairs_hook=_unique)
    if not isinstance(data, dict) or set(data) != {"groups"}:
        raise ValueError(f"{PROFILE} needs only a groups object")
    groups = data["groups"]
    if not isinstance(groups, dict) or not groups:
        raise ValueError(f"{PROFILE} needs at least one group")
    result = {}
    for name, item in groups.items():
        try:
            result[name] = _group(root, name, item)
        except ValueError as error:
            raise ValueError(f"{PROFILE} group {name!r}: {error}") from error
    return result


def _projects(root: Path) -> dict[Path, ET.Element]:
    projects = {}
    for folder, dirs, files in os.walk(root):
        dirs[:] = sorted(set(dirs) - IGNORED)
        for file in sorted(files):
            path = Path(folder) / file
            if path.suffix != ".csproj" or path.is_symlink():
                continue
            try:
                projects[path] = ET.parse(path).getroot()
            except ET.ParseError as error:
                raise ValueError(f"cannot parse {path}: {error}") from error
    return projects


def _paths(root: Path, target: Path, projects: dict[Path, ET.Element]) -> list[str]:
    paths, visited = set[str](), set[Path]()
    pending = [target]
    while pending:
        project = pending.pop()
        if project in visited:
            continue
        visited.add(project)
        if project not in projects or project.parent == root:
            return ["**"]
        paths.add(project.parent.relative_to(root).as_posix() + "/**")
        for node in projects[project].iter():
            if node.tag == "Import":
                return ["**"]
            if node.tag not in {"ProjectReference", "Compile", "EmbeddedResource", "Content"}:
                continue
            for text in node.get("Include", "").split(";"):
                if not text.strip():
                    continue
                linked = (project.parent / text.strip().replace("\\", "/")).resolve()
                if "(" in text or not linked.is_relative_to(root):
                    return ["**"]
                if node.tag == "ProjectReference":
                    pending.append(linked)
                elif not linked.is_relative_to(project.parent):
                    paths.add(linked.relative_to(root).as_posix())
    return sorted(paths)


def _summary(scene: Path, game: Path) -> str:
    script = scene.with_suffix(".cs")
    path = script.relative_to(game).as_posix()
    if (
        not script.is_file()
        or script.is_symlink()
        or f'path="res://{path}"' not in scene.read_text()
    ):
        return ""
    markers = re.findall(r'^\s*GD\.Print\("([\w ,]+ passed)"\);\s*$', script.read_text(), re.M)
    return f"^{markers[0]}$" if len(markers) == 1 else ""


def discover(root: Path) -> dict[str, object]:
    """Read XML and scene text only. Empty evidence fields need review before execution."""
    root = root.resolve()
    if not root.is_dir():
        raise ValueError(f"not a project directory: {root}")
    projects = _projects(root)
    groups: dict[str, dict[str, object]] = {}

    def add(name: str, fields: dict[str, object]) -> None:
        if name in groups:
            raise ValueError(f"duplicate group {name!r}, enter the groups manually in {PROFILE}")
        groups[name] = fields

    for target, xml in projects.items():
        path = target.relative_to(root)
        common: dict[str, object] = {
            "target": path.as_posix(),
            "paths": _paths(root, target, projects),
        }
        if (
            xml.findtext(".//IsTestProject", "").strip().lower() == "true"
            or xml.find(".//PackageReference[@Include='Microsoft.NET.Test.Sdk']") is not None
        ):
            add(target.stem, {**common, "kind": "sdk"})
        elif xml.get("Sdk", "").startswith("Godot.NET.Sdk"):
            game = target.parent
            for folder in sorted(game.iterdir()):
                if folder.name.lower() not in TEST_DIRS or folder.is_symlink():
                    continue
                for scene in sorted(folder.rglob("*Test.tscn")):
                    if scene.is_file() and not scene.is_symlink():
                        add(
                            scene.stem,
                            {
                                **common,
                                "kind": "scene",
                                "summary": _summary(scene, game),
                                "scene": "res://" + scene.relative_to(game).as_posix(),
                            },
                        )
        elif xml.findtext(".//OutputType", "").lower() == "exe" and any(
            p.lower() in TEST_DIRS for p in path.parts[:-1]
        ):
            add(target.stem, {**common, "kind": "console", "check": "", "summary": ""})
    log.info("found %d test groups in %s", len(groups), root)
    return {"groups": groups}
