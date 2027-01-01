"""godotkit debug-check: adoption rules, the live probe, the gate step and real exports."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from debug_setup_rig import (
    ADAPTER,
    CSPROJ,
    MANAGED_ADAPTER,
    MANAGED_MAIN,
    SHIPPED_ADAPTER,
    SOLUTION,
    invoke,
    preset,
    write_assets,
    write_bundle,
)
from godotkit import debug_config
from godotkit.gaterun import Gate, GateRequest
from godotkit.locate import GodotBinary, GodotLocator
from godotkit.runner import GodotRunner
from godotkit_rig import GIT_ENV, HEALTHY_SCRIPT, FakeGodotFactory, ProjectFactory

NAMES = ("--public-preset", "Steam", "--public-preset", "Demo", "--playtest-preset", "Playtest")
# Any: the JSON line a command prints, read field by field.
Check = Callable[..., tuple[int, dict[str, Any]]]
ALL_FOUND = {"available": True, "missing": "", "error": ""}


@pytest.fixture
def plain(make_project: ProjectFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A game that never adopted the addon, with two public presets and a playtest one."""
    monkeypatch.setattr(debug_config, "DATA", write_assets(tmp_path / "data"))
    project = make_project(HEALTHY_SCRIPT)
    (project / "export_presets.cfg").write_text(
        "\n".join(preset(i, name) for i, name in enumerate(("Steam", "Demo", "Playtest")))
    )
    return project


@pytest.fixture
def game(plain: Path, capsys: pytest.CaptureFixture[str]) -> Path:
    """The same game after debug-setup, with its adapter and a sound preview."""
    write_bundle(plain)
    assert invoke("debug-setup", plain, *NAMES, "--require", "wave.start", "--apply") == 0
    (plain / "debug/debug_adapter.gd").write_text(ADAPTER)
    capsys.readouterr()
    return plain


