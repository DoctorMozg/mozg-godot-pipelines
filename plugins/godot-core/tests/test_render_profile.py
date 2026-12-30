"""Pair real rendered runs only when the game proves workload and outcomes."""

import json
import os
import subprocess

import pytest
from godotkit.display import NoDisplay, find_display
from godotkit.locate import GodotBinary
from godotkit_rig import CliRunner, FakeGodotFactory, ProjectFactory

SCENE = """extends Node
@export var count: int = 1

func _ready() -> void:
    Performance.add_custom_monitor(&"game/active", func() -> int: return count)
    var seed := int(OS.get_environment("GODOTKIT_SEED"))
    Performance.add_custom_monitor(&"game/outcome", func() -> int: return count + seed)

func _exit_tree() -> void:
    Performance.remove_custom_monitor(&"game/active")
    Performance.remove_custom_monitor(&"game/outcome")
"""


@pytest.fixture
def args(make_project: ProjectFactory) -> list[str]:
    project = make_project(SCENE)
    subprocess.run(["git", "init", "-q"], cwd=project, check=True)
    config = {
        "property": "count",
        "sizes": [10],
        "budget": {"frame_ms": 50},
        "warmup": 4,
        "workload": "game/active",
    }
    (project / "godotkit.json").write_text(json.dumps({"perf": config}))
    return [
        "profile",
        "--project",
        str(project),
        "--native",
        "--size",
        "10",
        "--steps",
        "12",
        "--runs",
        "1",
        "--scenario",
        "crowd",
    ]


def test_render_profile_refuses_incomplete_scene(
    args: list[str],
    fake_godot: FakeGodotFactory,
    run_cli: CliRunner,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DISPLAY", ":9")
    raw = {
        "size_set": True,
        "frame_ms": {"p95": 4},
        "game/active": {"min": 10, "max": 10, "count": 12},
    }
    code, row = run_cli(args, fake_godot("GODOTKIT_PERF " + json.dumps(raw) + "\n"))
    assert code == 3
    assert "outcome" in str(row["detail"])


@pytest.mark.live_godot
def test_rendered_profile_matches_seed(
    args: list[str], run_cli: CliRunner, real_godot: GodotBinary
) -> None:
    try:
        find_display(os.environ)
    except NoDisplay as error:
        pytest.skip(str(error))
    code, report = run_cli(args, real_godot)
    assert code == 0, report
    rows = report["samples"]
    assert isinstance(rows, list)
    assert rows[0]["metrics"]["frame_p99_ms"] >= 0
    assert rows[0]["metrics"]["frame_missed"] >= 0
    _, other = run_cli([*args, "--seed", "2"], real_godot)
    samples = other["samples"]
    assert isinstance(samples, list)
    assert rows[0]["outcome"] != samples[0]["outcome"]
