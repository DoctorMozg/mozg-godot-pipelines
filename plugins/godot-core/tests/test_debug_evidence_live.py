"""Debug evidence in a running game: what a mark saves, and replays that reach the same state."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from godotkit.cli import main
from godotkit.display import NoDisplay, find_display
from godotkit.locate import GodotBinary
from godotkit_rig import ProjectFactory

Json = dict[str, Any]
pytestmark = pytest.mark.live_godot
DATA = Path(__file__).parents[1] / "data/debug"
EVIDENCE = ("evidence", "evidence_history", "evidence_log")
RUNTIME = ("runtime", "registry", "metrics", "time", *EVIDENCE)
TEMPLATES = Path.home() / ".local/share/godot/export_templates/4.7.2.stable"
PRESET = """[preset.0]
name="Playtest"
platform="Linux"
runnable=true
custom_features="godot_debug,godot_report"
export_filter="all_resources"
include_filter="addons/godot_debug/runtime/*,debug/*"
exclude_filter=""
export_path=""

[preset.0.options]
binary_format/embed_pck=false
binary_format/architecture="x86_64"
"""

GAME = """extends Node

var rng := RandomNumberGenerator.new()
var ticks := 0
var x := 0.0
var wave := 0
const SPEED := 1.0


func _ready() -> void:
	add_to_group(&"playtest_state")
	rng.seed = 3
	var driver := "user://none"
	for arg: String in OS.get_cmdline_user_args():
		if arg.begins_with("--drive="):
			driver = arg.trim_prefix("--drive=")
	if ResourceLoader.exists(driver):
		var node: Node = load(driver).new()
		node.process_mode = Node.PROCESS_MODE_ALWAYS
		add_child(node)


func _physics_process(_delta: float) -> void:
	ticks += 1
	if Input.is_action_pressed(&"walk"):
		x += SPEED + rng.randf()


func save() -> String:
	return JSON.stringify({"ticks": ticks, "x": x, "wave": wave, "rng": str(rng.state),
		"seed": rng.seed})


func restore(data: String) -> void:
	var saved: Dictionary = JSON.parse_string(data)
	ticks = saved.ticks
	x = saved.x
	wave = saved.wave
	rng.seed = saved.seed
	rng.state = int(saved.rng)


func state_hash() -> String:
	return "%d %.6f %d %d" % [ticks, x, wave, rng.state]
"""

DRIVER = """extends Node

var registry: Node
var bridge: Node


func _ready() -> void:
	registry = get_tree().get_first_node_in_group(&"godot_debug_registry")
	bridge = get_node("/root/GodotReport")
	await drive()
	print("DRIVE_OK")
	get_tree().quit()


func key(code: Key, pressed: bool) -> void:
	var event := InputEventKey.new()
	event.physical_keycode = code
	event.keycode = code
	event.pressed = pressed
	Input.parse_input_event(event)
	Input.flush_buffered_events()


func ticks(count: int) -> void:
	for index: int in count:
		await get_tree().physics_frame


func run(id: String, args: Dictionary = {}) -> Dictionary:
	var result: Dictionary = registry.run(id, args)
	assert(result.ok, str(id, result))
	return result


"""

LAUNCH = """func drive() -> void:
	run("seed.set", {"seed": 9})
	await ticks(3)
	key(KEY_W, true)
	await ticks(5)
	run("wave.start", {"wave": 2})
	key(KEY_W, false)
	await ticks(3)
	key(KEY_F8, true)
"""
# Held input, a pause with one step, and an open report window around a checkpoint.
CHECKPOINT = """func drive() -> void:
	await ticks(2)
	key(KEY_W, true)
	await ticks(4)
	run("checkpoint.load", {"data": run("checkpoint.save").value.data})
	await ticks(3)
	run("time.pause")
	await ticks(4)
	run("time.step")
	await ticks(4)
	run("time.resume")
	await ticks(2)
	key(KEY_F9, true)
	assert(get_tree().paused)
	await ticks(6)
	key(KEY_F9, false)
	key(KEY_F9, true)
	assert(not get_tree().paused)
	run("wave.start", {"wave": 1})
	await ticks(2)
	key(KEY_F8, true)
"""
PRIVATE = """func drive() -> void:
	var field := LineEdit.new()
	add_child(field)
	field.grab_focus()
	await ticks(2)
	key(KEY_W, true)
	await ticks(2)
	field.release_focus()
	await ticks(2)
	key(KEY_W, false)
	await ticks(2)
	key(KEY_Q, true)
	run("login", {"token": "hunter2"})
	run("wave.start", {"wave": 1})
	await ticks(1)
	key(KEY_F8, true)
"""
NOTES = """func drive() -> void:
	await ticks(3)
	var id: String = run("report.mark", {"text": "typed in the console"}).value
	await ticks(3)
	run("report.open")
	await ticks(5)
	bridge._editor._note.text = "the door is stuck"
	bridge._editor._save_note()
	bridge._editor.close()
	assert(not id.is_empty())
	assert(run("report.history").value.commands.size() >= 2)
