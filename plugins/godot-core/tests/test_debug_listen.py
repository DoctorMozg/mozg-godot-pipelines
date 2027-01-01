"""Operate the listening panel, including the empty mix adapter case."""

import shutil
from pathlib import Path

import pytest
from godotkit.locate import GodotBinary
from test_debug_audio_rig import NEW, OLD, SCRIPT, SoundGame


@pytest.mark.live_godot
def test_listening_panel(tmp_path: Path, real_godot: GodotBinary) -> None:
    game = SoundGame(tmp_path, real_godot)
    game.bundle()
    shutil.copyfile(SCRIPT.with_name("listen.gd"), tmp_path / "listen.gd")
    result = game.run(
        """func scenario() -> Variant:
	var panel: Control = load("res://listen.gd").new()
	add_child(panel)
	panel.setup(preview)
	var mix := panel.find_child("Mode", true, false) as OptionButton
	var events := []
	for variant: String in ["A", "B"]:
		panel.find_child(variant, true, false).pressed.emit()
		events.append(preview.now_playing().version_id)
		panel.find_child("Stop", true, false).pressed.emit()
		events.append(preview.now_playing().is_empty())
	return [mix.is_item_disabled(1), events]
"""
    )
    assert result == [True, [OLD, True, NEW, True]]
