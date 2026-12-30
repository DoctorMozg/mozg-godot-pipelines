"""The scaffold should be a runnable, engine-independent core."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from godotkit.cli import main


def test_new_core_never_replaces_existing_files(tmp_path: Path) -> None:
    root = tmp_path / "My Game"
    args = ["new-core", str(root)]
    assert main(args) == 0
    battle = root / "Core/Battle.cs"
    battle.write_text("modified")
    assert main(args) == 3
    assert battle.read_text() == "modified"


@pytest.mark.live_godot
def test_scenario_and_transitive_reference_guard(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    if not shutil.which("dotnet"):
        pytest.skip("dotnet missing")
    root = tmp_path / "game"
    assert main(["new-core", str(root)]) == 0
    assert main(["test", "--project", str(root), "--full"]) == 0
    dll = root / "tests/bin/Release/net8.0/Checks.dll"
    flags = ["--adapter", str(dll), "--project", str(root)]
    assert main(["scenario", "run", "combat/boss", *flags]) == 0
    assert main(["scenario", "resume", "before-boss", "--verify", *flags]) == 0
    core = root / "Core/Core.csproj"
    args = ["arch", "--core", str(core)]
    assert main(args) == 0
    core.write_text(
        core.read_text().replace(
            "<PropertyGroup>", "<PropertyGroup><AssemblyName>GodotSharp</AssemblyName>"
        )
    )
    capsys.readouterr()
    assert main(["arch", "--core", str(root / "tests/Checks.csproj")]) == 1
    assert json.loads(capsys.readouterr().out)["references"] == ["GodotSharp.dll"]
