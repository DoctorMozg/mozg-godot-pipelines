"""Debug evidence: import with its limits, correlation, replay proposals and bridge upgrades."""

from __future__ import annotations

import json
from collections.abc import Callable
from hashlib import sha256
from pathlib import Path
from typing import Any

import pytest
from debug_evidence_rig import ERROR, Spool, error_log
from godotkit import report_setup
from godotkit.actions import Gesture, Recording
from godotkit.cli import main
from godotkit.locate import GodotBinary
from godotkit_rig import FakeGodotFactory, write_png

Json = dict[str, Any]
Report = Callable[..., tuple[int, Json]]


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "game"
    root.mkdir()
    (root / "project.godot").write_text("config_version=5\n")
    return root


@pytest.fixture
def spool(tmp_path: Path) -> Spool:
    return Spool(tmp_path / "spool")


@pytest.fixture
def report(project: Path, capsys: pytest.CaptureFixture[str]) -> Report:
    def run(action: str, *args: str) -> tuple[int, Json]:
        code = main(["report", action, *args, "--project", str(project)])
        return code, json.loads(capsys.readouterr().out.splitlines()[-1])

    return run


@pytest.fixture
def load(report: Report, spool: Spool) -> Callable[[], tuple[int, Json]]:
    return lambda: report("import", str(spool.root), "--project-id", "game", "--evidence")


Load = Callable[[], tuple[int, Json]]


class TestImport:
    def test_evidence_is_opt_in(self, report: Report, spool: Spool, project: Path) -> None:
        spool.mark()
        code, reply = report("import", str(spool.root), "--project-id", "game")
        assert code == 0
        assert not any("evidence" in key for key in reply)
        assert not (project / ".godotkit/reports/evidence").exists()

    def test_marks_and_notes_import_once(self, load: Load, spool: Spool, project: Path) -> None:
        write_png(spool.mark() / "frame.png", (1, 2, 3))
        spool.note("r1", "n1")
        code, reply = load()
        assert code == 0, reply
        assert (reply["evidence_imported"], reply["evidence_duplicate"]) == (3, 0)
        stored = project / ".godotkit/reports/evidence/r1"
        names = {path.relative_to(stored).as_posix() for path in stored.rglob("*.*")}
        assert names == {"context.json", "frame.png", "notes/n1/context.json"}
        code, reply = load()
        assert code == 0
        assert (reply["evidence_imported"], reply["evidence_duplicate"]) == (0, 3)

    @pytest.mark.parametrize(
        ("name", "data", "detail"),
        [
            ("frame.png", b"GIF89a", "PNG"),
            ("frame.png", b"\x89PNG\r\n\x1a\n" + b"0" * 8 * 1024 * 1024, "exceeds"),
            ("context.json", b" " * (1024 * 1024 + 1), "exceeds"),
            ("context.json", b'{"version": 1}', "fields"),
            ("context.json", b"[" * 100_000, "JSON"),
            ("context.json", b"\xff\xfe", "JSON"),
        ],
    )
    def test_a_bad_file_is_rejected_alone(
        self, load: Load, spool: Spool, name: str, data: bytes, detail: str
    ) -> None:
        spool.mark("good")
        (spool.mark() / name).write_bytes(data)
        code, reply = load()
        assert code == 3
        assert [detail in row["detail"] for row in reply["evidence_rejected"]] == [True]
        assert reply["evidence_imported"] == (2 if name == "frame.png" else 1)

    @pytest.mark.parametrize(
        ("changes", "detail"),
        [
            ({"version": 2}, "version"),
            ({"report_id": "../r2"}, "folder"),
            ({"errors": [ERROR] * 51}, "errors"),
            ({"errors": [{**ERROR, "message": "x" * 501}]}, "errors"),
            ({"metrics": [{}] * 121}, "metrics"),
            ({"history": {"frames": 36_001}}, "frames"),
            ({"history": {"rows": [{"f": 0, "do": "x"}]}}, "frame"),
            ({"history": {"rows": "many"}}, "rows"),
            ({"history": {"anchor": "checkpoint"}}, "checkpoint"),
            ({"history": {"anchor": "checkpoint", "checkpoint": "x" * 262_145}}, "checkpoint"),
        ],
    )
    def test_a_context_outside_the_contract_is_rejected(
        self, load: Load, spool: Spool, changes: Json, detail: str
    ) -> None:
        spool.mark("r1", **changes)
        code, reply = load()
        assert code == 3
        assert detail in reply["evidence_rejected"][0]["detail"]

    def test_symlinks_traversal_and_unknown_owners_are_rejected(
        self, load: Load, spool: Spool, tmp_path: Path, project: Path
    ) -> None:
        outside = Spool(tmp_path / "outside").mark()
        spool.mark("linked")
        (spool.root / "evidence/linked/context.json").unlink()
        (spool.root / "evidence/linked/context.json").symlink_to(outside / "context.json")
        (spool.root / "evidence/r1").symlink_to(outside)
        spool.evidence("stranger")
        spool.evidence("..bad")
        spool.mark("real")
        spool.note("real", "n1")
        (spool.root / "events/n1.json").unlink()
        code, reply = load()
        assert code == 3
        files = {row["file"] for row in reply["evidence_rejected"]}
        assert files == {"linked/context.json", "r1", "stranger", "..bad", "real/notes/n1"}
        assert reply["evidence_imported"] == 1
        assert not list(project.rglob("..bad"))

    def test_changed_evidence_never_replaces_the_stored_one(
        self, load: Load, spool: Spool, project: Path
    ) -> None:
        spool.mark()
        load()
        spool.mark(state_hash="other")
        code, reply = load()
        assert code == 3
        assert "differs" in reply["evidence_rejected"][0]["detail"]
        stored = project / ".godotkit/reports/evidence/r1/context.json"
        assert json.loads(stored.read_text())["state_hash"] == "h3"


