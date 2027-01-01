"""The C# debug wrapper against the real registry.gd in a scratch Godot mono project."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

PLUGIN = Path(__file__).parents[1]
WRAPPER = PLUGIN / "data" / "debug" / "DebugTools.cs"
REGISTRY = WRAPPER.with_name("registry.gd")
ADAPTER = Path(__file__).with_name("test_debug_managed_adapter.cs")
SUMMARY = "MOZG_DEBUG_MANAGED "
Result = dict[str, Any]

CSPROJ = """<Project Sdk="Godot.NET.Sdk/4.8.0">
  <PropertyGroup>
    <TargetFramework>net10.0</TargetFramework>
    <EnableDynamicLoading>true</EnableDynamicLoading>
  </PropertyGroup>
</Project>
"""

PROJECT = """config_version=5

[application]

config/name="Managed"
config/features=PackedStringArray("4.8", "C#")

[dotnet]

project/assembly_name="Managed"
"""

# Stands in for metrics.gd, the Metrics child of the real registry.
METRICS = """extends Node

var added := {}

func add_metric(id: StringName, read: Callable, unit: String) -> Error:
	if added.has(id):
		return ERR_ALREADY_EXISTS
	added[id] = {"read": read, "unit": unit}
	return OK
"""

HARNESS = """extends SceneTree

func _initialize() -> void:
	await process_frame  # the tree is not live yet, so owners would never exit it
	var registry: Node = load("res://registry.gd").new()
	var stand_in: Node = load("res://metrics.gd").new()
	stand_in.name = "Metrics"
	registry.add_child(stand_in)
	root.add_child(registry)
	var adapter: Node = load("res://debug/DebugAdapter.cs").new()
	root.add_child(adapter)
	adapter.Setup(registry)
	adapter.SceneChanged(root)
	var metrics: Dictionary = stand_in.added
	var schema := {}
	for item: Dictionary in registry.catalogue():
		schema[item.id] = item
	var out := {"schema": schema}
	out.wave = registry.run("wave.start", {"wave": 2.0})
	out.spawn = registry.run("enemy.spawn", {"enemy_kind": "orc", "count": 3, "elite": true})
	out.peek = registry.run("state.peek", {})
	out.toggle = registry.run("ai.paths", {"enabled": true})
	out.crash = registry.run("wave.crash", {})
	out.overflow = registry.run("wave.start", {"wave": 1 << 40})
	out.mistyped = registry.run("wave.start", {"wave": "x"})
	out.too_many = registry.run("enemy.spawn", {"enemy_kind": "orc", "count": 99})
	out.from_csharp = adapter.RunFromCSharp()
	out.owned = registry.run("wave.skip", {})
	adapter.get_node("Spawner").free()
	out.freed = registry.run("wave.skip", {})
	registry.run("task.drop", {})
	var read := func(id: String) -> Variant: return metrics[StringName(id)].read.call()
	var units := {}
	for id in metrics:
		units[id] = metrics[id].unit
	out.units = units
	out.enemies = read.call("enemies")
	out.heap = read.call("managed.heap")
	out.allocated = read.call("managed.allocated")
	out.collections = read.call("managed.collections")
	var context: Dictionary = registry.context()
	out.wave_context = context.wave
	out.exceptions = context.managed_exceptions
	out.capabilities = adapter.Capabilities()
	out.seed = adapter.CallTool("seed.set", {"seed": 9})
	out.rejected = adapter.Rejected()
	adapter.Teardown()
	print("MOZG_DEBUG_MANAGED " + JSON.stringify(out))
	quit()
