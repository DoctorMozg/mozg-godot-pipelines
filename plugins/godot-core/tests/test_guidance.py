"""The project survey needs no editor, imports, or test execution."""

import json
from pathlib import Path

import pytest
from godotkit.cli import main


@pytest.fixture
def game(tmp_path: Path) -> Path:
    (tmp_path / ".git").mkdir()
    root = tmp_path / "Game"
    root.mkdir()
    (root / "project.godot").touch()
    return root


@pytest.mark.parametrize(("managed", "script"), [(True, False), (True, True), (False, True)])
def test_preview(
    game: Path, capsys: pytest.CaptureFixture[str], managed: bool, script: bool
) -> None:
    if managed:
        (game.parent / "Rules.csproj").write_text("<Project/>")
        (game / "weapons.json").touch()
        (game.parent / "Tests.csproj").write_text(
            "<Project><IsTestProject>true</IsTestProject></Project>"
        )
    if script:
        (game / "player.gd").touch()
        (game / "bow.tres").touch()
    before = set(game.parent.rglob("*"))
    assert main(["guidance", "--project", str(game)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert set(game.parent.rglob("*")) == before
    assert result["root"] == str(game.parent)
    patch = result["diff"]["AGENTS.md"]
    assert ("C#" in patch) == managed
    assert ("GDScript" in patch) == script
    assert ("typed Resource" in patch) == script
    assert ("JSON" in patch) == managed
    assert ("Tests.csproj" in patch) == managed
    assert ("test runner" in patch) != managed
    assert "+@AGENTS.md" in result["diff"]["CLAUDE.md"]


def test_ambiguous_roots(game: Path) -> None:
    (game.parent / "project.godot").touch()
    assert main(["guidance", "--project", str(game)]) == 3
