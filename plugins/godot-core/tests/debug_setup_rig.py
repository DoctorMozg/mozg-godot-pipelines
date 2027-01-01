"""A stand-in addon and small projects for the debug-setup and debug-check tests."""

from __future__ import annotations

import argparse
import hashlib
import json
from collections.abc import Callable
from pathlib import Path

from godotkit import debug_config
from godotkit.debug_check import add_check, check
from godotkit.debug_setup import add_setup, setup

COMMANDS: dict[str, Callable[[argparse.Namespace], int]] = {
    "debug-setup": setup,
    "debug-check": check,
}

BOOT = """extends Node

const RUNTIME := "res://addons/godot_debug/runtime/registry.gd"
const ADAPTER := "res://debug/debug_adapter.gd"


func _ready() -> void:
	if not (OS.has_feature("editor") or OS.has_feature("godot_debug")):
		return
	if not ResourceLoader.exists(RUNTIME):
		return
	var script: GDScript = load(RUNTIME)
	var registry: Node = script.new()
	add_child(registry)
	if ResourceLoader.exists(ADAPTER):
		var adapter: GDScript = load(ADAPTER)
		var node: Node = adapter.new()
		add_child(node)
		node.call("setup", registry)
"""

REGISTRY = """extends Node

var actions: Dictionary = {}


func _enter_tree() -> void:
	add_to_group(&"godot_debug_registry")


func register(action: Dictionary) -> void:
	actions[action["id"]] = action


func catalogue() -> Array[Dictionary]:
	var found: Array[Dictionary] = []
	for action: Dictionary in actions.values():
		found.append({"id": action["id"], "args": action["args"], "mutates": action["mutates"]})
	return found


func tool_status(id: String) -> Dictionary:
	if id in ["tool:menu", "tool:console"] or actions.has(id):
		return {"available": true, "missing": ""}
	return {"available": false, "missing": id.trim_prefix("tool:")}


func run(id: String, args: Dictionary) -> Dictionary:
	var run_action: Callable = actions[id]["run"]
	var value: Variant = run_action.call(args)
	return {"ok": value != null, "value": value, "error": "" if value != null else "no_value"}
"""

# wave.start mutates, so calling it would print; enemy.info needs an argument.
ADAPTER = """extends Node


func setup(registry: Node) -> void:
	_add(registry, "wave.start", {}, true)
	_add(registry, "wave.info", {}, false)
	_add(registry, "enemy.info", {"id": {"type": "int"}}, false)


func _add(registry: Node, id: String, args: Dictionary, mutates: bool) -> void:
	registry.call("register", {
		"id": id, "args": args, "mutates": mutates, "run": _called.bind(id),
	})


func _called(_args: Dictionary, id: String) -> int:
	print("CALLED ", id)
	return 1
"""

PRESET = """[preset.{index}]

name="{name}"
platform="Linux"
runnable={runnable}
custom_features="{features}"
export_filter="all_resources"
include_filter="{include}"
exclude_filter="{exclude}"

[preset.{index}.options]

binary_format/architecture="x86_64"
ssh_remote_deploy/run_script="#!/usr/bin/env bash
export DISPLAY=:0
[preset.9]
name=\\"not a preset\\"
"
"""

CSPROJ = """<Project Sdk="Godot.NET.Sdk/4.8.0">
  <PropertyGroup>
    <TargetFramework>net10.0</TargetFramework>
    <EnableDynamicLoading>true</EnableDynamicLoading>
  </PropertyGroup>
</Project>
"""


def preset(index: int, name: str, features: str = "", include: str = "", exclude: str = "") -> str:
    return PRESET.format(
        index=index,
        name=name,
        features=features,
        include=include,
        exclude=exclude,
        runnable="true" if index == 0 else "false",
    )


def write_assets(folder: Path) -> Path:
    """The plugin's data folder: debug/ with the stand-in addon and shipped.json."""
    debug = folder / "debug"
    debug.mkdir(parents=True)
    (debug / "boot.gd").write_text(BOOT)
    (debug / "registry.gd").write_text(REGISTRY)
    (debug / "DebugTools.cs").write_text(
        "#if GODOT_DEBUG_TOOLS\npublic static class DebugTools { public static int One() => 1; }\n"
        "#endif\n"
    )
    hashes = {f"debug/{path.name}": [sha(path.read_bytes())] for path in debug.iterdir()}
    (folder / "shipped.json").write_text(json.dumps(hashes))
    return folder


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write_bundle(project: Path, cue: str = "laser") -> Path:
    """A valid sound preview: one file per variant, each matching its recorded hash."""
    bundle = project / "debug/audio" / cue
    variants = {}
    for name in ("A", "B"):
        (bundle / name).mkdir(parents=True)
        data = f"{cue} {name}".encode()
        (bundle / name / "1.audio").write_bytes(data)
        entry = {
            "role": "main",
            "file": f"{name}/1.audio",
            "source_path": f"audio/{cue}.wav",
            "format": "wav",
            "sha256": sha(data),
            "rate": 48000,
            "import": {},
        }
        variants[name] = {"version_id": name * 26, "files": [entry]}
    manifest = {
        "schema": "audio-preview/1",
        "cue": cue,
        "asset": "laser-1",
        "bus": "SFX",
        "gain_db": 0,
        "loop": {"mode": "none"},
        "current_version": "B" * 26,
        "variants": variants,
    }
    (bundle / "manifest.json").write_text(json.dumps(manifest))
    return bundle


def invoke(command: str, project: Path, *flags: str) -> int:
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    add_setup(commands)
    add_check(commands)
    return COMMANDS[command](
        parser.parse_args([command, "--project", str(project), *flags]),
    )


def snapshot(project: Path) -> dict[str, bytes]:
    return {
        path.relative_to(project).as_posix(): path.read_bytes()
        for path in sorted(project.rglob("*"))
        if path.is_file() and ".godot" not in path.parts
    }


SHIPPED_ADAPTER = """extends Node


func setup(registry: Node) -> void:
	registry.register({"id": "wave.start", "args": {"wave": "int"}, "mutates": true,
		"run": func(args: Dictionary) -> int: return args.wave})
	registry.register({"id": "wave.info", "args": {}, "mutates": false,
		"run": func(_args: Dictionary) -> int: return 3})
"""


MANAGED_MAIN = """using Godot;

public partial class Main : Node
{
    public override void _Ready()
    {
#if GODOT_DEBUG_TOOLS
        GD.Print("tools ", DebugTools.One());
#endif
        GD.Print("main ready");
    }
}
"""
# The editor writes this file with the first C# script, and exports refuse to run without it.
SOLUTION = """Microsoft Visual Studio Solution File, Format Version 12.00
Project("{FAE04EC0-301F-11D3-BF4B-00C04F79EFBC}") = "Game", "Game.csproj", \
"{5B0E3B8C-0B4B-4C9A-9C1B-6E1F5A3D2C10}"
EndProject
"""
MANAGED_ADAPTER = """using Godot;

public partial class DebugAdapter : Node
{
    public int One() => DebugTools.One();
}
"""


def presets(project: Path) -> dict[str, debug_config.Preset]:
    text = (project / "export_presets.cfg").read_text()
    return {item.name: item for item in debug_config.read_presets(debug_config.Cfg(text, "x"))}
