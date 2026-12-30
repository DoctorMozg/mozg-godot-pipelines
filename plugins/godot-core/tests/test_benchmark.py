"""Performance verdicts must survive equal workload and behavior checks."""

import json
from pathlib import Path

import pytest
from godotkit.cli import main


@pytest.fixture
def reports(tmp_path: Path) -> list[str]:
    for name, cost in [("main", 10), ("candidate", 5)]:
        sample = {
            "steps": 100,
            "workload": 88,
            "outcome": "same",
            "metrics": {"tick_ms": cost, "tps": cost},
        }
        data = {
            "scenario": "tower",
            "seed": 21,
            "size": 88,
            "steps": 100,
            "environment": {"host": "desktop"},
            "build": name,
            "samples": [sample] * 3,
        }
        (tmp_path / name).write_text(json.dumps(data))
    return [
        "perf-diff",
        "--project",
        str(tmp_path),
        "--before",
        str(tmp_path / "main"),
        "--after",
        str(tmp_path / "candidate"),
    ]


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ("workload", "invalid_workload"),
        ("outcome", "behavior_changed"),
        ("noise", "inconclusive"),
        ("host", "inconclusive"),
        ("worse", "regressed"),
        ("same", "inconclusive"),
        ("faster", "improved"),
    ],
)
def test_paired_verdict(
    reports: list[str], change: str, reason: str, capsys: pytest.CaptureFixture[str]
) -> None:
    path = Path(reports[-1])
    data = json.loads(path.read_text())
    row = data["samples"][1]
    if change == "workload":
        row["workload"] = 24
    if change == "outcome":
        row["outcome"] = "different"
    if change == "noise":
        row["metrics"]["tick_ms"] = 15
    if change == "host":
        data["environment"]["host"] = "laptop"
    if change in ("same", "worse"):
        for sample in data["samples"]:
            sample["metrics"]["tick_ms"] = 10 if change == "same" else 12
    path.write_text(json.dumps(data))
    assert main(reports) == (0 if reason == "improved" else 1)
    assert json.loads(capsys.readouterr().out)["reason"] == reason


def test_higher_is_better_and_history(
    reports: list[str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main([*reports, "--metric", "tps", "--higher", "--note", "culled rooms"]) == 1
    assert json.loads(capsys.readouterr().out)["reason"] == "regressed"
    assert main(["optimizations", "--project", str(tmp_path), "rooms"]) == 0
    assert json.loads(capsys.readouterr().out)["matches"][0]["note"] == "culled rooms"


def test_no_metric_no_verdict(reports: list[str]) -> None:
    assert main([*reports, "--metric", "missing"]) == 3
