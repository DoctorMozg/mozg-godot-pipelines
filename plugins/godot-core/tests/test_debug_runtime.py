"""The runtime debug tools inside a real game: metrics, inspector, drawing, time, state, stress."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest
from godotkit.display import NoDisplay, find_display
from godotkit.gates import StrictGate
from godotkit.locate import GodotBinary
from godotkit.output import EXIT_OK
from godotkit.runner import GodotRunner
from godotkit_rig import CliRunner, ProjectFactory
from test_play import Session

TESTS = Path(__file__).parent
SOURCE = TESTS.parent / "data" / "debug"
SUMMARY = re.compile(r"^DEBUG_RUNTIME checks=(\d+) failures=(\d+)$", re.M)
HUD_COST = re.compile(r"^DEBUG_HUD_COST (.*)$", re.M)
# A game that counts its ticks and pauses itself on the fourth.
CLOCK = """extends Node

var ticks: int = 0


func _ready() -> void:
	add_to_group(&"playtest_state")


func _physics_process(_delta: float) -> void:
	ticks += 1
	if ticks == 4:
		get_tree().paused = true


func state_hash() -> String:
	return "ticks=%d" % ticks
"""
PROBES = ("metrics", "inspect", "draw", "time", "simulation")


def _project(make_project: ProjectFactory, probe: str) -> Path:
    project = make_project(f'extends "res://test_debug_runtime_{probe}.gd"\n')
    runtime = project / "addons/godot_debug/runtime"
    runtime.mkdir(parents=True)
    for script in SOURCE.glob("*.gd"):
        if script.name != "boot.gd":
            shutil.copy(script, runtime)
    for name in ("rig", probe):
        shutil.copy(TESTS / f"test_debug_runtime_{name}.gd", project)
    return project


def _run(project: Path, godot: GodotBinary, display: tuple[str, ...], timeout: int = 60) -> str:
    wrapper = display[: display.index("--display-driver")] if "--display-driver" in display else ()
    env = {**os.environ, "XDG_DATA_HOME": str(project.parent / "data")}
    if wrapper and "gl_compatibility" in display:
        # Xvfb lacks GLX swap control and DRI3. Exercise Compatibility through Mesa EGL.
        display = (*display, "--rendering-driver", "opengl3_es")
        env["LIBGL_ALWAYS_SOFTWARE"] = "1"
    done = subprocess.run(
        [*wrapper, godot.path, *display[len(wrapper) :], "--path", project, "--quit-after", "3000"],
        capture_output=True,
        text=True,
        env=env,
        timeout=timeout,
        check=False,
    )
    return done.stdout + done.stderr


def _judge(log: str) -> None:
    summary = SUMMARY.search(log)
    assert summary is not None, log
    assert int(summary[1]) > 10, log
    assert summary[2] == "0", log
    assert "ERROR:" not in log, log
    assert "WARNING:" not in log, log


@pytest.mark.live_godot
@pytest.mark.parametrize("probe", PROBES)
def test_tools_headless(probe: str, make_project: ProjectFactory, real_godot: GodotBinary) -> None:
    _judge(_run(_project(make_project, probe), real_godot, ("--headless",)))


@pytest.mark.live_godot
@pytest.mark.parametrize("renderer", ["forward_plus", "gl_compatibility"])
def test_drawing_reaches_the_screen(
    renderer: str, make_project: ProjectFactory, real_godot: GodotBinary
) -> None:
    try:
        display = find_display(os.environ)
    except NoDisplay as error:
        pytest.skip(str(error))
    args = (*display.wrapper, *display.args, "--rendering-method", renderer)
    _judge(_run(_project(make_project, "draw"), real_godot, args))


@pytest.mark.live_godot
def test_hud_cost_is_measured(
    make_project: ProjectFactory,
    real_godot: GodotBinary,
    record_property: Callable[[str, object], None],
) -> None:
    try:
        display = find_display(os.environ)
    except NoDisplay as error:
        pytest.skip(str(error))
    # All 2,700 frames took 81 seconds on Xvfb without DRI3 on 2027-01-01.
    log = _run(
        _project(make_project, "bench"), real_godot, (*display.wrapper, *display.args), timeout=180
    )
    assert "failures=0" in log, log
    found = HUD_COST.search(log)
    assert found is not None, log
    cost = json.loads(found[1])
    for mode in ("off", "sampling", "hud"):
        assert 0 < cost[mode]["median_ms"] <= cost[mode]["p95_ms"]
    record_property("hud_cost", cost)
    print(found[0])


@pytest.mark.live_godot
def test_one_step_is_one_tick_through_the_bridge_and_a_replay(
    make_project: ProjectFactory, real_godot: GodotBinary, run_cli: CliRunner
) -> None:
    project = make_project(CLOCK)
    runtime = project / "addons/godot_debug/runtime"
    runtime.mkdir(parents=True)
    shutil.copy(SOURCE / "boot.gd", runtime.parent)
    for name in ("runtime.gd", "registry.gd", "time.gd"):
        shutil.copy(SOURCE / name, runtime)
    with (project / "project.godot").open("a") as settings:
        settings.write('\n[autoload]\n\nGodotDebug="*res://addons/godot_debug/boot.gd"\n')
    session = Session(run_cli, real_godot, project)
    assert session.start()["ok"]

    def do(name: str, **args: object) -> object:
        return session.obs({"kind": "do", "name": name, "args": args}, frames=10)["hash"]

    assert session.obs(frames=10)["hash"] == "ticks=4"
    assert do("time.step") == "ticks=5"
    assert do("time.scale", scale=0.0) == "ticks=5"
    assert do("time.step") == "ticks=6"
    assert do("time.resume") == "ticks=16"
    ended = session.end()
    assert ended["ok"], ended
    args = ["replay", *session.base, "--actions", str(ended["recording"])]
    code, reply = run_cli(args, real_godot)
    assert (code, reply["reason"]) == (EXIT_OK, "ok"), reply


@pytest.mark.live_godot
def test_runtime_passes_the_strict_profile(
    make_project: ProjectFactory, real_godot: GodotBinary
) -> None:
    """A game that turns warnings into errors must still load the addon."""
    project = make_project("extends Node\n")
    for script in ("metrics", "inspector", "draw", "visuals", "time", "simulation", "adapter"):
        shutil.copy(SOURCE / f"{script}.gd", project)
    reference = TESTS.parent / "skills/godot-debug/references/gdscript.md"
    example = reference.read_text().split("```gdscript\n", 1)[1].split("```", 1)[0]
    (project / "debug_adapter.gd").write_text(example)
    outcome = StrictGate(GodotRunner(real_godot)).run(project, 60)
    assert outcome.verdict.ok, outcome.result.output
