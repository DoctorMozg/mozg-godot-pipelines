"""Exercise outcomes require actual progress and coverage."""

import json
import shutil
from pathlib import Path

import pytest
from godotkit.cli import main
from godotkit.exercise import judge


@pytest.fixture
def completed() -> dict[str, object]:
    return {
        "status": "ok",
        "progress": 10,
        "ticks": 20,
        "checks": {"save_load": 10},
        "outcome": "state",
        "idleTicks": 2,
        "managedStart": 90,
        "managedEnd": 100,
    }


@pytest.mark.parametrize(
    ("fields", "reason"),
    [
        ({}, "ok"),
        ({"status": "ended", "progress": 2}, "early_end"),
        ({"progress": 9}, "early_end"),
        ({"ticks": 50, "idleTicks": 7}, "stalled"),
        ({"managedEnd": 130}, "memory_growth"),
        ({"checks": {"save_load": 0}}, "missing_checks"),
        ({"checks": {"other": 10}}, "missing_checks"),
    ],
)
def test_incomplete_soak(
    completed: dict[str, object], fields: dict[str, object], reason: str
) -> None:
    assert (
        judge({**completed, **fields}, 10, ["save_load"], {"max_idle": 5, "max_growth": 20})
        == reason
    )


@pytest.mark.live_godot
def test_multiple_seeds_and_long_run(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    if not shutil.which("dotnet"):
        pytest.skip("dotnet missing")
    game = tmp_path / "project"
    assert main(["new-core", str(game)]) == 0
    assert main(["test", "--project", str(game), "--full"]) == 0
    capsys.readouterr()
    flags = [
        "--project",
        str(game),
        "--scenario",
        "early-game",
        "--adapter",
        str(game / "tests/bin/Release/net8.0/Checks.dll"),
        "--invariant",
        "save_load",
        "--invariant",
        "charge_bounds",
    ]
    assert main(["invariants", *flags, "--steps", "75", "--seeds", "3"]) == 0
    results = json.loads(capsys.readouterr().out)["results"]
    assert [row["seed"] for row in results] == [0, 1, 2]
    assert all(row["checks"]["charge_bounds"] == 75 for row in results)
    assert main(["soak", *flags, "--days", "200"]) == 0
    row = json.loads(capsys.readouterr().out)["results"][0]
    assert row["progress"] == 200
    assert row["ticks"] > 200
    assert main(["soak", *flags, "--days", "20", "--max-idle", "1"]) == 1
    assert json.loads(capsys.readouterr().out)["reason"] == "stalled"


def test_violation_without_outcome_cannot_be_replayed() -> None:
    partial: dict[str, object] = {
        "status": "failed",
        "commands": ["fire"],
        "failure": "charge_bounds",
    }
    with pytest.raises(ValueError, match="outcome"):
        judge(partial, 1, ["charge_bounds"], {"max_idle": None, "max_growth": None})