@pytest.fixture
def run_check(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> Check:
    def run(project: Path, binary: GodotBinary, *flags: str) -> tuple[int, dict[str, Any]]:
        monkeypatch.setenv("GODOT_BIN", str(binary.path))
        code = invoke("debug-check", project, *flags)
        payload: dict[str, Any] = json.loads(capsys.readouterr().out)
        return code, payload

    return run


def require(project: Path, required: object) -> None:
    (project / "godotkit.json").write_text(json.dumps({"debug": {"required": required}}))


def report(**tools: dict[str, object]) -> str:
    named = {name.replace("__", ":").replace("_", "."): value for name, value in tools.items()}
    payload = {"scene": "res://main.tscn", "registry": True, "tools": named}
    return "GODOTKIT_DEBUG " + json.dumps(payload) + "\n"


FOUND = report(wave_start=ALL_FOUND, tool__menu=ALL_FOUND, tool__console=ALL_FOUND)


class TestAdoption:
    def test_game_without_the_addon_is_not_applicable(
        self, plain: Path, run_check: Check, fake_godot: FakeGodotFactory
    ) -> None:
        code, payload = run_check(plain, fake_godot(exit_code=1))
        assert (code, payload["ok"], payload["status"]) == (0, True, "not_applicable")

    @pytest.mark.parametrize(
        ("required", "reason"),
        [
            ([], "missing_game_action"),
            (["tool:menu"], "missing_game_action"),
            ("wave.start", "bad_required"),
        ],
    )
    def test_required_list_must_name_a_game_action(
        self,
        game: Path,
        run_check: Check,
        fake_godot: FakeGodotFactory,
        required: object,
        reason: str,
    ) -> None:
        require(game, required)
        code, payload = run_check(game, fake_godot(FOUND))
        assert (code, payload["reason"]) == (1, reason)

    def test_addon_without_its_section(
        self, game: Path, run_check: Check, fake_godot: FakeGodotFactory
    ) -> None:
        (game / "godotkit.json").write_text("{}")
        assert run_check(game, fake_godot(FOUND))[1]["reason"] == "missing_section"

    def test_section_without_the_addon(
        self, game: Path, run_check: Check, fake_godot: FakeGodotFactory
    ) -> None:
        shutil.rmtree(game / "addons")
        assert run_check(game, fake_godot(FOUND))[1]["reason"] == "addon_missing"

    def test_autoload_removed(
        self, game: Path, run_check: Check, fake_godot: FakeGodotFactory
    ) -> None:
        config = game / "project.godot"
        config.write_text(config.read_text().replace("GodotDebug=", "Other="))
        assert run_check(game, fake_godot(FOUND))[1]["reason"] == "autoload_missing"

    def test_missing_verify_scene(
        self, game: Path, run_check: Check, fake_godot: FakeGodotFactory
    ) -> None:
        section = {"required": ["wave.start"], "verify_scene": "res://gone.tscn"}
        (game / "godotkit.json").write_text(json.dumps({"debug": section}))
        assert run_check(game, fake_godot(FOUND))[1]["reason"] == "bad_verify_scene"


class TestPresets:
    def test_public_preset_added_after_setup(
        self, game: Path, run_check: Check, fake_godot: FakeGodotFactory
    ) -> None:
        with (game / "export_presets.cfg").open("a") as stream:
            stream.write("\n" + preset(3, "Itch"))
        code, payload = run_check(game, fake_godot(FOUND))
        assert (code, payload["reason"]) == (1, "public_preset")
        assert "Itch" in payload["findings"][0]["detail"]

    @pytest.mark.parametrize(
        ("settings", "installed"),
        [
            ({"features": "godot_debug"}, False),
            (
                {"features": "godot_debug", "include": "addons/godot_debug/runtime/*,debug/*"},
                True,
            ),
            (
                {
                    "features": "godot_debug",
                    "include": "addons/godot_debug/runtime/*,debug/*",
                    "exclude": "*.gd",
                },
                False,
            ),
        ],
        ids=["no-inclusions", "no-report-feature", "hidden"],
    )
    def test_incomplete_playtest_preset(
        self,
        game: Path,
        run_check: Check,
        fake_godot: FakeGodotFactory,
        settings: dict[str, str],
        installed: bool,
    ) -> None:
        if installed:
            (game / "addons/godot_report").mkdir()
            (game / "addons/godot_report/report.gd").write_text("extends Node\n")
        (game / "export_presets.cfg").write_text(preset(0, "Playtest", **settings))
        assert run_check(game, fake_godot(FOUND))[1]["reason"] == "playtest_preset"


class TestStaticReferences:
    @pytest.mark.parametrize(
        ("name", "text"),
        [
            ("ui/hud.gd", 'extends Node\nconst R = preload("res://debug/tool.gd")\n'),
            ("ui/hud.gd", 'extends Node\nconst R = preload("../debug/tool.gd")\n'),
            ("ui/hud.gd", 'extends "res://addons/godot_debug/runtime/registry.gd"\n'),
            (
                "ui/hud.tscn",
                '[gd_scene format=3]\n[ext_resource type="Script" path="res://debug/a.gd" id="1"]',
            ),
            ("ui/hud.tscn", '[gd_scene format=3]\n[ext_resource uid="uid://dbg" id="1"]'),
            ("ui/Hud.cs", "class Hud { int One() => DebugTools.One(); }\n"),
            ("ui/Hud.cs", "#if GODOT_DEBUG_TOOLS\n#else\nclass H { DebugTools t; }\n#endif\n"),
        ],
    )
    def test_shipped_file_naming_the_tools_fails(
        self, game: Path, run_check: Check, fake_godot: FakeGodotFactory, name: str, text: str
    ) -> None:
        (game / "debug/debug_adapter.gd.uid").write_text("uid://dbg\n")
        (game / "ui").mkdir()
        (game / name).write_text(text)
        code, payload = run_check(game, fake_godot(FOUND))
        assert (code, payload["reason"]) == (1, "static_reference")
        assert name in payload["findings"][0]["detail"]

    def test_guarded_and_unshipped_files_pass(
        self, game: Path, run_check: Check, fake_godot: FakeGodotFactory
    ) -> None:
        (game / "tests").mkdir()
        (game / "tests/tool_test.gd").write_text('const R = preload("res://debug/tool.gd")\n')
        presets = game / "export_presets.cfg"
        presets.write_text(presets.read_text().replace('debug/*"\n\n', 'debug/*,tests/*"\n\n'))
        (game / "Hud.cs").write_text(
            "// DebugTools\n#if GODOT_DEBUG_TOOLS\nclass H { DebugTools t; }\n#endif\n"
        )
        (game / "hud.gd").write_text('extends Node\n# see preload("res://debug/tool.gd")\n')
        code, payload = run_check(game, fake_godot(FOUND))
        assert code == 0, payload


class TestLiveReport:
    def test_menu_and_console_are_asked_for_too(
        self, game: Path, run_check: Check, fake_godot: FakeGodotFactory
    ) -> None:
        code, payload = run_check(game, fake_godot(FOUND))
        assert (code, payload["status"]) == (0, "pass"), payload
        assert sorted(payload["tools"]) == ["tool:console", "tool:menu", "wave.start"]
        assert not (game / "override.cfg").exists()

    @pytest.mark.parametrize(
        ("output", "reason"),
        [
            ("", "no_debug_report"),
            ('GODOTKIT_DEBUG {"scene": "", "registry": false, "tools": {}}\n', "no_registry"),
            (report(wave_start=ALL_FOUND, tool__menu=ALL_FOUND), "required_missing"),
            (
                FOUND + "SCRIPT ERROR: Invalid call.\n",
                "script_error",
            ),
            (
                report(
                    wave_start={"available": True, "missing": "", "error": "boom"},
                    tool__menu=ALL_FOUND,
                    tool__console=ALL_FOUND,
                ),
                "action_failed",
            ),
        ],
    )
    def test_incomplete_report_fails(
        self, game: Path, run_check: Check, fake_godot: FakeGodotFactory, output: str, reason: str
    ) -> None:
        code, payload = run_check(game, fake_godot(output))
        assert (code, payload["reason"]) == (1, reason)

    def test_missing_adapter_is_named(
        self, game: Path, run_check: Check, fake_godot: FakeGodotFactory
    ) -> None:
        absent = {"available": False, "missing": "balance.list", "error": ""}
        require(game, ["wave.start", "tool:balance"])
        output = report(
            wave_start=ALL_FOUND,
            tool__menu=ALL_FOUND,
            tool__console=ALL_FOUND,
            tool__balance=absent,
        )
        payload = run_check(game, fake_godot(output))[1]
        assert payload["reason"] == "required_missing"
        assert payload["missing"] == {"tool:balance": "balance.list"}


class TestGateStep:
    @pytest.fixture(autouse=True)
    def repository(self, plain: Path) -> None:
        subprocess.run(["git", "init", "-q", str(plain)], check=True, env=GIT_ENV)

    def test_step_follows_adoption(self, plain: Path, fake_godot: FakeGodotFactory) -> None:
        gate = Gate(GodotRunner(fake_godot()), GateRequest(plain))
        steps = {step.name: step for step in gate.run().steps}
        assert steps["debug"].status == "not_applicable"

    def test_removed_tool_fails_the_gate(self, game: Path, fake_godot: FakeGodotFactory) -> None:
        gone = {"available": False, "missing": "wave.start", "error": ""}
        godot = fake_godot(report(wave_start=gone, tool__menu=ALL_FOUND, tool__console=ALL_FOUND))
        gate = Gate(GodotRunner(godot), GateRequest(game))
        steps = {step.name: step for step in gate.run().steps}
        assert (steps["debug"].status, steps["debug"].reason) == ("fail", "required_missing")


@pytest.mark.live_godot
class TestLiveGodot:
    def test_required_actions_are_checked_without_side_effects(
        self, game: Path, run_check: Check, real_godot: GodotBinary
    ) -> None:
        log = game.parent / "godot.log"
        require(game, ["wave.start", "wave.info", "enemy.info"])
        code, payload = run_check(game, real_godot, "--log", str(log))
        assert code == 0, payload
        assert [line for line in log.read_text().splitlines() if "CALLED" in line] == [
            "CALLED wave.info"
        ]
        require(game, ["wave.start", "wave.stop", "tool:audio"])
        code, payload = run_check(game, real_godot)
        assert (code, payload["reason"]) == (1, "required_missing")
        assert payload["missing"] == {"wave.stop": "wave.stop", "tool:audio": "audio"}

    @pytest.mark.parametrize("name", ["Steam", "Demo", "Playtest"])
    def test_every_preset_exports_as_classified(
        self, game: Path, run_check: Check, real_godot: GodotBinary, name: str
    ) -> None:
        code, payload = run_check(game, real_godot, "--export", name)
        assert code == 0, payload
        export = payload["export"]
        if name == "Playtest":
            assert export["kind"] == "playtest"
            assert "debug/audio/laser/A/1.audio" in export["tools"]
            assert "addons/godot_debug/runtime/registry.gdc" in export["tools"]
        else:
            assert export["kind"] == "public"
            assert {Path(path).name for path in export["tools"]} <= {
                "boot.gdc",
                "boot.gd.remap",
                "boot.gd.uid",
            }

    def test_unknown_and_foreign_presets_are_refused(
        self, game: Path, run_check: Check, real_godot: GodotBinary
    ) -> None:
        code, payload = run_check(game, real_godot, "--export", "Nope")
        assert (code, payload["reason"]) == (3, "unknown_preset")
        presets = game / "export_presets.cfg"
        presets.write_text(presets.read_text().replace('"Linux"', '"Windows Desktop"', 1))
        code, payload = run_check(game, real_godot, "--export", "Steam")
        assert (code, payload["reason"]) == (3, "unsupported_platform")


@pytest.mark.live_godot
@pytest.mark.parametrize("name", ["Steam", "Playtest"])
def test_shipped_addon_passes_its_own_check(
    plain: Path,
    run_check: Check,
    real_godot: GodotBinary,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    name: str,
) -> None:
    monkeypatch.setattr(debug_config, "DATA", Path(__file__).parents[1] / "data")
    built_in = ("hud", "spikes", "inspector", "draw", "rendering", "time", "audio")
    wanted = ["wave.start", "wave.info", *(f"tool:{tool}" for tool in built_in)]
    flags = [part for item in wanted for part in ("--require", item)]
    assert invoke("debug-setup", plain, *NAMES, *flags, "--apply") == 0
    (plain / "debug").mkdir()
    (plain / "debug/debug_adapter.gd").write_text(SHIPPED_ADAPTER)
    capsys.readouterr()
    code, payload = run_check(plain, real_godot, "--export", name)
    assert code == 0, payload


# A public export right after a playtest one must not reuse its assembly.
@pytest.mark.live_godot
@pytest.mark.parametrize("presets", [("Playtest", "Steam"), ("Demo",)], ids=["reused", "fresh"])
def test_managed_exports_keep_types_out_of_public_builds(
    game: Path,
    run_check: Check,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    presets: tuple[str, ...],
) -> None:
    tools = Path.home() / "Tools"
    godot = Path(os.environ.get("GODOT_MONO_BIN", tools / "godot-4.8"))
    if not godot.is_file():
        pytest.skip(f"no Godot mono binary at {godot}; set GODOT_MONO_BIN")
    if (tools / "dotnet-10").is_dir():
        monkeypatch.setenv("DOTNET_ROOT", str(tools / "dotnet-10"))
        monkeypatch.setenv("PATH", f"{tools / 'dotnet-10'}{os.pathsep}{os.environ['PATH']}")
    if shutil.which("dotnet") is None:
        pytest.skip("no dotnet SDK")
    binary = GodotLocator({"GODOT_BIN": str(godot)}).locate()
    (game / "Game.csproj").write_text(CSPROJ)
    (game / "Game.sln").write_text(SOLUTION)
    with (game / "project.godot").open("a") as stream:
        stream.write('\n[dotnet]\n\nproject/assembly_name="Game"\n')
    (game / "Main.cs").write_text(MANAGED_MAIN)
    scene = game / "main.tscn"
    scene.write_text(scene.read_text().replace("main.gd", "Main.cs"))
    assert invoke("debug-setup", game, *NAMES, "--apply") == 0
    (game / "debug/DebugAdapter.cs").write_text(MANAGED_ADAPTER)
    capsys.readouterr()
    # A shell that leaves the property set must not reach the public build.
    monkeypatch.setenv("GODOTDEBUGTOOLS", "true")
    for name in presets:
        names = ["DebugAdapter", "DebugTools", "res://debug/"] if name == "Playtest" else []
        code, payload = run_check(game, binary, "--export", name)
        assert code == 0, payload
        assert payload["export"]["assembly"] == names
