"""The probes with a debug action registry: dispatch, pause behavior and the replay restore tick."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from godotkit.actions import Gesture, Recording
from godotkit.locate import GodotBinary
from godotkit.output import EXIT_FAILED, EXIT_OK
from godotkit_rig import CliRunner, ProjectFactory
from test_play import Session

# A stand-in for the addon's registry: the same three methods and group, nothing else.
REGISTRY = """extends Node

var game: Node


func _ready() -> void:
	add_to_group(&"godot_debug_registry")


func has_action(id: StringName) -> bool:
	return id in [&"wave.start", &"build", &"fail", &"seed.set", &"checkpoint.load"]


func catalogue() -> Array[Dictionary]:
	return [
		{"id": "wave.start", "args": {"wave": "int"}, "label": "Wave", "mutates": true},
		{"id": "build", "args": {}, "label": "Build", "mutates": true},
	]


func run(id: StringName, args: Dictionary) -> Dictionary:
	if id == &"fail":
		return {"ok": false, "value": null, "error": "bad_args"}
	game.calls.append("%s:%d@%d%s" % [id, int(args.get("wave", args.get("seed", 0))),
		game.ticks, " paused" if get_tree().paused else ""])
	return {"ok": true, "value": int(args.get("wave", 0)), "error": ""}
"""
GAME = """extends Node

const REGISTRY := @REGISTRY@
const PAUSE_AT := @PAUSE_AT@
const ACTOR := "@ACTOR@"

var ticks: int = 0
var walked: int = 0
var calls: Array[String] = []


class Waker extends Node:
	var waited: int = 0

	func _init() -> void:
		process_mode = Node.PROCESS_MODE_ALWAYS

	func _physics_process(_delta: float) -> void:
		if get_tree().paused:
			waited += 1
			if waited == 10:
				get_tree().paused = false


func _ready() -> void:
	add_to_group(&"playtest_state")
	InputMap.add_action(&"walk")
	add_child(Waker.new())
	if REGISTRY:
		var registry: Node = load("res://registry.gd").new()
		registry.game = self
		add_child(registry)
	if ACTOR != "":
		var actor: Node = load("res://%s.gd" % ACTOR).new()
		actor.game = self
		actor.add_to_group(&"playtest_actor")
		add_child(actor)
	if PAUSE_AT == 0:
		get_tree().paused = true


func _physics_process(_delta: float) -> void:
	ticks += 1
	if Input.is_action_pressed(&"walk"):
		walked += 1
	if ticks == PAUSE_AT:
		get_tree().paused = true


func state_hash() -> String:
	return "ticks=%d walked=%d calls=%s" % [ticks, walked, ",".join(calls)]
"""
# Lists `build`, which the registry has too, and `dig`, which only it has.
LISTING_ACTOR = """extends Node

var game: Node


func playtest_actions() -> Array[Dictionary]:
	return [{"name": "build", "args": {}}, {"name": "dig", "args": {}}]


func playtest_do(action: String, _args: Dictionary) -> Dictionary:
	game.calls.append("actor " + action)
	return {"ok": true}
"""
PLAIN_ACTOR = """extends Node

var game: Node


func playtest_do(action: String, _args: Dictionary) -> void:
	game.calls.append("actor " + action)
