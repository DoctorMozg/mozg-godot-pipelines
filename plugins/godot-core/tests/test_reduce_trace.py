"""A shorter sequence must reproduce the exact same broken rule."""

import json
import shutil
import sys
from pathlib import Path

import pytest
from godotkit.cli import main


@pytest.fixture
def run_args(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    tool = tmp_path / "dotnet"
    tool.write_text(
        f"#!{sys.executable}\n"
        + """
import json,sys
req=json.load(sys.stdin)
commands=req.get('commands',['idle','start','wait','attack','wait','finish'])
if not commands or 'start' not in commands:
    print(json.dumps({'status':'invalid'}))
else:
    rule='dead' if 'attack' in commands and 'finish' in commands else 'charge'
    print(json.dumps({'status':'failed','failure':rule,'commands':commands,'outcome':','.join(commands)}))
"""
    )
    tool.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    dll = tmp_path / "game.dll"
    dll.touch()
    return ["--adapter", str(dll), "--project", str(tmp_path)]


def test_minimize_replay_and_stale_build(
    run_args: list[str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    report = tmp_path / "failure.json"
    args = [
        "invariants",
        *run_args,
        "--scenario",
        "boss",
        "--invariant",
        "dead",
        "--steps",
        "8",
        "--out",
        str(report),
    ]
    assert main(args) == 1
    result = json.loads(report.read_text())
    assert len(result["results"][0]["commands"]) == 6
    assert result["reduction"]["commands"] == ["start", "attack", "finish"]
    assert result["reduction"]["verified"]
    capsys.readouterr()
    replay = ["reproduce", *run_args, "--report", str(report)]
    assert main(replay) == 1
    assert json.loads(capsys.readouterr().out)["reproduced"]
    Path(run_args[1]).write_bytes(b"new build")
    assert main(replay) == 3


def test_bound_attempts(run_args: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    assert (
        main(
            [
                "invariants",
                *run_args,
                "--scenario",
                "boss",
                "--invariant",
                "dead",
                "--steps",
                "8",
                "--attempts",
                "1",
            ]
        )
        == 1
    )
    reduction = json.loads(capsys.readouterr().out)["reduction"]
    assert reduction["attempts"] == 1
    assert reduction["complete"] is False


@pytest.mark.live_godot
def test_reduce_real_charge_regression(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    if not shutil.which("dotnet"):
        pytest.skip("dotnet missing")
    root = tmp_path / "game"
    assert main(["new-core", str(root)]) == 0
    source = root / "Core/Battle.cs"
    source.write_text(source.read_text().replace("=> (3, Boss, 3)", "=> (4, Boss, 3)"))
    assert main(["test", "--project", str(root), "--full"]) == 0
    capsys.readouterr()
    dll = root / "tests/bin/Release/net8.0/Checks.dll"
    args = ["--project", str(root), "--adapter", str(dll)]
    report = tmp_path / "bug.json"
    assert (
        main(
            [
                "invariants",
                *args,
                "--scenario",
                "early-game",
                "--invariant",
                "charge_bounds",
                "--steps",
                "50",
                "--seed",
                "48",
                "--out",
                str(report),
            ]
        )
        == 1
    )
    result = json.loads(report.read_text())
    assert result["reduction"]["commands"] == ["approach", "reload"]
    assert main(["reproduce", *args, "--report", str(report)]) == 1
