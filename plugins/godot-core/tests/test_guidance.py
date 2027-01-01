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


@pytest.mark.parametrize(
    ("agents", "claude"),
    [
        ("", ""),
        ("local", ""),
        ("", "claude"),
        ("same", "same"),
        ("a", "b"),
        ("custom", "@./AGENTS.md"),
        ("", "@AGENTS.md"),
    ],
)
def test_refresh(game: Path, capsys: pytest.CaptureFixture[str], agents: str, claude: str) -> None:
    root = game.parent
    for name, value in (("AGENTS.md", agents), ("CLAUDE.md", claude)):
        if value:
            (root / name).write_bytes((value + "\r\n").encode())
    args = ["guidance", "--project", str(game)]
    if agents and "@" not in claude:
        assert main(args) == 3
        capsys.readouterr()
        args.append("--separate")
    assert main(args) == 0
    token = json.loads(capsys.readouterr().out)["approval"]
    (game / "thing.gd").touch()
    assert main([*args, "--apply", token]) == 3
    capsys.readouterr()
    for name in ["thing.gd", "Rules.csproj"]:
        if name.endswith("csproj"):
            (game / name).write_text("<Project/>")
        assert main(args) == 0
        plan = json.loads(capsys.readouterr().out)
        assert plan["diff"]
        assert main([*args, "--apply", plan["approval"]]) == 0
        capsys.readouterr()
        assert main(args) == 0
        assert json.loads(capsys.readouterr().out)["diff"] == {}
    for name, value in (("AGENTS.md", agents), ("CLAUDE.md", claude)):
        data = (root / name).read_bytes()
        if value:
            assert data.startswith((value + "\r\n").encode())
        assert data.count(b"godotkit:begin") + data.count(b"AGENTS.md") == 1
    doc = root / "AGENTS.md"
    doc.write_bytes(doc.read_bytes().replace(b"ammo", b"cartridges"))
    assert main(args) == 3


@pytest.mark.parametrize("issue", ["cycle", "link", "override", "broken", "duplicate"])
def test_conflicts(game: Path, issue: str) -> None:
    doc = game.parent / "AGENTS.md"
    if issue == "cycle":
        doc.write_text("@CLAUDE.md")
    elif issue == "link":
        doc.symlink_to(game / "project.godot")
    elif issue == "override":
        (game / "AGENTS.override.md").touch()
    elif issue == "broken":
        doc.write_text("<!-- godotkit:end -->")
    else:
        (game.parent / "CLAUDE.md").write_text("@AGENTS.md\n@./AGENTS.md")
    assert main(["guidance", "--project", str(game), "--separate"]) == 3


def test_interrupted_publish(
    game: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    doc = game.parent / "AGENTS.md"
    doc.write_text("keep me")
    args = ["guidance", "--project", str(game), "--separate"]
    assert main(args) == 0
    token = json.loads(capsys.readouterr().out)["approval"]
    replace = Path.replace

    def fail_second(self: Path, target: Path) -> Path:
        if target.name == "CLAUDE.md":
            raise OSError("full")
        return replace(self, target)

    monkeypatch.setattr(Path, "replace", fail_second)
    assert main([*args, "--apply", token]) == 3
    assert doc.read_text() == "keep me"
    assert not (game.parent / "CLAUDE.md").exists()


def test_editor_settings_do_not_prove_tests(game: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (game / "godotkit.json").write_text("{}")
    args = ["guidance", "--project", str(game)]
    assert main(args) == 0
    result = json.loads(capsys.readouterr().out)
    assert "no confirmed test runner" in result["diff"]["AGENTS.md"]
    (game / "tests").mkdir()
    (game / "tests" / "checks.gd").write_text("extends SceneTree\n")
    assert main(args) == 0
    patch = json.loads(capsys.readouterr().out)["diff"]["AGENTS.md"]
    assert "godotkit test --project 'Game'" in patch
    assert "no confirmed test runner" not in patch


def test_preview_scopes_host_imports(game: Path, capsys: pytest.CaptureFixture[str]) -> None:
    args = ["guidance", "--project", str(game)]
    assert main(args) == 0
    result = json.loads(capsys.readouterr().out)
    assert "--separate" in result["scope"]
    assert main([*args, "--apply", result["approval"]]) == 0
    (game.parent / "CLAUDE.md").unlink()
    agents = game.parent / "AGENTS.md"
    agents.write_text(agents.read_text() + "private host rule\n")
    assert main(args) == 3


def test_routes_do_not_mix_tuning_with_analysis(
    game: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["guidance", "--project", str(game)]) == 0
    changes = json.loads(capsys.readouterr().out)["diff"]["AGENTS.md"]
    for pair in (("gd-balance", "gd-systems"), ("godot-optimize", "godot-render-optimize")):
        assert all(name in changes for name in pair)