"""


def _game(
    make_project: ProjectFactory, *, registry: bool = True, pause_at: int = -1, actor: str = ""
) -> Path:
    script = GAME.replace("@REGISTRY@", str(registry).lower())
    project = make_project(script.replace("@PAUSE_AT@", str(pause_at)).replace("@ACTOR@", actor))
    (project / "registry.gd").write_text(REGISTRY)
    (project / "listing.gd").write_text(LISTING_ACTOR)
    (project / "plain.gd").write_text(PLAIN_ACTOR)
    return project


def _restore(action: str, frame: int = 1) -> dict[str, object]:
    return {"f": frame, "do": "__debug_restore", "args": {"id": action, "args": {"seed": 9}}}


class Replay:
    def __init__(self, run_cli: CliRunner, godot: GodotBinary, folder: Path) -> None:
        self._run, self._godot, self._folder = run_cli, godot, folder

    def __call__(
        self, project: Path, *rows: dict[str, object], frames: int = 20
    ) -> tuple[int, dict[str, object], str]:
        """Replays the rows and returns the exit code, the reply and the last recorded hash."""
        script, out = self._folder / "in.jsonl", self._folder / "out.jsonl"
        header = {"schema": "godotkit-actions/1", "frames": frames, "every": 1}
        script.write_text("".join(json.dumps(row) + "\n" for row in (header, *rows)))
        args = ["replay", "--project", str(project), "--actions", str(script)]
        code, reply = self._run([*args, "--record", str(out)], self._godot)
        final = Recording.read(out).hashes[frames] if out.is_file() else ""
        out.unlink(missing_ok=True)
        return code, reply, final


@pytest.fixture
def replay(run_cli: CliRunner, real_godot: GodotBinary, tmp_path: Path) -> Replay:
    return Replay(run_cli, real_godot, tmp_path)


def test_restore_and_registry_rows_survive_an_actions_file(tmp_path: Path) -> None:
    gestures = (
        Gesture(1, "do", "__debug_restore", {"id": "seed.set", "args": {"seed": 9}}),
        Gesture(3, "do", "time.step"),
    )
    path = tmp_path / "bridge.jsonl"
    Recording(None, 3, 1, (), {3: "h"}, gestures).write(path)
    assert Recording.read(path).gestures == gestures


@pytest.mark.live_godot
class TestReplayDispatch:
    def test_a_registry_action_runs_with_no_actor(
        self, replay: Replay, make_project: ProjectFactory
    ) -> None:
        row = {"f": 3, "do": "wave.start", "args": {"wave": 2}}
        code, reply, final = replay(_game(make_project), row)
        assert code == EXIT_OK, reply
        assert final == "ticks=20 walked=0 calls=wave.start:2@2"

    @pytest.mark.parametrize(
        ("actor", "action", "call"),
        [
            ("listing", "dig", "actor dig"),
            ("plain", "dig", "actor dig"),
            ("listing", "wave.start", "wave.start:0@2"),
        ],
    )
    def test_the_owner_of_a_name_gets_the_call(
        self, replay: Replay, make_project: ProjectFactory, actor: str, action: str, call: str
    ) -> None:
        project = _game(make_project, actor=actor)
        code, reply, final = replay(project, {"f": 3, "do": action})
        assert code == EXIT_OK, reply
        assert final.endswith("calls=" + call)

    @pytest.mark.parametrize(
        ("actor", "action", "error"),
        [
            ("listing", "build", "ambiguous_action"),
            ("listing", "nuke", "unknown_semantic_action"),
            ("", "nuke", "no playtest_actor"),
            ("", "fail", "bad_args"),
        ],
    )
    def test_a_refused_call_fails_the_run(
        self,
        replay: Replay,
        make_project: ProjectFactory,
        actor: str,
        action: str,
        error: str,
    ) -> None:
        code, reply, _ = replay(_game(make_project, actor=actor), {"f": 3, "do": action})
        assert code == EXIT_FAILED
        assert error in json.dumps(reply)


@pytest.mark.live_godot
class TestReplayPause:
    @pytest.mark.parametrize(
        ("registry", "pause_at", "final"),
        [
            # The probe counts paused callbacks, so the game ticks fewer times than it counts.
            # The frame that pauses also ticks the waker once, so that pause skips nine.
            (True, 5, "ticks=11 walked=0 calls="),
            (True, 0, "ticks=10 walked=0 calls="),
            # Without a registry the probe stops with the tree, as it always did.
            (False, 5, "ticks=20 walked=0 calls="),
            (False, 0, "ticks=20 walked=0 calls="),
        ],
    )
    def test_paused_frames_count_only_with_a_registry(
        self,
        replay: Replay,
        make_project: ProjectFactory,
        registry: bool,
        pause_at: int,
        final: str,
    ) -> None:
        project = _game(make_project, registry=registry, pause_at=pause_at)
        code, reply, got = replay(project)
        assert code == EXIT_OK, reply
        assert got == final


@pytest.mark.live_godot
class TestReplayRestore:
    @pytest.mark.parametrize("action", ["seed.set", "checkpoint.load"])
    def test_the_restore_runs_paused_before_the_first_tick(
        self, replay: Replay, make_project: ProjectFactory, action: str
    ) -> None:
        walk = {"f": 2, "action": "walk", "pressed": True}
        code, reply, final = replay(_game(make_project), _restore(action), walk, frames=5)
        assert code == EXIT_OK, reply
        # Five frames, one of them the setup tick: four game ticks, all with the input held.
        assert final == f"ticks=4 walked=4 calls={action}:9@0 paused"

    @pytest.mark.parametrize(
        ("registry", "rows", "error"),
        [
            (True, [_restore("wave.start")], "cannot restore"),
            (True, [_restore("seed.set", frame=3)], "only on frame 1"),
            (True, [_restore("seed.set"), {"f": 1, "action": "walk", "pressed": True}], "frame 1"),
            (False, [_restore("seed.set")], "no debug registry"),
        ],
    )
    def test_a_misplaced_or_foreign_restore_fails_the_run(
        self,
        replay: Replay,
        make_project: ProjectFactory,
        registry: bool,
        rows: list[dict[str, object]],
        error: str,
    ) -> None:
        code, reply, _ = replay(_game(make_project, registry=registry), *rows, frames=5)
        assert code == EXIT_FAILED
        assert error in json.dumps(reply)


@pytest.mark.live_godot
class TestBridge:
    def _session(
        self, run_cli: CliRunner, godot: GodotBinary, project: Path
    ) -> tuple[Session, dict[str, object]]:
        session = Session(run_cli, godot, project)
        started = session.start()
        assert started["ok"], started
        return session, started

    def _replayed(self, run_cli: CliRunner, godot: GodotBinary, session: Session) -> None:
        ended = session.end()
        assert ended["ok"], ended
        args = ["replay", *session.base, "--actions", str(ended["recording"])]
        code, reply = run_cli(args, godot)
        assert (code, reply["reason"]) == (EXIT_OK, "ok"), reply

    def test_dispatch_matches_replay_and_refusals_stay_out_of_the_recording(
        self, real_godot: GodotBinary, make_project: ProjectFactory, run_cli: CliRunner
    ) -> None:
        project = _game(make_project, actor="listing")
        session, started = self._session(run_cli, real_godot, project)
        names = [entry["name"] for entry in started["hello"]["catalogue"]]  # type: ignore[index]
        assert names == ["build", "dig", "wave.start"]
        obs = session.obs(
            {"kind": "do", "name": "wave.start", "args": {"wave": 2}},
            {"kind": "do", "name": "dig"},
            {"kind": "do", "name": "build"},
            {"kind": "do", "name": "nuke"},
            {"kind": "do", "name": "fail"},
        )
        assert obs["hash"] == "ticks=1 walked=0 calls=wave.start:2@0,actor dig"
        reasons = [row["reason"] for row in obs["rejected"]]  # type: ignore[attr-defined]
        assert reasons == ["ambiguous_action", "unknown_semantic_action", "bad_args"]
        assert obs["results"][0]["result"] == {"ok": True, "value": 2, "error": ""}  # type: ignore[index]
        self._replayed(run_cli, real_godot, session)

    @pytest.mark.parametrize(
        ("registry", "pause_at", "ticks"),
        [(True, 5, 11), (True, 0, 10), (False, 5, 20), (False, 0, 20)],
    )
    def test_a_step_through_a_pause_replays_to_the_same_hash(
        self,
        real_godot: GodotBinary,
        make_project: ProjectFactory,
        run_cli: CliRunner,
        registry: bool,
        pause_at: int,
        ticks: int,
    ) -> None:
        project = _game(make_project, registry=registry, pause_at=pause_at)
        session, _ = self._session(run_cli, real_godot, project)
        obs = session.obs(frames=20)
        assert (obs["frame"], obs["hash"]) == (20, f"ticks={ticks} walked=0 calls=")
        self._replayed(run_cli, real_godot, session)