def test_correlation_suggests_the_same_error_in_a_scene(
    load: Load, spool: Spool, report: Report, project: Path
) -> None:
    spool.mark("r1", errors=[ERROR], spikes=[{"ms": 30}])
    spool.mark("r2", errors=[{**ERROR, "message": "Lost door 4"}], spikes=[{"ms": 41}])
    spool.mark("r3", errors=[{**ERROR, "script": "res://other.gd:1"}])
    spool.mark("r4")
    load()
    before = sorted(project.rglob("*"))
    code, reply = report("correlate")
    assert code == 0
    assert [entry["ids"] for entry in reply["suggestions"]] == [["r1", "r2"]]
    assert reply["suggestions"][0]["spikes"] == {"r1": [{"ms": 30}], "r2": [{"ms": 41}]}
    assert sorted(project.rglob("*")) == before


class TestProposal:
    def _propose(self, load: Load, report: Report, spool: Spool, **changes: object) -> Json:
        spool.mark("r1", **changes)
        load()
        return report("propose-replay", "r1")[1]

    def test_a_launch_history_keeps_its_frames(
        self, load: Load, report: Report, spool: Spool, project: Path
    ) -> None:
        reply = self._propose(load, report, spool)
        assert reply["status"] == "proposed"
        path = project / ".godotkit/reports/proposals/r1.jsonl"
        assert reply["proposal"] == path.relative_to(project).as_posix()
        recording = Recording.read(path)
        assert (recording.scene, recording.frames) == ("res://main.tscn", 3)
        assert recording.acts == ((1, "walk", True, 1.0),)
        assert recording.gestures == (Gesture(2, "do", "wave.start", {"wave": 2}),)
        assert json.loads(path.read_text().splitlines()[-1]) == {"f": 3, "hash": "h3"}
        assert report("propose-replay", "r1")[0] == 0

    @pytest.mark.parametrize(
        ("history", "restore"),
        [
            ({"seed": 9}, {"id": "seed.set", "args": {"seed": 9}}),
            (
                {"anchor": "checkpoint", "checkpoint": "save", "seed": 9},
                {"id": "checkpoint.load", "args": {"data": "save"}},
            ),
        ],
    )
    def test_a_restore_takes_its_own_first_frame(
        self, load: Load, report: Report, spool: Spool, project: Path, history: Json, restore: Json
    ) -> None:
        self._propose(load, report, spool, history=history)
        recording = Recording.read(project / ".godotkit/reports/proposals/r1.jsonl")
        assert recording.frames == 4
        assert recording.hashes == {4: "h3"}
        assert recording.acts == ((2, "walk", True, 1.0),)
        assert recording.gestures == (
            Gesture(1, "do", "__debug_restore", restore),
            Gesture(3, "do", "wave.start", {"wave": 2}),
        )

    @pytest.mark.parametrize(
        ("changes", "reason"),
        [
            ({"history": {"truncated": True}}, "insufficient_history"),
            ({"history": {"frames": 0, "rows": []}}, "insufficient_history"),
            (
                {"history": {"rows": [{"f": 1, "do": "a", "args": {"k": "<redacted>"}}]}},
                "redacted_input",
            ),
            (
                {"history": {"rows": [{"f": 1, "do": "a", "args": {"k": "<home>/x"}}]}},
                "redacted_input",
            ),
            (
                {"history": {"anchor": "checkpoint", "checkpoint": "in <home>/x"}},
                "redacted_input",
            ),
        ],
    )
    def test_an_incomplete_history_is_refused(
        self, load: Load, report: Report, spool: Spool, project: Path, changes: Json, reason: str
    ) -> None:
        assert self._propose(load, report, spool, **changes)["reason"] == reason
        assert not (project / ".godotkit/reports/proposals").exists()

    def test_unknown_reports_and_missing_contexts_are_told_apart(
        self, load: Load, report: Report, spool: Spool
    ) -> None:
        folder = spool.mark()
        (folder / "context.json").unlink()
        load()
        assert report("propose-replay", "nope")[1]["reason"] == "unknown_report"
        assert report("propose-replay", "r1")[1]["reason"] == "no_context"

    def test_an_edited_proposal_is_kept(
        self, load: Load, report: Report, spool: Spool, project: Path
    ) -> None:
        self._propose(load, report, spool)
        path = project / ".godotkit/reports/proposals/r1.jsonl"
        path.write_text(path.read_text().replace("h3", "mine"))
        code, reply = report("propose-replay", "r1")
        assert (code, reply["reason"]) == (3, "edited_proposal")
        assert "mine" in path.read_text()

    def test_a_command_after_the_last_tick_has_no_hash_to_reach(
        self, load: Load, report: Report, spool: Spool, project: Path
    ) -> None:
        rows = [{"f": 4, "do": "wave.start", "args": {"wave": 2}}]
        reply = self._propose(load, report, spool, history={"rows": rows})
        assert reply["criterion"] is None
        recording = Recording.read(project / ".godotkit/reports/proposals/r1.jsonl")
        assert (recording.frames, recording.hashes) == (4, {})


