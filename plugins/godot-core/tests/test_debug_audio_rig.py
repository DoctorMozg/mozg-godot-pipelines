"""Shared pieces of the audio preview tests: pulses, bundles and a game that measures itself."""

from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import struct
import subprocess
import wave
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from godotkit.locate import GodotBinary

# Any: JSON the scratch game prints and manifests built by hand.
Json = Any
Doc = dict[str, Any]

SCRIPT = Path(__file__).resolve().parents[1] / "data/debug/audio_preview.gd"
RUNTIME = "addons/godot_debug/runtime/audio_preview.gd"
RATE = 48000
OLD, NEW = "01K00000000000000000000AAA", "01K00000000000000000000BBB"
WAV_IMPORT: Doc = {
    "force/8_bit": False,
    "force/mono": False,
    "force/max_rate": False,
    "force/max_rate_hz": 44100,
    "edit/trim": False,
    "edit/normalize": False,
    "edit/loop_mode": 1,
    "edit/loop_begin": 0,
    "edit/loop_end": -1,
    "compress/mode": 0,
}

# The game: an SFX and a UI bus with captures, helpers that wait and measure, then the scenario.
GAME = """extends Node

var preview: Node
var captures: Dictionary[StringName, AudioEffectCapture] = {}
var ended: Array = []


func _ready() -> void:
	for bus_name: StringName in [&"SFX", &"UI"]:
		AudioServer.add_bus()
		AudioServer.set_bus_name(AudioServer.bus_count - 1, bus_name)
	for bus_name: StringName in [&"Master", &"SFX", &"UI"]:
		var effect := AudioEffectCapture.new()
		effect.buffer_length = 5.0
		AudioServer.add_bus_effect(AudioServer.get_bus_index(bus_name), effect)
		captures[bus_name] = effect
	# The bytes are measured before the speakers: a real driver stays quiet.
	AudioServer.set_bus_volume_db(0, -50.0)
	var script: GDScript = load("res://addons/godot_debug/runtime/audio_preview.gd")
	preview = script.new()
	preview.name = "AudioPreview"
	get_tree().root.add_child.call_deferred(preview)
	await get_tree().process_frame
	await get_tree().process_frame
	preview.ended.connect(
		func(c: StringName, v: StringName, r: String) -> void: ended.append([c, v, r])
	)
	var out: Variant = await scenario()
	print("AUDIO_RESULT " + JSON.stringify(out))
	# The audio thread drops stopped voices a mix later; quitting at once reports them as leaks.
	if is_instance_valid(preview):
		preview.stop()
	for child: Node in get_children():
		child.queue_free()
	await wait(0.3)
	get_tree().quit()


func wait(seconds: float) -> void:
	await get_tree().create_timer(seconds, true, false, true).timeout


func clear() -> void:
	for effect: AudioEffectCapture in captures.values():
		effect.clear_buffer()


## Peak, tone and number of separate pulses heard on a bus since the last clear.
func heard(bus_name: StringName) -> Dictionary:
	var effect := captures[bus_name]
	var frames := effect.get_buffer(effect.get_frames_available())
	var peak := 0.0
	var loud := 0
	var rises := 0
	var pulses := 0
	var quiet := 100000
	var before := 0.0
	for frame: Vector2 in frames:
		var value := frame.x
		peak = maxf(peak, maxf(absf(frame.x), absf(frame.y)))
		if absf(value) > 0.001:
			if quiet > 1500:
				pulses += 1
			else:
				loud += quiet + 1
			quiet = 0
			if before <= 0.0 and value > 0.0:
				rises += 1
			before = value
		else:
			quiet += 1
	var tone := rises * AudioServer.get_mix_rate() / loud if loud else 0.0
	return {"peak": peak, "hz": tone, "pulses": pulses, "s": loud / AudioServer.get_mix_rate()}


## True once a bus carries 50 ms of pure silence; a busy machine mixes a stop late.
func falls_silent(bus_name: StringName) -> bool:
	var effect := captures[bus_name]
	for attempt: int in 20:
		effect.clear_buffer()
		while effect.get_frames_available() < AudioServer.get_mix_rate() / 20.0:
			await get_tree().process_frame
		if heard(bus_name).peak == 0.0:
			return true
	return false


## The tone of each 50 ms slice heard since the last clear, silence left out.
func tones(bus_name: StringName) -> Array:
	var effect := captures[bus_name]
	var frames := effect.get_buffer(effect.get_frames_available())
	var size := int(AudioServer.get_mix_rate() / 20.0)
	var found := []
	for start: int in range(0, frames.size() - size, size):
		var rises := 0
		for index: int in range(start + 1, start + size):
			if frames[index - 1].x <= 0.0 and frames[index].x > 0.0:
				rises += 1
		if rises:
			found.append(rises * 20)
	return found


func player_state(player: Node) -> Array:
	var names := ["stream", "volume_db", "pitch_scale", "max_polyphony", "bus", "stream_paused"]
	if "position" in player:
		names.append("position")
	return names.map(func(key: String) -> String: return str(player.get(key)))


"""

