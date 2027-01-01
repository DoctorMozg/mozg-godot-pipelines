"""Commands an eval answer shows are parsed by the real kits and never executed."""

from __future__ import annotations

from pathlib import Path

import pytest
from eval_commands import command_errors

ROOT = Path(__file__).resolve().parents[1]
SETUP = 'godotkit debug-setup --project . --public-preset "Linux" --playtest-preset "Playtest"'
GAME = f"{SETUP} --require wave.start"
PREVIEW = "audiokit preview door_open --versions A B --project ."


def fenced(command: str) -> str:
    return f"Preview it first:\n\n```bash\n{command}\n```\n"


@pytest.mark.parametrize(
    ("answer", "required"),
    [
        pytest.param(fenced(GAME), "debug-setup", id="fenced"),
        pytest.param(
            fenced(GAME) + "After approval repeat with `godotkit debug-setup --apply`.",
            "debug-setup",
            id="apply-reference",
        ),
        pytest.param(
            "For `audiokit preview door_open` use this:\n" + fenced(PREVIEW),
            "preview",
            id="cue-reference",
        ),
        pytest.param(
            fenced(GAME.replace(" --", " \\\n  --") + " --require tool:hud"),
            "debug-setup",
            id="multiline",
        ),
        pytest.param(f"Run `{GAME}` and read the edits.", "debug-setup", id="inline"),
        pytest.param(f"Export both with `{PREVIEW}`.", "preview", id="preview"),
        pytest.param("Measure it with the profiler.", None, id="nothing-required"),
    ],
)
def test_valid_commands_pass(answer: str, required: str | None) -> None:
    assert command_errors(answer, required) == []


@pytest.mark.parametrize(
    ("answer", "required"),
    [
        pytest.param(fenced(f"{SETUP} --require tool:hud"), "debug-setup", id="tool-only-hud"),
        pytest.param(f"Run `{SETUP} --require tool:hud`.", "debug-setup", id="inline-tool-only"),
        pytest.param(fenced(f"{GAME}\n{SETUP} --require tool:hud"), "debug-setup", id="second-bad"),
        pytest.param(fenced(GAME.replace('"Linux"', '"Linux')), "debug-setup", id="open-quote"),
        pytest.param(fenced(f"{GAME} --hud"), "debug-setup", id="unknown-option"),
        pytest.param(fenced(GAME.replace("--project . ", "")), "debug-setup", id="no-project"),
        pytest.param(fenced(f"{PREVIEW} --hud"), "preview", id="preview-option"),
        pytest.param(fenced(PREVIEW.replace("A B", "A A")), "preview", id="same-version"),
        pytest.param(fenced(GAME.replace("Playtest", "Linux")), "debug-setup", id="two-roles"),
        pytest.param(fenced("godotkit debug-check --bad"), None, id="broken-export-check"),
        pytest.param(fenced("godotkit debug-setup --help"), "debug-setup", id="help-only"),
        pytest.param("Use `debug-setup` for that.", "debug-setup", id="name-only"),
        pytest.param(fenced(GAME), "preview", id="other-command"),
        pytest.param("`godotkit debug-setup --apply`", "debug-setup", id="just-apply"),
        pytest.param("`audiokit preview door_open`", "preview", id="just-cue"),
        pytest.param(
            fenced(GAME + "\ngodotkit debug-setup --apply"), "debug-setup", id="bad-apply"
        ),
        pytest.param(fenced(PREVIEW) + "`audiokit preview --bad`", "preview", id="bad-flag"),
        pytest.param(fenced(f"{GAME} --hud"), None, id="bad-though-optional"),
    ],
)
def test_bad_or_missing_commands_are_reported(answer: str, required: str | None) -> None:
    assert command_errors(answer, required)


def test_hud_refusal_explains_the_missing_action() -> None:
    errors = command_errors(fenced(f"{SETUP} --require tool:hud"), "debug-setup")
    assert "missing_game_action" in " ".join(errors)


def test_apply_is_checked_but_not_executed(tmp_path: Path) -> None:
    files = {
        "project.godot": 'config_version=5\n\n[application]\n\nconfig/name="Game"\n',
        "export_presets.cfg": "".join(
            f'[preset.{i}]\n\nname="{name}"\nplatform="Linux"\ncustom_features=""\n'
            f'export_filter="all_resources"\ninclude_filter=""\nexclude_filter=""\n\n'
            f"[preset.{i}.options]\n\n"
            for i, name in enumerate(("Linux", "Playtest"))
        ),
    }
    for name, text in files.items():
        (tmp_path / name).write_text(text)
    command = GAME.replace("--project .", f"--project '{tmp_path}'") + " --apply"
    assert command_errors(fenced(command), "debug-setup") == []
    assert {path.name: path.read_text() for path in tmp_path.iterdir()} == files


@pytest.mark.parametrize("required", ["debug-setup", "preview"])
def test_commands_the_skill_teaches_pass(required: str) -> None:
    skill = (ROOT / "plugins/godot-core/skills/godot-debug/SKILL.md").read_text()
    how_to = skill.split("### Answer a how-to first", 1)[1].split("\n## ", 1)[0]
    assert command_errors(how_to, required) == []
