"""godotkit debug-setup: preview, install, upgrade, export presets and every refusal."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import xml.etree.ElementTree as ET
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from debug_setup_rig import (
    CSPROJ,
    invoke,
    preset,
    presets,
    sha,
    snapshot,
    write_assets,
    write_bundle,
)
from godotkit import debug_config
from godotkit_rig import HEALTHY_SCRIPT, ProjectFactory

RUNTIME = "addons/godot_debug/runtime/*"
NAMES = ("--public-preset", "Steam", "--public-preset", "Demo", "--playtest-preset", "Playtest")
ADOPT = (*NAMES, "--require", "wave.start")
# Any: the JSON line a command prints, read field by field.
Setup = Callable[..., tuple[int, dict[str, Any]]]


@pytest.fixture
def assets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    data = write_assets(tmp_path / "data")
    monkeypatch.setattr(debug_config, "DATA", data)
    return data


@pytest.fixture
def game(make_project: ProjectFactory, assets: Path) -> Path:
    project = make_project(HEALTHY_SCRIPT)
    (project / "export_presets.cfg").write_text(
        preset(0, "Steam", features="steam", exclude="*.psd")
        + "\n"
        + preset(1, "Demo", features="demo,godot_debug", include="debug/*, notes/*")
        + "\n"
        + preset(2, "Playtest", exclude="debug/*,*.psd")
    )
    (project / "godotkit.json").write_text('{\n  "perf": {"sizes": [1]}\n}\n')
    return project


@pytest.fixture
def run_setup(game: Path, capsys: pytest.CaptureFixture[str]) -> Setup:
    def run(*flags: str) -> tuple[int, dict[str, Any]]:
        code = invoke("debug-setup", game, *flags)
        payload: dict[str, Any] = json.loads(capsys.readouterr().out)
        return code, payload

    return run


class TestInstall:
    def test_preview_shows_every_edit_and_writes_nothing(
        self, game: Path, run_setup: Setup
    ) -> None:
        before = snapshot(game)
        code, payload = run_setup(*ADOPT)
        assert (code, payload["ok"], payload["applied"]) == (0, True, False), payload
        assert payload["create"] == [
            "addons/godot_debug/boot.gd",
            "addons/godot_debug/runtime/registry.gd",
        ]
        for name in ("project.godot", "export_presets.cfg", "godotkit.json"):
            assert f"b/{name}" in payload["diff"]
        assert snapshot(game) == before

    def test_second_apply_changes_nothing(self, game: Path, run_setup: Setup) -> None:
        assert run_setup(*ADOPT, "--apply")[0] == 0
        after = snapshot(game)
        code, payload = run_setup(*ADOPT, "--apply")
        assert (code, payload["diff"], payload["create"], payload["upgrade"]) == (0, "", [], [])
        assert snapshot(game) == after

    def test_settings_keep_what_was_there(self, game: Path, run_setup: Setup) -> None:
        run_setup(*ADOPT, "--apply")
        text = (game / "project.godot").read_text()
        assert 'GodotDebug="*res://addons/godot_debug/boot.gd"' in text
        assert 'run/main_scene="res://main.tscn"' in text
        config = json.loads((game / "godotkit.json").read_text())
        assert config == {"perf": {"sizes": [1]}, "debug": {"required": ["wave.start"]}}
        assert (game / "export_presets.cfg").read_text().count('name=\\"not a preset\\"') == 3

    def test_presets_get_their_filters_and_features(self, game: Path, run_setup: Setup) -> None:
        (game / "addons/godot_report").mkdir(parents=True)
        (game / "addons/godot_report/report.gd").write_text("extends Node\n")
        run_setup(*ADOPT, "--apply")
        found = presets(game)
        steam, demo, playtest = found["Steam"], found["Demo"], found["Playtest"]
        assert (steam.features, steam.exclude) == (("steam",), ("*.psd", RUNTIME, "debug/*"))
        assert (demo.features, demo.include) == (("demo",), ("notes/*",))
        assert demo.exclude == (RUNTIME, "debug/*")
        assert playtest.features == ("godot_debug", "godot_report")
        assert (playtest.include, playtest.exclude) == ((RUNTIME, "debug/*"), ("*.psd",))

    def test_windows_line_endings_survive(self, game: Path, run_setup: Setup) -> None:
        config = game / "project.godot"
        config.write_bytes(config.read_bytes().replace(b"\n", b"\r\n"))
        assert run_setup(*ADOPT, "--apply")[0] == 0
        data = config.read_bytes()
        assert b"GodotDebug=" in data
        assert data.count(b"\n") == data.count(b"\r\n")


class TestUpgrade:
    def test_listed_version_is_upgraded(self, game: Path, assets: Path, run_setup: Setup) -> None:
        run_setup(*ADOPT, "--apply")
        newer = "extends Node\n# newer\n"
        (assets / "debug/registry.gd").write_text(newer)
        code, payload = run_setup(*ADOPT, "--apply")
        assert (code, payload["upgrade"]) == (0, ["addons/godot_debug/runtime/registry.gd"])
        assert "+# newer" in payload["diff"]
        assert (game / "addons/godot_debug/runtime/registry.gd").read_text() == newer

    def test_edited_script_is_refused(self, game: Path, run_setup: Setup) -> None:
        run_setup(*ADOPT, "--apply")
        (game / "addons/godot_debug/boot.gd").write_text("# edited\n")
        before = snapshot(game)
        code, payload = run_setup(*ADOPT, "--apply")
        assert (code, payload["reason"]) == (3, "edited_file")
        assert snapshot(game) == before

    def test_current_source_needs_no_listing(self, assets: Path, run_setup: Setup) -> None:
        (assets / "shipped.json").write_text("{}")
        assert run_setup(*ADOPT, "--apply")[0] == 0
        assert run_setup(*ADOPT, "--apply")[0] == 0


class TestRequired:
    @pytest.mark.parametrize(
        "flags",
        [
            (),
            ("--require", "tool:hud"),
            ("--require", "time.step"),
            ("--require", "hud.toggle"),
            ("--require", "report.mark"),
            ("--require", "balance.compare"),
        ],
    )
    def test_adoption_needs_a_game_action(self, run_setup: Setup, flags: tuple[str, ...]) -> None:
        code, payload = run_setup(*NAMES, *flags, "--apply")
        assert (code, payload["reason"]) == (3, "missing_game_action")

    @pytest.mark.parametrize("name", ["tool:hdu", "wave start", "", "wave..x"])
    def test_malformed_names_are_refused(self, run_setup: Setup, name: str) -> None:
        code, payload = run_setup(*ADOPT, "--require", name)
        assert (code, payload["reason"]) == (3, "bad_required")

    def test_later_runs_keep_the_list_until_it_is_replaced(
        self, game: Path, run_setup: Setup
    ) -> None:
        run_setup(*ADOPT, "--require", "tool:hud", "--apply")
        config = json.loads((game / "godotkit.json").read_text())
        config["debug"]["verify_scene"] = "res://main.tscn"
        (game / "godotkit.json").write_text(json.dumps(config))
        assert run_setup(*NAMES, "--apply")[1]["required"] == ["wave.start", "tool:hud"]
        assert run_setup(*NAMES, "--require", "seed.set", "--apply")[1]["required"] == ["seed.set"]
        section = json.loads((game / "godotkit.json").read_text())["debug"]
        assert section == {"required": ["seed.set"], "verify_scene": "res://main.tscn"}


class TestPresetRefusals:
    @pytest.mark.parametrize(
        ("flags", "reason"),
        [
            (NAMES[:4], "unclassified_preset"),
            ((*NAMES, "--public-preset", "Nope"), "unknown_preset"),
            ((*NAMES, "--public-preset", "Playtest"), "preset_named_twice"),
        ],
    )
    def test_every_preset_is_named_once(
        self, game: Path, run_setup: Setup, flags: tuple[str, ...], reason: str
    ) -> None:
        before = snapshot(game)
        code, payload = run_setup(*flags, "--require", "wave.start", "--apply")
        assert (code, payload["reason"]) == (3, reason)
        assert snapshot(game) == before

    @pytest.mark.parametrize("pattern", ["addons/*", "*.GD", "res://debug/*.gd", "*/boot.gd"])
    def test_filter_hiding_the_tools_from_a_playtest(
        self, game: Path, run_setup: Setup, pattern: str
    ) -> None:
        (game / "export_presets.cfg").write_text(preset(0, "Playtest", exclude=pattern))
        code, payload = run_setup("--playtest-preset", "Playtest", "--require", "wave.start")
        assert (code, payload["reason"]) == (3, "conflicting_filter")
        assert pattern in payload["detail"]

    def test_project_without_presets_installs(self, game: Path, run_setup: Setup) -> None:
        (game / "export_presets.cfg").unlink()
        assert run_setup("--require", "wave.start", "--apply")[0] == 0
        assert not (game / "export_presets.cfg").exists()


class TestDebugFolder:
    @pytest.mark.parametrize("name", ["debug/old.gd", "Debug/old.gd", "debug/audio/readme.txt"])
    def test_folder_of_the_game_is_refused(self, game: Path, run_setup: Setup, name: str) -> None:
        (game / name).parent.mkdir(parents=True)
        (game / name).write_text("x")
        code, payload = run_setup(*ADOPT, "--apply")
        assert (code, payload["reason"]) == (3, "debug_folder_in_use")
        assert not (game / "addons").exists()

    def test_sound_previews_are_allowed(self, game: Path, run_setup: Setup) -> None:
        write_bundle(game, "laser")
        write_bundle(game, "steps")
        assert run_setup(*ADOPT, "--apply")[0] == 0

    @pytest.mark.parametrize("damage", ["extra", "changed", "escape", "link", "schema", "json"])
    def test_damaged_sound_preview_is_refused(
        self, game: Path, run_setup: Setup, damage: str
    ) -> None:
        bundle = write_bundle(game)
        manifest = bundle / "manifest.json"
        if damage == "extra":
            (bundle / "A/tool.gd").write_text("extends Node\n")
        elif damage == "changed":
            (bundle / "A/1.audio").write_bytes(b"other")
        elif damage == "link":
            (bundle / "A/1.audio").unlink()
            (bundle / "A/1.audio").symlink_to(game / "main.gd")
        elif damage == "schema":
            manifest.write_text(manifest.read_text().replace("preview/1", "preview/2"))
        elif damage == "json":
            manifest.write_text("{")
        else:
            outside = json.loads(manifest.read_text())
            entry = outside["variants"]["A"]["files"][0]
            digest = sha((game / "main.gd").read_bytes())
            outside["variants"]["A"]["files"].append(
                {**entry, "file": "../../../main.gd", "sha256": digest}
            )
            manifest.write_text(json.dumps(outside))
        code, payload = run_setup(*ADOPT)
        assert (code, payload["reason"]) == (3, "debug_folder_in_use")

    def test_adapters_are_fine_after_adoption(self, game: Path, run_setup: Setup) -> None:
        run_setup(*ADOPT, "--apply")
        (game / "debug").mkdir()
        (game / "debug/debug_adapter.gd").write_text("extends Node\n")
        assert run_setup(*ADOPT, "--apply")[0] == 0

    @pytest.mark.parametrize("lost", ["addons", "godotkit.json"])
    def test_lost_half_of_an_adoption_is_restored(
        self, game: Path, run_setup: Setup, lost: str
    ) -> None:
        run_setup(*ADOPT, "--apply")
        installed = snapshot(game)
        (game / "debug").mkdir()
        (game / "debug/debug_adapter.gd").write_text("extends Node\n")
        if lost == "addons":
            shutil.rmtree(game / "addons")
        else:
            (game / lost).write_text('{\n  "perf": {"sizes": [1]}\n}\n')
        assert run_setup(*ADOPT, "--apply")[0] == 0
        restored = snapshot(game)
        del restored["debug/debug_adapter.gd"]
        assert restored == installed


class TestUnsafeProjects:
    @pytest.mark.parametrize("name", ["project.godot", "export_presets.cfg", "godotkit.json"])
    def test_symlinked_settings(self, game: Path, run_setup: Setup, name: str) -> None:
        target = game.parent / "elsewhere"
        (game / name).rename(target)
        (game / name).symlink_to(target)
        before = target.read_bytes()
        code, payload = run_setup(*ADOPT, "--apply")
        assert (code, payload["reason"]) == (3, "symlink")
        assert target.read_bytes() == before

    def test_symlinked_addon_folder(self, game: Path, run_setup: Setup) -> None:
        (game.parent / "outside").mkdir()
        (game / "addons").symlink_to(game.parent / "outside")
        assert run_setup(*ADOPT, "--apply")[1]["reason"] == "symlink"
        assert not list((game.parent / "outside").iterdir())

    def test_other_autoload_of_the_same_name(self, game: Path, run_setup: Setup) -> None:
        with (game / "project.godot").open("a") as stream:
            stream.write('\n[autoload]\n\nGodotDebug="*res://mine.gd"\n')
        assert run_setup(*ADOPT, "--apply")[1]["reason"] == "autoload_in_use"

    def test_malformed_kit_config(self, game: Path, run_setup: Setup) -> None:
        (game / "godotkit.json").write_text("[]")
        assert run_setup(*ADOPT, "--apply")[1]["reason"] == "bad_config"
        assert not (game / "addons").exists()

    def test_folder_that_is_no_project(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert invoke("debug-setup", tmp_path, "--require", "wave.start") == 3
        assert json.loads(capsys.readouterr().out)["reason"] == "no_project"


class TestManaged:
    @pytest.fixture
    def csproj(self, game: Path) -> Path:
        path = game / "Game.csproj"
        path.write_text(CSPROJ)
        return path

    def test_project_file_gets_one_marked_block(
        self, game: Path, csproj: Path, run_setup: Setup
    ) -> None:
        code, payload = run_setup(*ADOPT, "--apply")
        assert code == 0, payload
        assert "addons/godot_debug/runtime/DebugTools.cs" in payload["create"]
        text = csproj.read_text()
        assert text.count("godot-debug:begin") == 1
        assert ET.fromstring(text).tag == "Project"
        assert run_setup(*ADOPT, "--apply")[1]["diff"] == ""

    @pytest.mark.parametrize(
        ("text", "reason"),
        [
            (CSPROJ.replace("</Project>", ""), "bad_csproj"),
            (CSPROJ.replace("net10.0<", "net10.0<!-- godot-debug:begin --><"), "bad_csproj"),
            (
                CSPROJ.replace(
                    "  </PropertyGroup>",
                    "    <GodotDebugTools>true</GodotDebugTools>\n  </PropertyGroup>",
                ),
                "property_in_use",
            ),
        ],
    )
    def test_unusable_project_file(
        self, game: Path, csproj: Path, run_setup: Setup, text: str, reason: str
    ) -> None:
        csproj.write_text(text)
        assert run_setup(*ADOPT, "--apply")[1]["reason"] == reason
        assert not (game / "addons").exists()

    def test_assembly_name_picks_between_project_files(
        self, game: Path, csproj: Path, run_setup: Setup
    ) -> None:
        (game / "Tools.csproj").write_text(CSPROJ)
        assert run_setup(*ADOPT)[1]["reason"] == "ambiguous_csproj"
        with (game / "project.godot").open("a") as stream:
            stream.write('\n[dotnet]\n\nproject/assembly_name="Game"\n')
        assert run_setup(*ADOPT, "--apply")[0] == 0
        assert (game / "Tools.csproj").read_text() == CSPROJ
        assert "godot-debug:begin" in csproj.read_text()

    @pytest.mark.live_godot
    def test_msbuild_keeps_the_tools_only_where_asked(
        self, game: Path, csproj: Path, run_setup: Setup
    ) -> None:
        dotnet = shutil.which("dotnet")
        if dotnet is None:
            pytest.skip("no dotnet SDK")
        run_setup(*ADOPT, "--apply")
        (game / "debug").mkdir()
        (game / "debug/DebugAdapter.cs").write_text("public class DebugAdapter {}\n")
        # The SDK version does not matter here: only the evaluation of the block does.
        csproj.write_text(csproj.read_text().replace("Godot.NET.Sdk/4.8.0", "Microsoft.NET.Sdk"))
        base = {k: v for k, v in os.environ.items() if k.lower() != "godotdebugtools"}

        def tools(configuration: str, value: str | None) -> bool:
            env = base if value is None else {**base, "GodotDebugTools": value}
            done = subprocess.run(
                [
                    dotnet,
                    "msbuild",
                    str(csproj),
                    f"-p:Configuration={configuration}",
                    "-getProperty:DefineConstants",
                    "-getItem:Compile",
                ],
                capture_output=True,
                text=True,
                check=True,
                env=env,
            )
            data = json.loads(done.stdout)
            files = {Path(item["Identity"]).name for item in data["Items"]["Compile"]}
            defined = "GODOT_DEBUG_TOOLS" in data["Properties"]["DefineConstants"]
            assert defined == ("DebugTools.cs" in files) == ("DebugAdapter.cs" in files)
            return defined

        assert tools("Debug", None)
        assert not tools("ExportRelease", None)
        assert not tools("ExportDebug", None)
        assert tools("ExportRelease", "true")
