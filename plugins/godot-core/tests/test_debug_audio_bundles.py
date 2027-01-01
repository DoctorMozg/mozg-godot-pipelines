"""Bus controls, refusals by name, and bundles made by the real audiokit and assetkit."""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

import pytest
from godotkit.locate import GodotBinary
from test_debug_audio_rig import PLAIN_SOURCE, SCRIPT, SoundGame, pulse, write_bundle

pytestmark = pytest.mark.live_godot


@pytest.fixture
def game(tmp_path: Path, real_godot: GodotBinary) -> SoundGame:
    project = tmp_path / "game"
    project.mkdir()
    return SoundGame(project, real_godot)


class TestBuses:
    def test_solo_silences_others_and_flags_come_back(self, game: SoundGame) -> None:
        game.bundle(loader={"edit/loop_mode": 2})
        out = game.run(
            PLAIN_SOURCE
            + """func scenario() -> Variant:
	var other := AudioStreamPlayer.new()
	other.name = "Music"
	other.bus = &"UI"
	var looped := {"edit/loop_mode": 2, "edit/loop_end": -1}
	other.stream = AudioStreamWAV.load_from_file("res://high.wav", looped)
	add_child(other)
	other.play()
	await wait(0.2)
	var out := {"alone": heard(&"Master")}
	preview.set_bus_solo(&"UI", true)
	out.merge({"played": preview.play(&"hit", &"A", &"solo")})
	await wait(0.1)
	clear()
	await wait(0.4)
	out.master = heard(&"Master")
	out.voices = preview.list_voices()
	preview.stop()
	out.ui_solo = AudioServer.is_bus_solo(2)
	out.sfx_solo = AudioServer.is_bus_solo(1)
	preview.restore_buses()
	out.restored = AudioServer.is_bus_solo(2)
	preview.set_bus_mute(&"SFX", true)
	other.stop()
	var player := make_source()
	preview.register_cue(&"hit", func() -> Node: return player, player.play)
	out.quiet = await falls_silent(&"Master")
	for mode: StringName in [&"mix", &"solo"]:
		out[mode + "_warnings"] = preview.play(&"hit", &"A", mode).value.warnings
		await wait(0.1)
		clear()
		await wait(0.2)
		out[mode + "_peak"] = heard(&"Master").peak
		preview.stop()
	preview.set_bus_solo(&"UI", true)
	out.elsewhere = preview.play(&"hit", &"A", &"mix").value.warnings
	preview.stop()
	preview.set_bus_solo(&"UI", false)
	out.buses = preview.list_buses()
	out.missing = preview.set_bus_mute(&"Nope", true)
	return out
"""
        )
        assert out["alone"]["hz"] == pytest.approx(880, rel=0.03), out
        # Both tones loop from here on, and only the solo bus reaches Master.
        assert out["master"]["hz"] == pytest.approx(440, rel=0.03), out
        voices = {v["name"]: v for v in out["voices"]}
        assert voices["Music"]["bus"] == "UI"
        assert voices["Solo"]["bus"] == "SFX"
        assert (out["ui_solo"], out["sfx_solo"], out["restored"]) == (True, False, False)
        assert out["quiet"] is True, out
        assert (out["mix_warnings"], out["mix_peak"]) == (["bus_muted"], 0), out
        # Godot plays a soloed bus even when it is muted.
        assert (out["solo_warnings"], out["solo_peak"] > 0.4) == ([], True), out
        assert out["elsewhere"] == ["other_bus_solo"]
        assert [b["name"] for b in out["buses"]] == ["Master", "SFX", "UI"]
        assert [b["mute"] for b in out["buses"]] == [False, True, False]
        assert out["missing"]["error"] == "missing_bus"

    def test_wrong_buses_are_errors_not_master(self, game: SoundGame) -> None:
        game.bundle("lost", bus="Nope")
        game.bundle("hit", bus="UI")
        out = game.run(
            PLAIN_SOURCE
            + """func scenario() -> Variant:
	var player := make_source()
	preview.register_cue(&"hit", func() -> Node: return player, player.play)
	return [preview.play(&"lost", &"A", &"solo").error, preview.play(&"hit", &"A", &"mix").error]
"""
        )
        assert out == ["missing_bus", "bus_mismatch"]


