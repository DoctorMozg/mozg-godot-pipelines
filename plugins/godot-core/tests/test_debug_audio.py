"""The in-game sound preview, judged by the PCM its buses carried in a scratch game."""

from __future__ import annotations

from pathlib import Path

import pytest
from godotkit.locate import GodotBinary
from test_debug_audio_rig import PLAIN_SOURCE, SoundGame, pulse, write_bundle

pytestmark = pytest.mark.live_godot

# A positioned source two metres in front of the camera.
SOURCE_3D = """
func make_source() -> AudioStreamPlayer3D:
	var camera := Camera3D.new()
	add_child(camera)
	var player := AudioStreamPlayer3D.new()
	player.name = "Hit"
	player.bus = &"SFX"
	player.position = Vector3(0, 0, -2)
	player.max_polyphony = 3
	player.stream = AudioStreamWAV.load_from_file("res://low.wav")
	add_child(player)
	return player


"""


@pytest.fixture
def game(tmp_path: Path, real_godot: GodotBinary) -> SoundGame:
    project = tmp_path / "game"
    project.mkdir()
    return SoundGame(project, real_godot)


class TestModes:
    def test_variants_differ_and_gain_applies_once_in_each_mode(self, game: SoundGame) -> None:
        game.bundle(gain_db=-6)
        out = game.run(
            PLAIN_SOURCE
            + """func scenario() -> Variant:
	var player := make_source()
	preview.register_cue(&"hit", func() -> Node: return player, fire.bind(player))
	var rows := {}
	for mode: StringName in [&"mix", &"solo"]:
		for variant: StringName in [&"A", &"B"]:
			clear()
			var result: Dictionary = preview.play(&"hit", variant, mode)
			await wait(0.5)
			rows["%s%s" % [mode, variant]] = heard(&"SFX").merged({"ok": result.ok})
	return {"rows": rows, "ended": ended}
"""
        )
        for key, row in out["rows"].items():
            assert row["ok"], out
            assert row["hz"] == pytest.approx(440 if key.endswith("A") else 880, rel=0.03), out
            # 0.5 full scale at -6 dB once is 0.2506; twice would be 0.126.
            assert row["peak"] == pytest.approx(0.2506, rel=0.03), out
            assert row["pulses"] == 1, out
        assert out["ended"] == [["hit", v, "finished"] for v in ("A", "B", "A", "B")]

    def test_a_3d_event_keeps_its_place_and_is_restored(self, game: SoundGame) -> None:
        game.bundle()
        out = game.run(
            SOURCE_3D
            + """func scenario() -> Variant:
	var player := make_source()
	preview.register_cue(&"hit", func() -> Node: return player, player.play)
	var rows := {"before": player_state(player)}
	for variant: StringName in [&"A", &"B"]:
		clear()
		var result: Dictionary = preview.play(&"hit", variant, &"mix")
		rows[variant + "during"] = player_state(player)
		await wait(0.6)
		rows[variant] = heard(&"SFX")
		rows[variant + "after"] = player_state(player)
	return rows
"""
        )
        assert out["A"]["hz"] == pytest.approx(440, rel=0.03), out
        assert out["B"]["hz"] == pytest.approx(880, rel=0.03), out
        # Same place, same attenuation: only the stream changed.
        assert out["A"]["peak"] == pytest.approx(out["B"]["peak"], rel=0.05)
        assert out["Aduring"][0] != out["before"][0]
        assert out["Aduring"][1:] == out["before"][1:]
        assert out["Aafter"] == out["Bafter"] == out["before"]

    def test_bursts_overlap_and_variations_play_in_order(self, game: SoundGame) -> None:
        game.bundle()
        takes = [pulse(game.project / f"take{hz}.wav", hz) for hz in (300, 600, 1200)]
        write_bundle(game.project, "step", {"A": takes, "B": takes[::-1]})
        out = game.run(
            PLAIN_SOURCE
            + """func scenario() -> Variant:
	var player := make_source()
	var source := func() -> Node: return player
	preview.register_cue(&"hit", source, player.play)
	preview.register_cue(&"step", source, player.play)
	var rows := {}
	for mode: StringName in [&"mix", &"solo"]:
		clear()
		preview.play(&"hit", &"A", mode, 3)
		await wait(0.8)
		rows[mode + "burst"] = heard(&"SFX")
		clear()
		var files := []
		preview.play(&"step", &"B", mode)
		while not preview.now_playing().is_empty():
			if not preview.now_playing().file in files:
				files.append(preview.now_playing().file)
			await get_tree().process_frame
		await wait(0.1)
		rows[mode + "files"] = files
		rows[mode + "tones"] = tones(&"SFX")
	return rows
"""
        )
        for mode in ("mix", "solo"):
            burst = out[f"{mode}burst"]
            # Three 0.2 s pulses 0.12 s apart last 0.44 s as one overlapping sound.
            assert burst["pulses"] == 1, out
            assert burst["s"] == pytest.approx(0.44, abs=0.06), out
            assert burst["peak"] > 0.55, out
            assert out[f"{mode}files"] == [0, 1, 2], out
            # A slice that spans two files matches neither tone and is skipped.
            slices = out[f"{mode}tones"]
            clear = [t for hz in slices for t in (1200, 600, 300) if abs(hz - t) <= 20]
            assert list(dict.fromkeys(clear)) == [1200, 600, 300], out
            assert clear == sorted(clear, reverse=True), out

    def test_loop_runs_over_its_seam_until_stopped(self, game: SoundGame) -> None:
        loop = {"edit/loop_mode": 2, "edit/loop_begin": 2400, "edit/loop_end": 7200}
        game.bundle(loader=loop, loop={"mode": "forward", "begin_s": 0.05})
        out = game.run(
            """func scenario() -> Variant:
	preview.play(&"hit", &"A", &"solo")
	clear()
	await wait(0.8)
	var playing := heard(&"SFX")
	preview.stop()
	return {"playing": playing, "silent": await falls_silent(&"SFX"), "ended": ended}
"""
        )
        assert out["playing"]["pulses"] == 1, out
        assert out["playing"]["s"] > 0.6, out
        assert out["playing"]["hz"] == pytest.approx(440, rel=0.05)
        assert out["silent"] is True, out
        assert out["ended"] == [["hit", "A", "stopped"]]