"""


def _tools() -> tuple[Path, dict[str, str]]:
    godot = Path(os.environ.get("GODOT_MONO_BIN", Path.home() / "Tools" / "godot-4.8"))
    if not godot.is_file():
        pytest.skip(f"no Godot mono binary at {godot}; set GODOT_MONO_BIN")
    env = dict(os.environ)
    sdk = Path.home() / "Tools" / "dotnet-10"
    if sdk.is_dir():
        env["DOTNET_ROOT"] = str(sdk)
        env["PATH"] = f"{sdk}{os.pathsep}{env['PATH']}"
    if shutil.which("dotnet", path=env["PATH"]) is None:
        pytest.skip("no dotnet SDK")
    return godot, env


def _run(command: list[str], project: Path, env: dict[str, str]) -> str:
    done = subprocess.run(
        command, cwd=project, env=env, capture_output=True, text=True, timeout=300, check=False
    )
    log = done.stdout + done.stderr
    assert done.returncode == 0, log
    return log


@pytest.fixture(scope="module")
def managed_run(tmp_path_factory: pytest.TempPathFactory) -> Result:
    godot, env = _tools()
    project = tmp_path_factory.mktemp("managed")
    env["XDG_DATA_HOME"] = str(project / ".data")
    (project / "project.godot").write_text(PROJECT)
    (project / "Managed.csproj").write_text(CSPROJ)
    shutil.copy(REGISTRY, project / REGISTRY.name)
    (project / "metrics.gd").write_text(METRICS)
    (project / "harness.gd").write_text(HARNESS)
    runtime = project / "addons" / "godot_debug" / "runtime"
    runtime.mkdir(parents=True)
    (project / "debug").mkdir()
    shutil.copy(WRAPPER, runtime / WRAPPER.name)
    shutil.copy(ADAPTER, project / "debug" / "DebugAdapter.cs")
    build = _run(["dotnet", "build", "Managed.csproj", "--nologo"], project, env)
    assert " 0 Warning(s)" in build, build
    log = _run([str(godot), "--headless", "--script", "res://harness.gd"], project, env)
    lines = [line for line in log.splitlines() if line.startswith(SUMMARY)]
    assert len(lines) == 1, log
    assert "SCRIPT ERROR" not in log, log
    result: Result = json.loads(lines[0].removeprefix(SUMMARY))
    return result


@pytest.mark.live_godot
def test_records_become_argument_schemas(managed_run: Result) -> None:
    schema = managed_run["schema"]
    assert schema["wave.start"] == {
        "id": "wave.start",
        "label": "wave.start",
        "args": {"wave": {"type": "int"}},
        "mutates": True,
    }
    assert schema["enemy.spawn"]["label"] == "Spawn enemy"
    assert schema["enemy.spawn"]["args"] == {
        "enemy_kind": {"type": "string", "private": True},
        "count": {"type": "int", "default": 1, "min": 1, "max": 50},
        "speed": {"type": "float", "default": 2.5},
        "elite": {"type": "bool", "default": False},
    }
    assert schema["state.peek"]["mutates"] is False
    assert schema["state.peek"]["args"] == {}
    assert schema["ai.paths"]["args"] == {"enabled": {"type": "bool"}}


@pytest.mark.live_godot
def test_actions_bind_arguments_and_report_failures(managed_run: Result) -> None:
    assert managed_run["wave"] == {"ok": True, "value": 2, "error": ""}
    assert managed_run["spawn"]["value"] == "orc:3:2.5:True"
    assert managed_run["peek"]["value"] == 3
    assert managed_run["toggle"]["value"] is True
    assert managed_run["crash"]["ok"] is False
    assert "InvalidOperationException: boom" in managed_run["crash"]["error"]
    assert "OverflowException" in managed_run["overflow"]["error"]
    assert managed_run["mistyped"]["error"] == "bad_args"
    assert managed_run["too_many"]["error"] == "bad_args"
    assert managed_run["from_csharp"]["wave"] == {"ok": True, "value": 5, "error": ""}
    assert managed_run["from_csharp"]["listed"] == 7
    assert managed_run["owned"]["value"] is True
    assert managed_run["freed"]["error"] == "unknown_action"
    rejected = managed_run["rejected"]
    assert "Vector2" in rejected[0]
    assert "wavee" in rejected[1]
    assert "Wave" in rejected[2]
    assert rejected[3]


@pytest.mark.live_godot
def test_monitors_context_and_exceptions(managed_run: Result) -> None:
    assert managed_run["units"] == {
        "managed.heap": "MB",
        "managed.allocated": "KB",
        "managed.collections": "count",
        "enemies": "count",
    }
    assert managed_run["enemies"] == 7
    assert managed_run["heap"] > 0
    assert managed_run["allocated"] >= 0
    assert managed_run["collections"] >= 1
    assert managed_run["wave_context"] == 4
    exceptions = "\n".join(managed_run["exceptions"])
    assert "wave.crash: System.InvalidOperationException: boom" in exceptions
    assert "dropped" in exceptions


@pytest.mark.live_godot
def test_adapter_keeps_its_pascal_case_contract(managed_run: Result) -> None:
    assert managed_run["capabilities"] == ["seed.set"]
    assert managed_run["seed"] == {"ok": True, "value": 9, "error": ""}