PLAIN_SOURCE = """
func make_source() -> AudioStreamPlayer:
	var player := AudioStreamPlayer.new()
	player.bus = &"SFX"
	player.max_polyphony = 4
	player.stream = AudioStreamWAV.load_from_file("res://low.wav")
	add_child(player)
	return player


func fire(player: Node) -> void:
	player.volume_db = -6.0
	player.play()


"""


def pulse(path: Path, hz: float, seconds: float = 0.2, amplitude: float = 0.5) -> Path:
    """A mono 16-bit sine at 48 kHz."""
    path.parent.mkdir(parents=True, exist_ok=True)
    values = (
        int(amplitude * 32767 * math.sin(2 * math.pi * hz * i / RATE))
        for i in range(round(RATE * seconds))
    )
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(RATE)
        out.writeframes(b"".join(struct.pack("<h", v) for v in values))
    return path


def write_bundle(
    project: Path,
    cue: str,
    sounds: Mapping[str, list[Path]],
    loader: Doc | None = None,
    **changes: object,
) -> Path:
    """A bundle as `audiokit preview` writes it; loader adds to each file's `import`."""
    folder = project / "debug/audio" / cue
    variants: Doc = {}
    for (name, files), version in zip(sounds.items(), (OLD, NEW), strict=True):
        entries = []
        for number, source in enumerate(files, start=1):
            copy = folder / f"{name}/{number}.audio"
            copy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, copy)
            kind = source.suffix[1:]
            base = WAV_IMPORT if kind == "wav" else {"loop": False, "loop_offset": 0}
            entries.append(
                {
                    "role": "main",
                    "file": f"{name}/{number}.audio",
                    "source_path": f"registry/staging/{source.name}",
                    "format": kind,
                    "sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
                    "rate": RATE,
                    "import": base | (loader or {}),
                }
            )
        variants[name] = {"version_id": version, "files": entries}
    manifest: Doc = {
        "schema": "audio-preview/1",
        "cue": cue,
        "asset": f"{cue}-a1b2",
        "bus": "SFX",
        "gain_db": 0,
        "loop": {"mode": "none"},
        "current_version": NEW,
        "variants": variants,
    }
    (folder / "manifest.json").write_text(json.dumps(manifest | changes), encoding="utf-8")
    return folder


class SoundGame:
    """A scratch project that runs one scenario and prints what its buses carried."""

    def __init__(self, project: Path, binary: GodotBinary) -> None:
        self.project, self.binary = project, binary
        (project / "project.godot").write_text(
            'config_version=5\n\n[application]\n\nconfig/name="sound"\n'
            'run/main_scene="res://main.tscn"\n',
            encoding="utf-8",
        )
        (project / "main.tscn").write_text(
            '[gd_scene format=3]\n\n[ext_resource type="Script" path="res://main.gd" id="1"]\n\n'
            '[node name="Main" type="Node"]\nscript = ExtResource("1")\n',
            encoding="utf-8",
        )
        installed = project / RUNTIME
        installed.parent.mkdir(parents=True)
        shutil.copyfile(SCRIPT, installed)
        shutil.copy(SCRIPT.with_name("audio_bundle.gd"), installed.parent)
        pulse(project / "low.wav", 440)
        pulse(project / "high.wav", 880)

    def bundle(self, cue: str = "hit", loader: Doc | None = None, **changes: object) -> Path:
        sounds = {"A": [self.project / "low.wav"], "B": [self.project / "high.wav"]}
        return write_bundle(self.project, cue, sounds, loader, **changes)

    def script(self, scenario: str) -> None:
        (self.project / "main.gd").write_text(GAME + scenario, encoding="utf-8")

    def run(self, scenario: str) -> Json:
        self.script(scenario)
        # GODOT_AUDIO_DRIVER=PulseAudio repeats the run on a real driver, 50 dB down.
        driver = os.environ.get("GODOT_AUDIO_DRIVER", "Dummy")
        command = [str(self.binary.path), "--headless", "--audio-driver", driver]
        return self.result([*command, "--path", str(self.project)])

    def result(self, command: list[str]) -> Json:
        done = subprocess.run(
            command,
            env={**os.environ, "XDG_DATA_HOME": str(self.project.parent / "userdata")},
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        output = done.stdout + done.stderr
        lines = [line for line in output.splitlines() if line.startswith("AUDIO_RESULT ")]
        assert len(lines) == 1, output
        assert "SCRIPT ERROR" not in output, output
        assert "leaked" not in output, output
        return json.loads(lines[0].removeprefix("AUDIO_RESULT "))