class TestRestore:
    def test_stop_resumes_the_games_own_sound(self, game: SoundGame) -> None:
        pulse(game.project / "low.wav", 440, seconds=2.0)
        game.bundle()
        out = game.run(
            PLAIN_SOURCE
            + """func scenario() -> Variant:
	var player := make_source()
	preview.register_cue(&"hit", func() -> Node: return player, fire.bind(player))
	player.play()
	await wait(0.4)
	var before := player_state(player)
	preview.play(&"hit", &"B", &"mix")
	await wait(0.1)
	preview.stop()
	return [before, player_state(player), player.playing, player.get_playback_position()]
"""
        )
        assert out[0] == out[1]
        assert out[2] is True
        assert 0.2 < out[3] < 0.7, out

    def test_failures_leave_the_player_as_it_was(self, game: SoundGame) -> None:
        game.bundle()
        out = game.run(
            PLAIN_SOURCE
            + """func replace(player: Node) -> void:
	player.stream = AudioStreamWAV.new()
	player.play()


func replace_later(player: Node) -> void:
	player.play()
	await get_tree().process_frame
	await get_tree().process_frame
	player.stream = AudioStreamWAV.new()


func scenario() -> Variant:
	var player := make_source()
	var source := func() -> Node: return player
	var before := player_state(player)
	var rows := []
	var silent := func() -> void: pass
	for trigger: Callable in [replace.bind(player), replace_later.bind(player), silent]:
		preview.register_cue(&"hit", source, trigger)
		rows.append(preview.play(&"hit", &"A", &"mix").error)
		await wait(1.3)
		rows.append(player_state(player) == before)
		preview.unregister_cue(&"hit")
	return {"rows": rows, "ended": ended}
"""
        )
        assert out["rows"] == ["stream_overridden", True, "", True, "", True], out
        assert [row[2] for row in out["ended"]] == ["stream_overridden", "not_played"], out

    def test_leaving_scenes_ends_the_preview(self, game: SoundGame) -> None:
        game.bundle(loader={"edit/loop_mode": 2})
        out = game.run(
            PLAIN_SOURCE
            + """func scenario() -> Variant:
	var player := make_source()
	var own := player.stream
	var source := func() -> Node: return player
	preview.register_cue(&"hit", source, player.play)
	preview.play(&"hit", &"A", &"mix")
	await wait(0.1)
	remove_child(player)
	var removed := player.stream == own
	add_child(player)
	preview.play(&"hit", &"A", &"mix")
	player.free()
	var gone: Dictionary = preview.play(&"hit", &"A", &"mix")
	var again: int = preview.register_cue(&"hit", source, func() -> void: pass)
	preview.unregister_cue(&"hit")
	preview.set_bus_mute(&"UI", true)
	preview.play(&"hit", &"A", &"solo")
	get_tree().root.remove_child(preview)
	preview.free()
	var solo := AudioServer.is_bus_solo(AudioServer.get_bus_index(&"SFX"))
	return [removed, gone.error, again, solo, AudioServer.is_bus_mute(2), ended]
"""
        )
        assert out[:5] == [True, "not_provided", 0, False, False], out
        assert [row[2] for row in out[5]] == ["source_left", "source_left", "stopped"], out