class TestBundles:
    def test_errors_by_name(self, game: SoundGame) -> None:
        game.bundle()
        (game.bundle("changed") / "A/1.audio").write_bytes(b"other")
        junk = game.project / "junk.wav"
        junk.write_bytes(b"not audio")
        write_bundle(game.project, "junk", {"A": [junk], "B": [junk]})
        escaping = game.bundle("escaping") / "manifest.json"
        escaping.write_text(escaping.read_text().replace("A/1.audio", "../hit/A/1.audio"))
        (game.bundle("broken") / "manifest.json").write_text("{")
        game.bundle("no_loop", loop=None)
        out = game.run(
            """func scenario() -> Variant:
	var errors := {}
	for cue: String in ["changed", "escaping", "broken", "no_loop", "junk", "nothing"]:
		errors[cue] = preview.play(cue, &"A", &"solo").error
	errors.variant = preview.play(&"hit", &"C", &"solo").error
	errors.mode = preview.play(&"hit", &"A", &"loud").error
	errors.repeat = preview.play(&"hit", &"A", &"solo", 0).error
	errors.unregistered = preview.play(&"hit", &"A", &"mix").error
	get_tree().paused = true
	errors.paused_solo = preview.play(&"hit", &"A", &"solo").error
	var player := AudioStreamPlayer.new()
	player.bus = &"SFX"
	add_child(player)
	var source := func() -> Node: return player
	errors.registered = preview.register_cue(&"hit", source, player.play)
	errors.twice = preview.register_cue(&"hit", source, player.play)
	errors.empty = preview.register_cue(&"", source, Callable())
	errors.paused_mix = preview.play(&"hit", &"A", &"mix").error
	preview.stop()
	return errors
"""
        )
        assert out == {
            "changed": "hash_mismatch",
            "escaping": "bad_manifest",
            "broken": "bad_manifest",
            "no_loop": "bad_manifest",
            "junk": "unsupported_format",
            "nothing": "not_provided",
            "variant": "bad_args",
            "mode": "bad_args",
            "repeat": "bad_args",
            "unregistered": "not_provided",
            "paused_solo": "",
            "registered": 0,
            "twice": 32,
            "empty": 31,
            "paused_mix": "paused",
        }

    def test_the_menu_sees_what_audiokit_registered(self, game: SoundGame) -> None:
        plugins = SCRIPT.parents[3]
        kits = {name: plugins / name / "bin" for name in ("godot-assets", "godot-audio")}

        def kit(path: Path, *args: str) -> dict[str, dict[str, object]]:
            command = [str(path), *args, "--project", str(game.project)]
            env = {"PATH": "/usr/bin:/bin", "ASSETKIT": str(kits["godot-assets"] / "assetkit")}
            done = subprocess.run(command, capture_output=True, text=True, check=False, env=env)
            assert done.returncode == 0, done
            out: dict[str, dict[str, object]] = json.loads(done.stdout.splitlines()[-1])
            return out

        assetkit, audiokit = kits["godot-assets"] / "assetkit", kits["godot-audio"] / "audiokit"
        new = ("new", "--family", "audio", "--kind", "audio", "--title", "hit")
        asset = str(kit(assetkit, *new)["asset"]["id"])
        versions = []
        for hz in (440, 880):
            path = pulse(game.project / f"registry/staging/{asset}/{hz}/hit.wav", hz)
            relative = path.relative_to(game.project).as_posix()
            add = ("version", "add", asset, "--file", relative)
            flags = ("--origin", "human", "--license", "CC0-1.0")
            versions.append(kit(assetkit, *add, *flags)["version"])
        pulse(game.project / "audio/hit.wav", 440)
        source = {"type": "human"}
        cue = {"kind": "sfx", "bus": "SFX", "files": ["audio/hit.wav"], "gain_db": -6}
        sheet = {"mix_rate": 48000, "buses": ["Master", "SFX"]}
        sheet["cues"] = {"hit": cue | {"asset": asset, "source": source}}
        (game.project / "audio/cues.json").write_text(json.dumps(sheet))
        ids = [str(v["id"]) for v in versions]
        registry = game.project / "registry"
        before = {p: p.read_bytes() for p in registry.rglob("*.json")}
        kit(audiokit, "preview", "hit", "--versions", *ids)
        out = game.run(
            """func scenario() -> Variant:
	var played: Dictionary = preview.play(&"hit", &"A", &"solo")
	return {"cues": preview.list_cues(), "played": played.value, "now": preview.now_playing()}
"""
        )
        assert {p: p.read_bytes() for p in registry.rglob("*.json")} == before
        (row,) = out["cues"]
        assert (row["cue"], row["asset"], row["bus"], row["gain_db"]) == ("hit", asset, "SFX", -6)
        assert (row["modes"], row["error"]) == (["solo"], "")
        for name, version in zip("AB", versions, strict=True):
            shown = row["variants"][name]
            assert shown["version_id"] == version["id"]
            recorded = version["files"]
            assert isinstance(recorded, list)
            assert shown["files"][0]["sha256"] == recorded[0]["sha256"]
        assert [row["variants"][v]["current"] for v in "AB"] == [False, True]
        assert out["played"]["version_id"] == out["now"]["version_id"] == ids[0]
        assert (
            out["now"]["sha256"]
            == hashlib.sha256((registry / f"staging/{asset}/440/hit.wav").read_bytes()).hexdigest()
        )