class TestConfirmation:
    """The fake Godot replays; its log and hash decide what a proposal becomes."""

    HASH = 'GODOTKIT_REPLAY_HASH {"f": 3, "hash": "h3"}\n'
    DONE = 'GODOTKIT_REPLAY {"frames": 3, "hashes": 1, "state": "/root/Main"}\n'

    @pytest.fixture
    def confirm(
        self, load: Load, report: Report, spool: Spool, monkeypatch: pytest.MonkeyPatch
    ) -> Callable[..., Json]:
        def run(godot: GodotBinary, **changes: object) -> Json:
            monkeypatch.setenv("GODOT_BIN", str(godot.path))
            spool.mark("r1", **changes)
            load()
            code, reply = report("propose-replay", "r1", "--run")
            assert code == 0, reply
            return reply

        return run

    def test_the_captured_hash_twice_confirms(
        self, confirm: Callable[..., Json], fake_godot: FakeGodotFactory
    ) -> None:
        reply = confirm(fake_godot(self.HASH + self.DONE))
        assert (reply["status"], reply["reason"], len(reply["attempts"])) == ("confirmed", "ok", 2)

    @pytest.mark.parametrize(
        ("log", "reason"),
        [
            (HASH.replace("h3", "h4") + DONE, "mismatch"),
            (error_log() + HASH + DONE, "engine_error"),
        ],
    )
    def test_another_state_or_a_new_error_stays_proposed(
        self, confirm: Callable[..., Json], fake_godot: FakeGodotFactory, log: str, reason: str
    ) -> None:
        reply = confirm(fake_godot(log))
        assert (reply["status"], reply["reason"]) == ("proposed", reason)

    def test_the_same_error_twice_confirms_without_a_hash(
        self, confirm: Callable[..., Json], fake_godot: FakeGodotFactory
    ) -> None:
        earlier = {**ERROR, "message": "Something older"}
        reply = confirm(fake_godot(error_log()), errors=[earlier, ERROR], state_hash=None)
        assert (reply["status"], len(reply["attempts"])) == ("confirmed", 2)
        assert reply["criterion"]["kind"] == "error"

    @pytest.mark.parametrize(
        "log",
        [
            error_log("Found door 99"),
            error_log(script="res://m.gd:10"),
            HASH + DONE,
        ],
    )
    def test_a_different_or_missing_error_stays_proposed(
        self, confirm: Callable[..., Json], fake_godot: FakeGodotFactory, log: str
    ) -> None:
        reply = confirm(fake_godot(log), errors=[ERROR])
        assert (reply["status"], reply["reason"]) == ("proposed", "error_not_reproduced")
        assert len(reply["attempts"]) == 2

    def test_an_error_seen_once_stays_proposed(
        self, confirm: Callable[..., Json], fake_godot: FakeGodotFactory, tmp_path: Path
    ) -> None:
        log = tmp_path / "log"
        log.write_text(error_log())
        once = f'if [[ "$*" == *godotkit-replay* ]]; then cat {log}; : > {log}; fi'
        reply = confirm(fake_godot(shell=once), errors=[ERROR])
        assert [attempt["matched"] for attempt in reply["attempts"]] == [True, False]
        assert reply["status"] == "proposed"

    def test_no_criterion_never_runs(
        self, confirm: Callable[..., Json], fake_godot: FakeGodotFactory
    ) -> None:
        reply = confirm(fake_godot(self.DONE), state_hash=None)
        assert (reply["status"], reply["reason"]) == ("proposed", "no_criterion")
        assert reply["attempts"] == []


