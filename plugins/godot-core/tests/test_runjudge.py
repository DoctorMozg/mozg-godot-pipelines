"""`godotkit playtest judge`: an ended session becomes a run record and findings that merge."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from godotkit.locate import GodotBinary
from godotkit.output import EXIT_FAILED, EXIT_REFUSED
from godotkit.playsession import SessionConfig, SessionFiles
from godotkit.runjudge import read_usage
from godotkit_rig import UI_SCRIPT, CliRunner, ProjectFactory
from test_play import Session

TOKENS = ["--tokens-in", "900", "--tokens-out", "100"]


def _scenario(folder: Path, query: str, cap: int) -> Path:
    """Success never comes; the invariant breaks once `query` passes `cap`."""
    path = folder / "scenario.json"
    raw = {
        "schema": "playtest-scenario/1",
        "id": "hold-walk",
        "goal": "walk without breaking the cap",
        "mode": "llm_stepped",
        "persona": "novice",
        "seeds": [0],
        "success": [{"query": query, "op": ">=", "value": 100000}],
        "invariants": [{"id": "cap", "query": query, "op": "<=", "value": cap}],
        "budget": {
            "max_steps": 50,
            "max_tokens": 50000,
            "max_wall_seconds": 600,
            "max_frames": 100000,
        },
    }
    path.write_text(json.dumps(raw))
    return path


def _played(session: Session, frames: int) -> str:
    session.start()
    session.obs({"kind": "action", "name": "walk", "hold_frames": frames}, frames=frames)
    session.end()
    return session.id


def _judge(
    run_cli: CliRunner, godot: GodotBinary, base: list[str], session: str, *extra: str
) -> tuple[int, dict[str, object]]:
    return run_cli(["playtest", "judge", *base, "--session", session, *extra], godot)


def _findings(reply: dict[str, object]) -> list[dict[str, object]]:
    found = reply["findings"]
    assert isinstance(found, list), reply
    return found


@pytest.fixture
def project(make_project: ProjectFactory) -> Path:
    return make_project(UI_SCRIPT)


class TestJudge:
    def test_a_broken_invariant_is_a_bug_and_a_second_run_merges_into_it(
        self, bridged_godot: GodotBinary, project: Path, run_cli: CliRunner, tmp_path: Path
    ) -> None:
        scenario = ["--scenario", str(_scenario(tmp_path, "Main.frame", 3)), *TOKENS]
        base = ["--project", str(project)]
        first = _played(Session(run_cli, bridged_godot, project), 5)
        code, reply = _judge(run_cli, bridged_godot, base, first, *scenario, "--no-replay")
        (found,) = _findings(reply)
        assert (code, reply["result"], found["class"], found["confidence"]) == (
            EXIT_FAILED,
            "fail_bug",
            "bug",
            "unreplayed",
        )
        run = json.loads((project / "playtest" / "runs" / first / "run.json").read_text())
        assert run["cost"] == {"tokens_in": 900, "tokens_out": 100, "usd": None}
        assert (project / "playtest" / "runs" / first / "actions.jsonl").is_file()
        second = _played(Session(run_cli, bridged_godot, project), 6)
        _, again = _judge(run_cli, bridged_godot, base, second, *scenario, "--no-replay")
        record = json.loads((project / "playtest" / "findings" / f"{found['id']}.json").read_text())
        assert (_findings(again)[0]["merged"], record["occurrences"]) == (True, 2)

    def test_a_run_without_measured_cost_is_invalid_and_a_live_session_is_refused(
        self, bridged_godot: GodotBinary, project: Path, run_cli: CliRunner, tmp_path: Path
    ) -> None:
        base, scenario = ["--project", str(project)], str(_scenario(tmp_path, "Main.frame", 99))
        played = _played(Session(run_cli, bridged_godot, project), 2)
        args = ["--scenario", scenario, "--no-replay"]
        _, reply = _judge(run_cli, bridged_godot, base, played, *args)
        assert (reply["result"], reply["reason"]) == ("invalid", "no_cost")
        code, refused = _judge(run_cli, bridged_godot, base, "never-started", *args)
        assert (code, refused["reason"]) == (EXIT_REFUSED, "refused")


class TestUsage:
    def test_cached_prompt_tokens_count_as_input(self, tmp_path: Path) -> None:
        path = tmp_path / "usage.json"
        usage = {"input_tokens": 10, "cache_read_input_tokens": 500, "output_tokens": 40}
        path.write_text(json.dumps({"usage": usage, "total_cost_usd": 0.02}))
        cost = read_usage(path)
        assert (cost.tokens_in, cost.tokens_out, cost.usd) == (510, 40, 0.02)

    def test_a_file_without_usage_is_refused(self, tmp_path: Path) -> None:
        path = tmp_path / "usage.json"
        path.write_text(json.dumps({"result": "done"}))
        with pytest.raises(ValueError, match="usage"):
            read_usage(path)


@pytest.mark.live_godot
class TestRealGodot:
    def test_a_planted_invariant_break_is_confirmed_by_its_replay(
        self, real_godot: GodotBinary, project: Path, run_cli: CliRunner, tmp_path: Path
    ) -> None:
        scenario = ["--scenario", str(_scenario(tmp_path, "Main.held", 5)), *TOKENS]
        base = ["--project", str(project)]
        played = _played(Session(run_cli, real_godot, project), 10)
        code, reply = _judge(run_cli, real_godot, base, played, *scenario, "--timeout", "60")
        (found,) = _findings(reply)
        assert (code, found["class"], found["confidence"]) == (EXIT_FAILED, "bug", "confirmed")


def _effect_scenario(folder: Path, query: str = "Main.frame") -> Path:
    path = _scenario(folder, query, 99)
    raw = json.loads(path.read_text())
    raw["success"][0]["value"] = 1
    path.write_text(json.dumps(raw))
    return path


def _session_files(project: Path, name: str, change: str) -> None:
    files = SessionFiles.of(project, name)
    files.folder.mkdir(parents=True)
    SessionConfig(
        project,
        Path("godot"),
        scene="res://other.tscn" if change == "scene" else None,
        seed=int(change == "seed"),
        native=change == "native",
    ).write(files.config)
    clean = change != "unclean"
    files.write_state({"state": "ended", "ok": clean, "reason": "ok" if clean else "bridge_lost"})
    acts = {
        "play": [{"f": 1, "click": "/root/Main/Start"}],
        "unclean": [{"f": 1, "click": "/root/Main/Start"}],
        "late_click": [{"f": 2, "click": "/root/Main/Start"}],
        "press": [{"f": 1, "action": "walk", "pressed": True, "strength": 1.0}],
        "release": [{"f": 1, "action": "walk", "pressed": False, "strength": 0.0}],
        "zero": [{"f": 1, "action": "walk", "pressed": True, "strength": 0.0}],
        "semantic": [{"f": 1, "do": "build"}],
        "applied": [{"f": 1, "click": "/root/Main/Start"}],
        "bug": [{"f": 1, "click": "/root/Main/Start"}],
    }
    played = name == "play"
    rows = []
    length = 3 if change in {"late_timer", "late_click"} else 2
    act_step = 2 if change == "late_click" else 1
    for n in range(1 if change == "short" else length):
        value = int((n == 1 and (played or change == "timer")) or change == "initial_goal")
        if n == 2 and change == "late_timer":
            value = 1
        if n == 0 and change == "initial_mismatch":
            value = -1
        rows.append(
            {
                "step": n,
                "frames": n * (2 if change == "schedule" else 1),
                "wall_s": 0,
                "act": [{"kind": "click", "target": "Start"}]
                if n and change in {"requested", "rejected"}
                else [],
                "obs": {
                    "frame": n,
                    "scene": "res://different.tscn"
                    if change == "observed_scene"
                    else "res://main.tscn",
                    "entities": [{"path": "/root/Main", "state": {"frame": value}}],
                    "acts": acts.get(change, []) if n == act_step else [],
                    "errors": ["ERROR: planted bug"] if n and change == "bug" else [],
                },
            }
        )
    files.trace.write_text("".join(json.dumps(row) + "\n" for row in rows))


@pytest.mark.parametrize(
    ("play", "control", "reason"),
    [
        ("play", "idle", "pass"),
        ("press", "idle", "pass"),
        ("play", "timer", "no_effect"),
        ("unclean", "idle", "bad_session"),
        ("late_click", "idle", "no_effect"),
        ("play", "late_timer", "pass"),
        ("release", "idle", "no_effect"),
        ("zero", "idle", "no_effect"),
        ("semantic", "idle", "no_effect"),
        ("rejected", "idle", "no_effect"),
        ("initial_goal", "idle", "no_effect"),
        ("milestone", "idle", "no_effect"),
        ("play", "requested", "bad_control"),
        ("play", "applied", "bad_control"),
        ("play", "seed", "bad_control"),
        ("play", "scene", "bad_control"),
        ("play", "observed_scene", "bad_control"),
        ("play", "native", "bad_control"),
        ("play", "schedule", "bad_control"),
        ("play", "initial_mismatch", "bad_control"),
        ("play", "unclean", "bad_control"),
        ("play", "short", "bad_control"),
        ("play", "missing", "bad_control"),
        ("play", "same_session", "bad_control"),
        ("bug", "missing", "fail_bug"),
    ],
)
def test_effect_verdict(
    bridged_godot: GodotBinary,
    run_cli: CliRunner,
    tmp_path: Path,
    play: str,
    control: str,
    reason: str,
) -> None:
    scenario = _effect_scenario(tmp_path)
    if play == "milestone":
        raw = json.loads(scenario.read_text())
        raw["milestones"] = [
            {"id": "more", "query": "Main.frame", "op": ">", "value": 1, "expect_within_steps": 2}
        ]
        scenario.write_text(json.dumps(raw))
        play = "play"
    _session_files(tmp_path, "play", play)
    if control not in {"missing", "same_session"}:
        _session_files(tmp_path, "control", control)
    code, reply = _judge(
        run_cli,
        bridged_godot,
        ["--project", str(tmp_path)],
        "play",
        "--scenario",
        str(scenario),
        *TOKENS,
        "--no-replay",
        "--require-effect",
        "--control",
        "play" if control == "same_session" else "control",
    )
    result = reason if reason in {"pass", "fail_bug"} else "invalid"
    assert (code, reply["result"], reply["reason"]) == (int(reason != "pass"), result, reason)


@pytest.mark.parametrize("flags", [("--require-effect",), ("--control", "idle")])
def test_effect_flags_require_each_other(
    bridged_godot: GodotBinary, run_cli: CliRunner, tmp_path: Path, flags: tuple[str, ...]
) -> None:
    scenario = _effect_scenario(tmp_path)
    _session_files(tmp_path, "play", "play")
    code, _ = _judge(
        run_cli,
        bridged_godot,
        ["--project", str(tmp_path)],
        "play",
        "--scenario",
        str(scenario),
        *TOKENS,
        "--no-replay",
        *flags,
    )
    assert code == EXIT_REFUSED


@pytest.mark.live_godot
def test_a_real_click_wins_against_paired_idle(
    real_godot: GodotBinary, project: Path, run_cli: CliRunner, tmp_path: Path
) -> None:
    session = Session(run_cli, real_godot, project)
    idle = Session(run_cli, real_godot, project)
    assert session.start()["ok"]
    try:
        assert session.obs(frames=2)["hash"] == "clicks=0 built= held=0"
        assert session.obs({"kind": "click", "target": "/root/Main/Start"})["hash"] == (
            "clicks=1 built= held=0"
        )
    finally:
        assert session.end()["reason"] == "ok"
    assert idle.start()["ok"]
    try:
        idle.obs(frames=2)
        assert idle.obs()["hash"] == "clicks=0 built= held=0"
    finally:
        assert idle.end()["reason"] == "ok"
    scenario = _effect_scenario(tmp_path, "Main.clicks")
    code, reply = _judge(
        run_cli,
        real_godot,
        session.base,
        session.id,
        "--scenario",
        str(scenario),
        *TOKENS,
        "--no-replay",
        "--require-effect",
        "--control",
        idle.id,
    )
    assert (code, reply["result"], reply["passed_at_step"]) == (0, "pass", 2)
