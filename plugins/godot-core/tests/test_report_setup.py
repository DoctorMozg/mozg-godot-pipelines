"""Preview and activate the local reporting bridge."""

import json
import os
import subprocess
from pathlib import Path

import pytest
from godotkit.cli import main
from godotkit.locate import GodotBinary


def install(project: Path, *flags: str) -> int:
    return main(["report-setup", "--project", str(project), "--project-id", "scratch", *flags])


def test_preview_and_apply(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    config = tmp_path / "project.godot"
    original = 'config_version=5\n\n[input]\nplayer_action={\n"deadzone": 0.5,\n"events": []\n}\n'
    config.write_text(original)
    assert install(tmp_path) == 0
    assert "GodotReport" in json.loads(capsys.readouterr().out)["diff"]
    assert list(tmp_path.iterdir()) == [config]
    assert config.read_text() == original
    assert install(tmp_path, "--apply") == 0
    after = config.read_text()
    assert "player_action=" in after
    assert after.count("[input]") == 1
    assert install(tmp_path, "--apply") == 0
    assert config.read_text() == after
    script = tmp_path / "addons/godot_report/report.gd"
    script.write_text("# game-owned edit")
    assert install(tmp_path, "--apply") != 0
    assert script.read_text() == "# game-owned edit"


@pytest.mark.live_godot
def test_bridge_marks_after_restart(
    tmp_path: Path, real_godot: GodotBinary, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "project.godot").write_text(
        'config_version=5\n[application]\nconfig/name="ReportScratch"\n'
    )
    assert install(tmp_path, "--apply") == 0
    (tmp_path / "check.gd").write_text(
        """extends SceneTree

func _initialize() -> void:
	check.call_deferred()

func _press(button: JoyButton) -> void:
	var pad := InputEventJoypadButton.new()
	pad.button_index = button
	pad.pressed = true
	Input.parse_input_event(pad)
	Input.flush_buffered_events()
	pad.pressed = false
	Input.parse_input_event(pad)
	Input.flush_buffered_events()

func check() -> void:
	var bridge := root.get_node("GodotReport")
	assert(bridge.process_mode == Node.PROCESS_MODE_ALWAYS)
	paused = true
	var event := InputEventKey.new()
	event.physical_keycode = KEY_F8
	event.pressed = true
	Input.parse_input_event(event)
	Input.flush_buffered_events()
	event.echo = true
	Input.parse_input_event(event)
	Input.flush_buffered_events()
	assert(paused)
	var previous := Button.new()
	root.add_child(previous)
	previous.grab_focus()
	_press(JOY_BUTTON_LEFT_STICK)
	var panel: PanelContainer = bridge._editor
	assert(panel.visible and root.gui_get_focus_owner() == panel._reports)
	assert(panel._reports.item_count >= 1)
	panel._screenshot()
	assert(panel._feedback.text == "Viewport screenshot unavailable.")
	if FileAccess.file_exists("user://second-run"):
		assert(panel._reports.item_count == 2)
		panel._note.text = "Added after restart."
		panel._save_note()
	else:
		FileAccess.open("user://second-run", FileAccess.WRITE).close()
		panel._note.text = "Cancelled."
	_press(JOY_BUTTON_LEFT_STICK)
	assert(not panel.visible and paused and root.gui_get_focus_owner() == previous)
	print("GODOT_REPORT_OK")
	quit()
"""
    )
    for _ in range(2):
        result = subprocess.run(
            [str(real_godot.path), "--headless", "--path", str(tmp_path), "-s", "res://check.gd"],
            env={**os.environ, "XDG_DATA_HOME": str(tmp_path / "userdata")},
            capture_output=True,
            text=True,
            timeout=20,
        )
        assert "GODOT_REPORT_OK" in result.stdout, result
        assert "ERROR" not in result.stderr, result
    records = list((tmp_path / "userdata").rglob("godot-reports/scratch/*.json"))
    assert len(records) == 2
    for record in records:
        data = json.loads(record.read_text())
        assert data["id"] == record.stem
        assert data["project_id"] == "scratch"
        assert data["marker"] is True
        assert "scene" not in data

    events = list((tmp_path / "userdata").rglob("godot-reports/scratch/events/*.json"))
    assert len(events) == 1
    note = json.loads(events[0].read_text())
    assert note["text"] == "Added after restart."
    assert note["report_id"] in {record.stem for record in records}

    capsys.readouterr()
    flags = ["--project", str(tmp_path), "--project-id", "scratch"]
    spool = ["report", "import", str(records[0].parent), *flags]
    assert main(spool) == 0
    imported = json.loads(capsys.readouterr().out)
    assert imported["imported"] == 2
    assert imported["events_imported"] == 1
    assert main(["report", "add", "--source", "chat", "Same exit still blocked", *flags]) == 0
    chat = json.loads(capsys.readouterr().out)["id"]
    assert main(spool) == 0
    repeated = json.loads(capsys.readouterr().out)
    assert repeated["duplicate"] == 2
    assert repeated["events_duplicate"] == 1
    assert main(["report", "list", *flags]) == 0
    saved = json.loads(capsys.readouterr().out)
    assert {row["id"] for row in saved["reports"]} == {chat, *(path.stem for path in records)}
    assert saved["events"] == [note]