class TestBridgeUpgrade:
    OLD = "extends CanvasLayer\n# shipped before\n"

    @pytest.fixture
    def setup(
        self,
        project: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> Callable[..., tuple[int, Json]]:
        shipped = tmp_path / "shipped.json"
        digest = sha256(self.OLD.encode()).hexdigest()
        shipped.write_text(json.dumps({"report/report.gd": [digest]}))
        monkeypatch.setattr(report_setup, "SHIPPED", shipped)

        def run(*flags: str) -> tuple[int, Json]:
            args = ["--project", str(project), "--project-id", "game", *flags]
            code = main(["report-setup", *args])
            return code, json.loads(capsys.readouterr().out)

        return run

    def test_a_shipped_script_is_upgraded(
        self, setup: Callable[..., tuple[int, Json]], project: Path
    ) -> None:
        setup("--apply")
        script = project / report_setup.SCRIPT
        current = script.read_text()
        script.write_text(self.OLD)
        code, reply = setup()
        assert (code, reply["create"], reply["upgrade"]) == (0, [], [report_setup.SCRIPT])
        assert script.read_text() == self.OLD
        assert setup("--apply")[0] == 0
        assert script.read_text() == current
        assert setup()[1]["upgrade"] == []

    def test_an_edited_script_stops_the_whole_upgrade(
        self, setup: Callable[..., tuple[int, Json]], project: Path
    ) -> None:
        setup("--apply")
        script = project / report_setup.SCRIPT
        script.write_text(self.OLD)
        editor = script.with_name("editor.gd")
        editor.write_text(self.OLD)
        code, reply = setup("--apply")
        assert code == 3
        assert "edited" in reply["detail"]
        assert script.read_text() == self.OLD
