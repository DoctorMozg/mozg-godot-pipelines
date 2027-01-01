"""Sound bundles in real exports: a playtest build plays every format, a public one has none."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest
from godotkit.locate import GodotBinary
from test_debug_audio_rig import SoundGame, write_bundle

pytestmark = pytest.mark.live_godot

TEMPLATES = Path.home() / ".local/share/godot/export_templates"
TOOLS = "addons/godot_debug/runtime/*,debug/*"
PRESET = """[preset.{index}]

name="{name}"
platform="Linux"
runnable=true
custom_features="{features}"
export_filter="all_resources"
include_filter="{include}"
exclude_filter="{exclude}"
export_path=""

[preset.{index}.options]

binary_format/embed_pck=false
binary_format/architecture="x86_64"

"""
SCENARIO = """func scenario() -> Variant:
	var rows := {"editor": OS.has_feature("editor")}
	for cue: String in ["wav", "ogg", "mp3"]:
		for variant: StringName in [&"A", &"B"]:
			clear()
			var result: Dictionary = preview.play(cue, variant, &"solo")
			var stream: AudioStream = preview.get_node("Solo").stream
			await wait(0.7)
			var row := heard(&"SFX").merged({"error": result.error})
			preview.stop()
			if stream is AudioStreamWAV:
				row.loop = [stream.loop_mode, stream.loop_begin, stream.loop_end]
			elif stream != null:
				row.loop = [stream.loop, stream.loop_offset]
			rows[cue + variant] = row
			await wait(0.1)
	return rows
"""


@pytest.fixture
def exported(tmp_path: Path, real_godot: GodotBinary) -> SoundGame:
    """A game with looping WAV, Ogg and MP3 bundles and one preset of each kind."""
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        pytest.skip("ffmpeg makes the Ogg and MP3 pulses")
    project = tmp_path / "game"
    project.mkdir()
    game = SoundGame(project, real_godot)
    sources = tmp_path / "sources"
    sources.mkdir()
    for suffix in ("wav", "ogg", "mp3"):
        for name in ("low", "high"):
            out = sources / f"{name}.{suffix}"
            command = [ffmpeg, "-v", "error", "-i", str(project / f"{name}.wav"), str(out)]
            subprocess.run(command, check=True)
        sounds = {"A": [sources / f"low.{suffix}"], "B": [sources / f"high.{suffix}"]}
        loop = (
            {"edit/loop_mode": 2, "edit/loop_begin": 2400, "edit/loop_end": 7200}
            if suffix == "wav"
            else {"loop": True, "loop_offset": 0.05}
        )
        write_bundle(project, suffix, sounds, loop)
    presets = [
        {"name": "Playtest", "features": "godot_debug", "include": TOOLS, "exclude": ""},
        {"name": "Public", "features": "", "include": "", "exclude": TOOLS},
    ]
    text = "".join(PRESET.format(index=i, **preset) for i, preset in enumerate(presets))
    (project / "export_presets.cfg").write_text(text, encoding="utf-8")
    game.script(SCENARIO)
    return game


def export_pack(game: SoundGame, preset: str) -> Path:
    pack = game.project.parent / f"{preset}.pck"
    command = [str(game.binary.path), "--headless", "--path", str(game.project)]
    done = subprocess.run(
        [*command, "--export-pack", preset, str(pack)],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert pack.is_file(), done.stdout + done.stderr
    return pack


def test_playtest_export_plays_every_format(exported: SoundGame) -> None:
    template = TEMPLATES / ".".join(exported.binary.version.split(".")[:4])
    runner = template / "linux_release.x86_64"
    if not runner.is_file():
        pytest.skip(f"no export template at {runner}")
    pack = export_pack(exported, "Playtest")
    # A release build plays the pack named after it; a hard link spares the disk 70 MB.
    build = pack.with_suffix(".x86_64")
    try:
        os.link(runner, build)
    except OSError:
        shutil.copy(runner, build)
    out = exported.result([str(build), "--headless", "--audio-driver", "Dummy"])
    build.unlink()
    assert out["editor"] is False
    for cue in ("wav", "ogg", "mp3"):
        for variant, hz in (("A", 440), ("B", 880)):
            row = out[cue + variant]
            assert row["error"] == "", out
            assert row["hz"] == pytest.approx(hz, rel=0.08), out
            # The 0.2 s pulse loops, so it sounds well past its own length.
            assert row["s"] > 0.45, out
            wanted = [1, 2400, 7200] if cue == "wav" else [True, 0.05]
            assert row["loop"] == pytest.approx(wanted), out


def test_public_export_holds_no_sound_bundle(exported: SoundGame) -> None:
    playtest = export_pack(exported, "Playtest").read_bytes()
    public = export_pack(exported, "Public").read_bytes()
    for path in (b"debug/audio/wav/A/1.audio", b"runtime/audio_preview.gdc"):
        assert path in playtest
        assert path not in public