"""
BROKEN = """func drive() -> void:
	await ticks(4)
	run("break")
	await ticks(2)
	key(KEY_F8, true)
"""
EXPORTED = """func drive() -> void:
	await ticks(4)
	run("break")
	await ticks(2)
	key(KEY_F8, true)
	key(KEY_F9, true)
	await ticks(2)
	bridge._editor._note.text = "seen in a playtest build"
	bridge._editor._save_note()
	bridge._editor.close()
"""
BOUNDS = """func drive() -> void:
	var history: RefCounted = load("res://addons/godot_debug/runtime/evidence_history.gd").new()
	for index: int in 36000:
		history.tick("res://main.tscn", false)
	assert(not history.snapshot().truncated and history.snapshot().frames == 36000)
	history.tick("res://main.tscn", false)
	assert(history.snapshot().truncated and history.snapshot().rows.is_empty())
	history.anchor_at("saved", "res://main.tscn")
	assert(not history.snapshot().truncated and history.snapshot().frames == 0)
	for index: int in 5000:
		history.command("wave.start", {"wave": index})
	assert(history.snapshot().rows.size() == 5000)
	history.command("wave.start", {"wave": 0})
	assert(history.snapshot().truncated)
	var errors: Logger = load("res://addons/godot_debug/runtime/evidence_log.gd").new()
	var none: Array[ScriptBacktrace] = []
	for index: int in 60:
		for repeat: int in 2:
			errors._log_error("f", "a.cpp", index, "", "x".repeat(900), false, 0, none)
	assert(errors.latest().size() == 50 and errors.latest().back().count == 2)
	assert(errors.latest().back().message.length() == 500)
	for index: int in 300:
		run("state.snapshot")
	run("wave.start", {"wave": 1})
	for index: int in 300:
		run("state.snapshot")
	var commands: Array = run("report.history").value.commands
	assert(commands.size() == 200 and commands[0].id == "wave.start")
	var evidence: Node = registry.get_node("Evidence")
	var big := {"metrics": [], "spikes": [{"ms": 30}], "errors": [], "state": null, "history": {}}
	for index: int in 120:
		big.metrics.append({"index": index, "pad": "x".repeat(20000)})
	var fitted: Dictionary = JSON.parse_string(evidence._fit(big).get_string_from_utf8())
	assert(fitted.metrics.size() > 0 and fitted.metrics.back().index == 119)
	assert(fitted.spikes.size() == 1)
	assert(evidence.capture("../escape") == ERR_INVALID_PARAMETER)
"""


class Play:
    """One scratch game: `drive` plays it, the CLI imports and replays what it saved."""

    def __init__(
        self, project: Path, godot: GodotBinary, capsys: pytest.CaptureFixture[str]
    ) -> None:
        self.project, self._godot, self._capsys = project, godot, capsys
        runtime = project / "addons/godot_debug/runtime"
        runtime.mkdir(parents=True)
        shutil.copy(DATA / "boot.gd", runtime.parent)
        for name in RUNTIME:
            shutil.copy(DATA / f"{name}.gd", runtime)
        (project / "debug").mkdir()
        adapter = Path(__file__).with_name("test_debug_evidence_adapter.gd")
        shutil.copy(adapter, project / "debug/debug_adapter.gd")
        walk = 'Object(InputEventKey,"physical_keycode":87)'
        with (project / "project.godot").open("a") as settings:
            settings.write(
                '\n[autoload]\nGodotDebug="*res://addons/godot_debug/boot.gd"\n\n[input]\n'
                f'walk={{\n"deadzone": 0.2,\n"events": [{walk}]\n}}\n'
            )
        assert self.cli("report-setup", "--project-id", "game", "--apply")["ok"]

    def cli(self, *args: str) -> Json:
        main([*args, "--project", str(self.project)])
        reply: Json = json.loads(self._capsys.readouterr().out.splitlines()[-1])
        return reply

    def drive(self, script: str, *command: str | Path, allowed: str = "") -> Path:
        """Plays the script in the editor build, or in the given command's build."""
        (self.project / "driver.gd").write_text(DRIVER + script)
        editor = (self._godot.path, "--headless", "--path", self.project)
        args = [*(command or editor), "--fixed-fps", "60", "--", "--drive=res://driver.gd"]
        result = subprocess.run(
            args,
            env={**os.environ, "XDG_DATA_HOME": str(self.project.parent / "user")},
            capture_output=True,
            text=True,
            timeout=60,
        )
        log = result.stdout + result.stderr
        assert "DRIVE_OK" in log, log
        errors = [line for line in log.splitlines() if "ERROR" in line]
        assert all(allowed and allowed in line for line in errors), log
        folders = (self.project.parent / "user").rglob("godot-reports/game")
        return next(folders, self.project)

    def export(self, script: str) -> Path:
        (self.project / "driver.gd").write_text(DRIVER + script)
        (self.project / "export_presets.cfg").write_text(PRESET)
        build = self.project.parent / "build/game.x86_64"
        build.parent.mkdir()
        flags = ["--headless", "--path", str(self.project), "--export-release", "Playtest"]
        done = subprocess.run(
            [str(self._godot.path), *flags, str(build)], capture_output=True, text=True, timeout=120
        )
        assert build.is_file(), done.stdout + done.stderr
        return build

    def report(self, spool: Path) -> tuple[str, Json]:
        reply = self.cli("report", "import", str(spool), "--project-id", "game", "--evidence")
        assert reply["ok"], reply
        assert reply["evidence_imported"] >= 1
        report_id = next(spool.glob("*.json")).stem
        context: Json = json.loads((spool / "evidence" / report_id / "context.json").read_text())
        return report_id, context


