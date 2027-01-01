"""`godotkit debug-setup`: preview or install the in-game debug addon."""

from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import logging
import re
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from godotkit.debug_config import (
    ADAPTERS,
    AUTOLOAD,
    BOOT,
    FEATURE,
    KIT_CONFIG,
    PATTERNS,
    REPORT,
    REPORT_FEATURE,
    RUNTIME,
    Cfg,
    DebugError,
    Preset,
    bare,
    checked_required,
    find_csproj,
    foreign_debug_files,
    hiding,
    read_kit_config,
    read_presets,
    read_text,
    shipped,
    sources,
    tool_files,
    with_block,
)
from godotkit.output import EXIT_OK, EXIT_REFUSED, emit

log = logging.getLogger(__name__)


def add_setup(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    parser = commands.add_parser("debug-setup", help="preview the in-game debug tools")
    parser.add_argument("--project", type=Path, required=True)
    for kind, text in (
        ("public", "export preset for players, without the tools"),
        ("playtest", "export preset for testers, with the tools"),
    ):
        parser.add_argument(
            f"--{kind}-preset", action="append", default=[], metavar="NAME", help=text
        )
    parser.add_argument(
        "--require", action="append", metavar="ID", help="action or tool:NAME the game keeps"
    )
    parser.add_argument("--apply", action="store_true")


@dataclass(frozen=True)
class Change:
    before: bytes | None
    after: bytes


@dataclass
class Plan:
    """Every write a run needs, decided before the first one happens."""

    root: Path
    changes: dict[str, Change] = field(default_factory=dict)

    def replace(self, name: str, after: bytes) -> None:
        path = self.root / name
        before = path.read_bytes() if path.is_file() else None
        if before != after:
            self.changes[name] = Change(before, after)

    def replace_text(self, name: str, text: str, newline: str) -> None:
        self.replace(name, text.replace("\n", newline).encode())

    def diff(self) -> str:
        """Edits of existing files and new settings; new scripts are listed by name instead."""
        lines: list[str] = []
        for name, change in self.changes.items():
            if change.before is None and name.startswith("addons/"):
                continue
            lines += difflib.unified_diff(
                (change.before or b"").decode().splitlines(keepends=True),
                change.after.decode().splitlines(keepends=True),
                fromfile=f"a/{name}",
                tofile=f"b/{name}",
            )
        return "".join(line if line.endswith("\n") else line + "\n" for line in lines)

    def apply(self) -> None:
        with self._staged() as staged:
            for name, temp in staged.items():
                path = self.root / name
                current = path.read_bytes() if path.is_file() else None
                if current != self.changes[name].before:
                    raise DebugError("changed_during_setup", f"{name} changed, run setup again")
                temp.replace(path)
                log.info("wrote %s", path)

    @contextmanager
    def _staged(self) -> Iterator[dict[str, Path]]:
        # A full disk shows up here, while every original is still in place.
        staged: dict[str, Path] = {}
        try:
            for name, change in self.changes.items():
                path = self.root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
                    staged[name] = Path(stream.name)
                    stream.write(change.after)
                staged[name].chmod(path.stat().st_mode if path.is_file() else 0o644)
            yield staged
        finally:
            for temp in staged.values():
                temp.unlink(missing_ok=True)


def setup(args: argparse.Namespace) -> int:
    try:
        plan, required = _plan(args)
        if args.apply:
            plan.apply()
    except DebugError as error:
        emit({"cmd": "debug-setup", "ok": False, "reason": error.reason, "detail": error.detail})
        return EXIT_REFUSED
    except (OSError, ValueError) as error:
        emit({"cmd": "debug-setup", "ok": False, "reason": "refused", "detail": str(error)})
        return EXIT_REFUSED
    scripts = {name: item for name, item in plan.changes.items() if name.startswith("addons/")}
    emit(
        {
            "cmd": "debug-setup",
            "ok": True,
            "applied": args.apply,
            "required": required,
            "create": [name for name, item in scripts.items() if item.before is None],
            "upgrade": [name for name, item in scripts.items() if item.before is not None],
            "diff": plan.diff(),
        }
    )
    return EXIT_OK


def _plan(args: argparse.Namespace) -> tuple[Plan, list[str]]:
    root: Path = args.project.resolve()
    if not (root / "project.godot").is_file():
        raise DebugError("no_project", f"no project.godot in {root}")
    for name in ("project.godot", "export_presets.cfg", KIT_CONFIG, RUNTIME, BOOT):
        _refuse_symlinks(root, name)
    text, newline = read_text(root / "project.godot")
    settings = Cfg(text, "project.godot")
    csproj = find_csproj(root, settings)
    plan = Plan(root)
    kit = read_kit_config(root)
    adopted = "debug" in kit or (root / BOOT).is_file()
    if not adopted and (foreign := list(foreign_debug_files(root))):
        raise DebugError(
            "debug_folder_in_use",
            f"public exports drop res://{ADAPTERS}/, which already holds {foreign[:5]}",
        )
    # Exclusions land before the scripts and the autoload after them, so an interrupted
    # run never leaves the tools in a public preset or an autoload without its script.
    _presets(plan, args, csproj is not None)
    if csproj is not None:
        _refuse_symlinks(root, csproj.name)
        project_text, project_newline = read_text(csproj)
        plan.replace_text(csproj.name, with_block(project_text, csproj.name), project_newline)
    required = _kit_config(plan, kit, args.require)
    _scripts(plan, csproj is not None)
    if settings.get("autoload", "GodotDebug") not in (None, AUTOLOAD):
        raise DebugError("autoload_in_use", "project.godot has another autoload named GodotDebug")
    if settings.get("autoload", "GodotDebug") is None:
        settings.set("autoload", "GodotDebug", AUTOLOAD)
    plan.replace_text("project.godot", settings.text, newline)
    return plan, required


def _refuse_symlinks(root: Path, name: str) -> None:
    path = root / name
    while path != root:
        if path.is_symlink():
            raise DebugError("symlink", f"setup does not write through {path}")
        path = path.parent


def _scripts(plan: Plan, managed: bool) -> None:
    known = shipped()
    for name, source in sources(managed).items():
        _refuse_symlinks(plan.root, name)
        path, current = plan.root / name, source.read_bytes()
        found = path.read_bytes() if path.exists() else current
        listed = known.get(f"debug/{source.name}", [])
        if found != current and hashlib.sha256(found).hexdigest() not in listed:
            raise DebugError("edited_file", f"{name} is not a version this plugin shipped")
        plan.replace(name, current)


def _kit_config(plan: Plan, kit: dict[str, object], names: list[str] | None) -> list[str]:
    section = kit.get("debug", {})
    assert isinstance(section, dict)
    required = checked_required(section.get("required", []) if names is None else names)
    if section.get("required") == required:
        return required
    path = plan.root / KIT_CONFIG
    text, newline = read_text(path) if path.is_file() else ("", "\n")
    indent = re.search(r"^([ \t]+)\S", text, re.M)
    updated = {**kit, "debug": {**section, "required": required}}
    dumped = json.dumps(updated, indent=indent[1] if indent else 2, ensure_ascii=False)
    plan.replace_text(KIT_CONFIG, dumped + "\n", newline)
    return required


def check_preset_roles(named: list[str]) -> None:
    if twice := sorted({name for name in named if named.count(name) > 1}):
        raise DebugError("preset_named_twice", f"each preset has one role, got twice: {twice}")


def _presets(plan: Plan, args: argparse.Namespace, managed: bool) -> None:
    path = plan.root / "export_presets.cfg"
    text, newline = read_text(path) if path.is_file() else ("", "\n")
    cfg = Cfg(text, path.name)
    presets = read_presets(cfg)
    named: list[str] = [*args.public_preset, *args.playtest_preset]
    existing = {preset.name for preset in presets}
    if unknown := sorted(set(named) - existing):
        raise DebugError("unknown_preset", f"no presets {unknown}; there are {sorted(existing)}")
    check_preset_roles(named)
    if left := sorted(existing - set(named)):
        raise DebugError("unclassified_preset", f"name {left} as public or playtest")
    report = (plan.root / REPORT).is_file()
    for preset in presets:
        playtest = preset.name in args.playtest_preset
        wanted = _classified(preset, playtest, report)
        needed = tool_files(plan.root, managed) if playtest else [BOOT]
        if hidden := hiding(wanted["exclude_filter"], needed):
            raise DebugError("conflicting_filter", f"{preset.name} excludes the addon: {hidden}")
        current = {
            "custom_features": preset.features,
            "include_filter": preset.include,
            "exclude_filter": preset.exclude,
        }
        for key, value in wanted.items():
            if value != current[key]:
                cfg.set(preset.section, key, json.dumps(",".join(value), ensure_ascii=False))
    if presets:
        plan.replace_text(path.name, cfg.text, newline)


def _classified(preset: Preset, playtest: bool, report: bool) -> dict[str, tuple[str, ...]]:
    others = tuple(item for item in preset.include if bare(item) not in PATTERNS)
    kept = tuple(item for item in preset.exclude if bare(item) not in PATTERNS)
    if not playtest:
        features = tuple(item for item in preset.features if item != FEATURE)
        return {
            "custom_features": features,
            "include_filter": others,
            "exclude_filter": _with(preset.exclude, PATTERNS),
        }
    wanted = (FEATURE, REPORT_FEATURE) if report else (FEATURE,)
    return {
        "custom_features": _with(preset.features, wanted),
        "include_filter": _with(preset.include, PATTERNS),
        "exclude_filter": kept,
    }


def _with(items: tuple[str, ...], wanted: tuple[str, ...]) -> tuple[str, ...]:
    present = {bare(item) for item in items}
    return (*items, *(item for item in wanted if item not in present))
