"""Generated guidance and the skills carry the debug tool contract."""

import json
from pathlib import Path

import pytest
from godotkit.cli import main

PLUGIN = Path(__file__).resolve().parents[1]
SKILLS = PLUGIN / "skills"


@pytest.fixture
def game(tmp_path: Path) -> Path:
    (tmp_path / ".git").mkdir()
    root = tmp_path / "Game"
    root.mkdir()
    (root / "project.godot").touch()
    return root


def patch_for(game: Path, capsys: pytest.CaptureFixture[str]) -> str:
    assert main(["guidance", "--project", str(game)]) == 0
    return str(json.loads(capsys.readouterr().out)["diff"]["AGENTS.md"])


class TestGeneratedGuidance:
    def test_names_required_tools_and_check(
        self, game: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        config = {"debug": {"required": ["wave.start", "tool:hud"]}}
        (game / "godotkit.json").write_text(json.dumps(config))
        patch = patch_for(game, capsys)
        assert "`wave.start`, `tool:hud`" in patch
        assert "godotkit debug-check --project 'Game'" in patch
        assert "res://debug/" in patch

    @pytest.mark.parametrize("config", [None, {}, {"tests": {}}])
    def test_silent_without_adoption(
        self, game: Path, capsys: pytest.CaptureFixture[str], config: dict[str, object] | None
    ) -> None:
        if config is not None:
            (game / "godotkit.json").write_text(json.dumps(config))
        assert "debug-check" not in patch_for(game, capsys)

    @pytest.mark.parametrize(
        "text",
        [
            "not json",
            '{"debug": {"required": ["hud.toggle"]}}',
            '{"debug": {"required": ["balance.compare", "time.pause"]}}',
            "[]",
            '{"debug": []}',
            '{"debug": {}}',
            '{"debug": {"required": []}}',
            '{"debug": {"required": ["tool:menu"]}}',
            '{"debug": {"required": "wave.start"}}',
            '{"debug": {"required": ["wave.start", 3]}}',
            '{"debug": {"required": ["x\\n<!-- godotkit:end -->"]}}',
        ],
    )
    def test_refuses_bad_adoption(
        self, game: Path, capsys: pytest.CaptureFixture[str], text: str
    ) -> None:
        (game / "godotkit.json").write_text(text)
        assert main(["guidance", "--project", str(game)]) == 3
        assert "godotkit.json" in json.loads(capsys.readouterr().out)["detail"]

    def test_routes_to_the_skill(self, game: Path, capsys: pytest.CaptureFixture[str]) -> None:
        assert "`godot-debug`" in patch_for(game, capsys)


class TestSkills:
    @pytest.mark.parametrize(
        ("skill", "terms"),
        [
            ("godot-init", ("godot-debug", "debug-setup")),
            ("godot-verify", ("debug-check", "--export")),
            ("godot-playtest", ("ambiguous_action", "time.step")),
            ("godot-report", ("--evidence", "propose-replay")),
        ],
    )
    def test_specialists_hand_off(self, skill: str, terms: tuple[str, ...]) -> None:
        text = (SKILLS / skill / "SKILL.md").read_text()
        assert all(term in text for term in terms)

    def test_examples_cover_both_languages(self) -> None:
        references = SKILLS / "godot-debug/references"
        gdscript = (references / "gdscript.md").read_text()
        csharp = (references / "csharp.md").read_text()
        for name in ("setup(", "scene_changed(", "teardown(", "capabilities(", "call_tool("):
            assert f"func {name}" in gdscript
        for signature in (
            "Setup(Node registry)",
            "SceneChanged(Node scene)",
            "Teardown()",
            "Capabilities()",
            "CallTool(",
        ):
            assert signature in csharp
        assert "GODOT_DEBUG_TOOLS" in csharp
