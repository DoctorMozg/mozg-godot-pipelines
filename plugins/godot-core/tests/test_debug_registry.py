"""Drive the same game actions from a live panel and command line."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest
from godotkit.locate import GodotBinary
from godotkit_rig import ProjectFactory

ADAPTER = """extends Node
var wave := 0
var scenes := 0

func setup(registry: Node) -> void:
    var action := {"id":"wave.start", "label":"Start wave", "mutates":true,
        "args":{"wave":{"type":"int", "min":1, "max":9}}, "run":start}
    var registered: int = registry.call("register", action)
    assert(registered == OK)
    assert(registry.call("register", action) == ERR_ALREADY_EXISTS)
    registry.call("add_context", "wave", func() -> int: return wave)

func start(args: Dictionary) -> int:
    wave = args.wave
    return wave

func capabilities() -> PackedStringArray:
    return PackedStringArray(["seed.set"])

func call_tool(_id: StringName, args: Dictionary) -> Dictionary:
    return {"ok":true, "value":args.seed, "error":""}

func scene_changed(_scene: Node) -> void:
    scenes += 1

func teardown() -> void:
    pass
"""

MAIN = """extends Node

func _ready() -> void:
    verify.call_deferred()

func key(code: Key) -> void:
    var event := InputEventKey.new()
    event.keycode = code
    event.pressed = true
    Input.parse_input_event(event)
    Input.flush_buffered_events()

func verify() -> void:
    await get_tree().process_frame
    var reg := get_tree().get_first_node_in_group("godot_debug_registry")
    assert(reg.tool_status("wave.start").available)
    assert(not reg.tool_status("tool:balance").available)
    assert(reg.run("seed.set", {"seed":9}).value == 9)
    assert(reg.run("wave.start", {"wave":2.0}).value == 2)
    for invalid: Variant in [0, 10, 2.5, "2", true]:
        assert(reg.run("wave.start", {"wave":invalid}).error == "bad_args")
    assert(reg.run("wave.start", {"wave":3,"extra":1}).error == "bad_args")
    assert(reg.run("exit", {}).error == "unknown_action")
    var console := reg.get_node("Console")
    assert(console.execute("wave.start 4").value == 4)
    assert(console.execute("wave.start abc").error == "bad_args")
    assert(reg.context().wave == 4)
    var panel := reg.get_node("Menu")
    key(KEY_F3)
    assert(panel.visible)
    panel.select_action("wave.start")
    panel.find_child("wave", true, false).text = "7"
    panel.find_child("Execute", true, false).pressed.emit()
    assert(reg.context().wave == 7)
    assert(console.execute("entity.spawn wolf 3").error == "not_provided")
    panel.select_action("entity.spawn")
    assert(panel.find_child("Execute", true, false).disabled)
    panel.select_action("time.pause")
    panel.find_child("Execute", true, false).pressed.emit()
    assert(get_tree().paused)
    panel.find_child("Compact", true, false).pressed.emit()
    assert(panel.find_child("Dock", true, false).visible)
    assert(not panel.find_child("Tools", true, false).visible)
    assert(get_tree().paused)
    key(KEY_ESCAPE)
    assert(not panel.visible)
    assert(not get_tree().paused)
    var owner := Node.new()
    add_child(owner)
    assert(reg.register({"id":"temp","label":"test","args":{},"owner":owner,
        "mutates":false,"run":func(_a: Dictionary) -> int: return 3}) == OK)
    assert(reg.register({"id":"next","label":"other","args":{},"owner":owner,
        "mutates":false,"run":func(_a: Dictionary) -> int: return 4}) == OK)
    owner.free()
    assert(not reg.has_action("next"))
    assert(not reg.has_action("temp"))
    print("DEBUG_REGISTRY_OK")
    get_tree().quit()
"""


@pytest.mark.live_godot
def test_debug_actions(make_project: ProjectFactory, real_godot: GodotBinary) -> None:
    project = make_project(MAIN)
    root = project / "addons/godot_debug"
    runtime = root / "runtime"
    runtime.mkdir(parents=True)
    source = Path(__file__).parents[1] / "data/debug"
    for script in source.glob("*.gd"):
        shutil.copy(script, root if script.name == "boot.gd" else runtime)
    (project / "debug").mkdir()
    (project / "debug/debug_adapter.gd").write_text(ADAPTER)
    with (project / "project.godot").open("a") as settings:
        settings.write('\n[autoload]\nGodotDebug="*res://addons/godot_debug/boot.gd"\n')
    result = subprocess.run(
        [real_godot.path, "--headless", "--path", project, "--quit-after", "30"],
        capture_output=True,
        text=True,
        env={**os.environ, "XDG_DATA_HOME": str(project.parent)},
        timeout=15,
        check=True,
    )
    log = result.stdout + result.stderr
    assert "ERROR:" not in log, log
    assert "DEBUG_REGISTRY_OK" in log, log