@pytest.fixture
def play(
    make_project: ProjectFactory,
    real_godot: GodotBinary,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> Play:
    monkeypatch.setenv("GODOT_BIN", str(real_godot.path))
    return Play(make_project(GAME), real_godot, capsys)


@pytest.mark.parametrize(
    ("script", "anchor", "frames"), [(LAUNCH, "launch", 10), (CHECKPOINT, "checkpoint", 8)]
)
def test_a_session_replays_to_the_captured_hash(
    play: Play, script: str, anchor: str, frames: int
) -> None:
    report_id, context = play.report(play.drive(script))
    history = context["history"]
    assert (history["anchor"], history["frames"]) == (anchor, frames), history
    assert not any(str(row.get("do", "")).startswith("time.") for row in history["rows"])
    reply = play.cli("report", "propose-replay", report_id, "--run")
    assert (reply["status"], reply["reason"]) == ("confirmed", "ok"), reply
    game = play.project / "main.gd"
    game.write_text(game.read_text().replace("SPEED := 1.0", "SPEED := 2.0"))
    reply = play.cli("report", "propose-replay", report_id, "--run")
    assert (reply["status"], reply["reason"]) == ("proposed", "mismatch"), reply


def test_typed_text_private_arguments_and_home_paths_stay_out(play: Play) -> None:
    spool = play.drive(PRIVATE)
    report_id, context = play.report(spool)
    text = (spool / "evidence" / report_id / "context.json").read_text()
    assert "hunter2" not in text
    assert "/home/" not in text
    history = context["history"]
    assert [row.get("do") for row in history["rows"]] == ["login", "wave.start"]
    assert {"typed_text", "unmapped_input"} <= set(history["warnings"])
    snapshot = context["state"]["snapshot"]
    assert {key: snapshot[key] for key in ("bad", "at", "file")} == {
        "bad": None,
        "at": "(1.0, 1.0)",
        "file": "<home>/save",
    }
    assert play.cli("report", "propose-replay", report_id)["reason"] == "redacted_input"


def test_notes_keep_the_moment_before_the_editor_opened(play: Play) -> None:
    spool = play.drive(NOTES)
    report_id, context = play.report(spool)
    notes = [json.loads(p.read_text()) for p in spool.glob(f"evidence/{report_id}/notes/*/*.json")]
    assert sorted(note["history"]["frames"] for note in notes) == [2, 5]
    assert context["history"]["rows"] == []
    assert "report.open" not in {row["id"] for note in notes for row in note["commands"]}
    assert not list(spool.rglob("frame.png"))


def test_the_same_engine_error_confirms_an_error_report(play: Play) -> None:
    report_id, context = play.report(play.drive(BROKEN, allowed="is lost"))
    assert context["errors"][-1]["script"].startswith("res://debug/debug_adapter.gd:")
    reply = play.cli("report", "propose-replay", report_id, "--run")
    assert reply["criterion"]["message"] == "door # is lost in <home>/map"
    assert reply["status"] == "confirmed", reply


def test_buffers_stay_bounded(play: Play) -> None:
    play.drive(BOUNDS)


def test_a_renderer_adds_the_frame(play: Play, real_godot: GodotBinary) -> None:
    try:
        display = find_display(os.environ)
    except NoDisplay as error:
        pytest.skip(str(error))
    head = (*display.wrapper, str(real_godot.path), *display.args)
    spool = play.drive(LAUNCH, *head, "--path", play.project)
    report_id, _ = play.report(spool)
    frame = (spool / "evidence" / report_id / "frame.png").read_bytes()
    assert frame.startswith(b"\x89PNG")
    assert int.from_bytes(frame[16:20]) == 1152


def test_a_release_export_reports_an_error_the_editor_confirms(play: Play) -> None:
    if not (TEMPLATES / "linux_release.x86_64").is_file():
        pytest.skip(f"no export templates in {TEMPLATES}")
    build = play.export(EXPORTED)
    spool = play.drive(EXPORTED, build, "--headless", allowed="is lost")
    report_id, context = play.report(spool)
    assert "editor" not in context["features"]
    assert context["build"]["debug"] is False
    assert len(list(spool.glob(f"evidence/{report_id}/notes/*/context.json"))) == 1
    reply = play.cli("report", "propose-replay", report_id, "--run")
    assert reply["status"] == "confirmed", reply
