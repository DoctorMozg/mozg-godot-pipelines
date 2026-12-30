"""Exercise the files shipped for shader authors, including the on-screen result."""

import json
import os
import shutil
from pathlib import Path

import pytest
from godotkit.display import NoDisplay, find_display
from godotkit.locate import GodotBinary
from godotkit.shaderlint import ShaderLinter
from godotkit_rig import HEALTHY_SCRIPT, CliRunner, ProjectFactory

EXAMPLES = Path(__file__).parents[1] / "data" / "shaders"


def test_example_shaders_are_lint_clean() -> None:
    files = list(EXAMPLES.glob("*.gdshader"))
    assert files
    assert ShaderLinter().lint_files(EXAMPLES, files) == []


@pytest.mark.live_godot
def test_example_pixels(
    make_project: ProjectFactory, run_cli: CliRunner, real_godot: GodotBinary
) -> None:
    try:
        find_display(os.environ)
    except NoDisplay as error:
        pytest.skip(str(error))
    project = make_project(HEALTHY_SCRIPT)
    shutil.copytree(EXAMPLES, project / "shaders")
    entry = {"script": "res://shaders/effects_test.gd", "native": True}
    (project / "godotkit.json").write_text(json.dumps({"tests": {"entries": [entry]}}))
    for command in (["check"], ["test", "--native", "--require-run"]):
        code, report = run_cli([*command, "--project", str(project)], real_godot)
        assert code == 0, json.dumps(report, indent=2)
        assert report["ok"] is True
