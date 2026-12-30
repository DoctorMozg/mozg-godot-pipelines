"""Exercise the adapter boundary with a process that models hit points and ticks."""

from __future__ import annotations

import hashlib
import json
import sys
from collections.abc import Callable
from pathlib import Path

import pytest
from godotkit import cli
from godotkit.contracts import Json

Run = Callable[..., dict[str, Json]]
FAKE = """import json, sys, time
from pathlib import Path
req = json.load(sys.stdin)
mode = Path("mode").read_text() if Path("mode").is_file() else ""
if mode == 'exit': sys.exit(1)
if mode == 'timeout': time.sleep(10)
state = req["snapshot"] or {"tick": 0, "hp": req["seed"]}
frames = [{"tick": state["tick"], "state": state}]
for command in req["commands"]:
    damage = command["hit"] + int(mode == 'drift' and req["snapshot"] is not None)
    state = {"tick": state["tick"] + 1, "hp": state["hp"] - damage}
    frames.append({"tick": state["tick"], "state": state, "screenshot":"battle.png"})
if mode == "short": frames.pop()
if mode == "tick": frames[1]["tick"] = 0
with open("requests","a") as log: print(len(req["commands"]), file=log)
print(json.dumps({"version": 1, "frames": frames}))
"""


@pytest.fixture
def run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> Run:
    folder = tmp_path / "playtest/scenarios"
    folder.mkdir(parents=True)
    for name, hp in (("fight", 3), ("broken", 4)):
        steps = [
            {"command": {"hit": 2}, "checkpoint": "boss"},
            {"command": {"hit": 2}, "expect": {"hp": hp}},
            {"command": {"hit": 1}},
        ]
        spec = {"version": 1, "seed": 7, "steps": steps}
        (folder / f"{name}.json").write_text(json.dumps(spec))
    dll = tmp_path / "battle.dll"
    dll.write_bytes(b"build")
    dotnet = tmp_path / "dotnet"
    dotnet.write_text(f"#!{sys.executable}\n{FAKE}")
    dotnet.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))

    def invoke(*args: str) -> dict[str, Json]:
        flags = ["--adapter", str(dll), "--project", str(tmp_path)]
        code = cli.main(["scenario", *args, *flags])
        result: dict[str, Json] = json.loads(capsys.readouterr().out)
        assert (code == 0) == result["ok"]
        return result

    return invoke


def test_fast_resume_and_fresh_verification(run: Run, tmp_path: Path) -> None:
    assert run("run", "fight")["ok"]
    assert run("resume", "boss", "--verify")["ok"]
    assert (tmp_path / "requests").read_text().splitlines() == ["3", "2", "3"]
    (tmp_path / "mode").write_text("drift")
    assert run("resume", "boss")["reason"] == "drift"


def test_replays_only_the_failing_prefix(run: Run, tmp_path: Path) -> None:
    error = run("run", "broken")
    assert error["reason"] == "assertion_failed"
    assert error["expected"] == {"hp": 4}
    assert error["actual"] == {"tick": 2, "hp": 3}
    assert error["screenshot"] == "battle.png"
    assert run("replay", "--last-failure")["reproduced"]
    assert (tmp_path / "requests").read_text().splitlines() == ["3", "2"]


@pytest.mark.parametrize(
    "path", ["battle.dll", "playtest/scenarios/fight.json", ".godotkit/scenarios/boss.json"]
)
def test_modified_inputs_cannot_resume(run: Run, tmp_path: Path, path: str) -> None:
    assert run("run", "fight")["ok"]
    file = tmp_path / path
    if path.startswith("."):
        content = json.loads(file.read_text())
        content["snapshot"]["hp"] = 6
        file.write_text(json.dumps(content))
    else:
        file.write_bytes(file.read_bytes() + b" ")
    assert not run("resume", "boss")["ok"]
    assert (tmp_path / "requests").read_text().splitlines() == ["3"]


@pytest.mark.parametrize("mode", ["exit", "tick", "short", "timeout"])
def test_invalid_or_incomplete_run_fails(run: Run, tmp_path: Path, mode: str) -> None:
    (tmp_path / "mode").write_text(mode)
    assert not run("run", "fight", "--timeout", "1")["ok"]


def test_malformed_snapshot_with_valid_checksum_fails(run: Run, tmp_path: Path) -> None:
    assert run("run", "fight")["ok"]
    file = tmp_path / ".godotkit/scenarios/boss.json"
    content = json.loads(file.read_text())
    del content["checksum"]
    content["index"] = -1
    content["checksum"] = hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()
    file.write_text(json.dumps(content))
    assert run("resume", "boss")["reason"] == "refused"
    assert (tmp_path / "requests").read_text().splitlines() == ["3"]
