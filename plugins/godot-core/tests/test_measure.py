"""Measurements must correspond to the requested game and workload."""

import json
import shutil
from pathlib import Path

import pytest
from godotkit.cli import main
from godotkit.measure import read_sample


@pytest.fixture
def sample() -> dict[str, object]:
    return {
        "workload": 100,
        "steps": 45,
        "outcome": "replay-hash",
        "metrics": {"tick_ms": 3.0, "allocated_bytes": 4},
    }


@pytest.mark.parametrize(
    "bad",
    [
        {"outcome": ""},
        {"workload": False},
        {"steps": 0},
        {"metrics": {"time": -1}},
        {"metrics": {"time": float("nan")}},
        {"metrics": {}},
    ],
)
def test_refuse_corrupt_samples(sample: dict[str, object], bad: dict[str, object]) -> None:
    with pytest.raises(ValueError, match=r"missing|invalid"):
        read_sample({**sample, **bad})


@pytest.mark.live_godot
def test_runner_measures_actual_combat(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    if not shutil.which("dotnet"):
        pytest.skip("dotnet missing")
    root = tmp_path / "game"
    assert main(["new-core", str(root)]) == 0
    assert main(["test", "--project", str(root), "--full"]) == 0
    capsys.readouterr()
    dll = root / "tests/bin/Release/net8.0/Checks.dll"
    flags = [
        "--project",
        str(root),
        "--adapter",
        str(dll),
        "--scenario",
        "early-game",
        "--size",
        "5",
        "--steps",
        "60",
        "--runs",
        "2",
    ]
    dest = tmp_path / "sample.json"
    assert main(["profile", *flags, "--out", str(dest)]) == 0
    report = json.loads(dest.read_text())
    a, b = report["samples"]
    assert a["outcome"] == b["outcome"]
    assert a["steps"] == 60
    assert a["workload"] == 5
    assert a["metrics"]["tick_p99_ms"] >= a["metrics"]["tick_p50_ms"]
    assert a["metrics"]["allocated_bytes"] > 0
    assert a["metrics"]["gc_pause_ms"] >= 0
    assert a["metrics"]["simulation_tps"] > 0
    assert report["environment"]["configuration"] == "Release"
    assert report["environment"]["runtime"].startswith(".NET")
    assert main(["allocations", *flags]) == 0
    assert main(["profile", *flags, "--out", str(dest)]) == 3
