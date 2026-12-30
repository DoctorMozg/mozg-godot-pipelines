"""Reviewed .NET profiles for core tests, sibling harnesses and managed scenes."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from godotkit.profiles import discover, load_groups


def _file(root: Path, path: str, text: str = "") -> Path:
    file = root / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text)
    return file


def test_linked_and_referenced_sources_and_ignored_artifacts(tmp_path: Path) -> None:
    _file(tmp_path, "obj/broken.csproj", "<")
    _file(tmp_path, ".mz/task/Tests/Game.Tests.csproj", "<")
    _file(
        tmp_path,
        "Core/Core.csproj",
        '<Project><EmbeddedResource Include="../data/a.json"/></Project>',
    )
    _file(
        tmp_path,
        "Tests/Game.Tests.csproj",
        """<Project>
        <IsTestProject>true</IsTestProject>
        <Compile Include="../View/A.cs;..\\View\\B.cs" />
        <ProjectReference Include="../Core/Core.csproj" />
    </Project>""",
    )
    _file(tmp_path, "godotkit.dev.json", json.dumps(discover(tmp_path)))
    groups = load_groups(tmp_path)
    assert list(groups) == ["Game.Tests"]
    test = groups["Game.Tests"]
    assert (test.kind, test.target) == ("sdk", tmp_path / "Tests/Game.Tests.csproj")
    assert set(test.paths) == {"Core/**", "Tests/**", "View/A.cs", "View/B.cs", "data/a.json"}


def test_sibling_console_requires_explicit_evidence(tmp_path: Path) -> None:
    _file(
        tmp_path,
        "tests/Checks.csproj",
        """<Project>
        <OutputType>Exe</OutputType><Compile Include="../game/Simulation/*.cs" />
    </Project>""",
    )
    profile = json.loads(json.dumps(discover(tmp_path)))
    settings = _file(tmp_path, "godotkit.dev.json", json.dumps(profile))
    with pytest.raises(ValueError, match="check"):
        load_groups(tmp_path)
    profile["groups"]["Checks"].update(check="^ok ", summary="^all passed$", filter="--suite=one")
    settings.write_text(json.dumps(profile))
    group = load_groups(tmp_path)["Checks"]
    assert group.filter == "--suite=one"
    assert "game/Simulation/*.cs" in group.paths


def test_only_test_scenes_with_reviewed_markers(tmp_path: Path) -> None:
    _file(tmp_path, "game/project.godot")
    _file(tmp_path, "game/Game.csproj", '<Project Sdk="Godot.NET.Sdk/4.7.2"/>')
    _file(tmp_path, "game/Scenes/ArtTest.tscn")
    _file(tmp_path, "game/tests/CombatTest.tscn", 'path="res://tests/CombatTest.cs"')
    _file(tmp_path, "game/tests/CombatTest.cs", 'GD.Print("Combat checks passed");')
    profile = _file(tmp_path, "godotkit.dev.json", json.dumps(discover(tmp_path)))
    groups = load_groups(tmp_path)
    assert list(groups) == ["CombatTest"]
    assert groups["CombatTest"].scene == "res://tests/CombatTest.tscn"
    assert groups["CombatTest"].summary == "^Combat checks passed$"
    _file(tmp_path, "game/tests/ExitTest.tscn")
    profile.write_text(json.dumps(discover(tmp_path)))
    with pytest.raises(ValueError, match="summary"):
        load_groups(tmp_path)


def test_indirect_input_defaults_to_all(tmp_path: Path) -> None:
    _file(
        tmp_path,
        "Tests/Checks.csproj",
        """<Project>
        <PackageReference Include="Microsoft.NET.Test.Sdk" />
        <Import Project="$(Root)/Build.targets" />
    </Project>""",
    )
    _file(tmp_path, "godotkit.dev.json", json.dumps(discover(tmp_path)))
    assert "**" in load_groups(tmp_path)["Checks"].paths


@pytest.mark.parametrize(
    "bad",
    [
        {"target": "../Checks.csproj"},
        {"paths": ["../external"]},
        {"paths": []},
        {"filtre": "x"},
        {"filter": " "},
        {"native": True},
        {"kind": "unknown"},
        {"kind": "console", "summary": "done", "check": ".*"},
        {"kind": "scene", "summary": "ok", "scene": "res://../scene.tscn"},
    ],
)
def test_invalid_profile_is_refused(tmp_path: Path, bad: dict[str, object]) -> None:
    _file(tmp_path, "Checks.csproj")
    group = {"kind": "sdk", "target": "Checks.csproj", "paths": ["**"], **bad}
    _file(tmp_path, "godotkit.dev.json", json.dumps({"groups": {"checks": group}}))
    with pytest.raises(ValueError, match="group 'checks'"):
        load_groups(tmp_path)


def test_discovery_never_overwrites_a_reviewed_map(tmp_path: Path) -> None:
    from godotkit.cli import main

    _file(tmp_path, "Tests.csproj", "<Project><IsTestProject>true</IsTestProject></Project>")
    args = ["discover", "--project", str(tmp_path), "--write"]
    assert main(args) == 0
    assert list(load_groups(tmp_path)) == ["Tests"]
    assert main(args) == 3


def test_duplicate_names_and_symlinks_outside_root(tmp_path: Path) -> None:
    root = tmp_path / "game"
    config = _file(root, "godotkit.dev.json", '{"groups": {"a": {}, "a": {}}}')
    with pytest.raises(ValueError, match="duplicate"):
        load_groups(root)

    (root / "Game.csproj").symlink_to(_file(tmp_path, "external.csproj"))
    group = {"kind": "sdk", "target": "Game.csproj", "paths": ["**"]}
    config.write_text(json.dumps({"groups": {"a": group}}))
    with pytest.raises(ValueError, match="inside"):
        load_groups(root)
