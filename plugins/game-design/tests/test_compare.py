from __future__ import annotations

import json
from pathlib import Path
from typing import Protocol

import pytest
from design_rig import CliResult, CliRunner


class CompareRunner(Protocol):
    def __call__(self, before: str, after: str, tolerance: str = "0") -> CliResult: ...


@pytest.fixture
def compare(tmp_path: Path, run_cli: CliRunner) -> CompareRunner:
    def run(before: str, after: str, tolerance: str = "0") -> CliResult:
        before_path, after_path = tmp_path / "before.jsonl", tmp_path / "after.jsonl"
        before_path.write_text(before, encoding="utf-8")
        after_path.write_text(after, encoding="utf-8")
        return run_cli(
            "compare",
            "--before",
            str(before_path),
            "--after",
            str(after_path),
            "--metric",
            "win",
            "--tolerance",
            tolerance,
        )

    return run


def row(seed: int, win: int | None, policy: str = "heavy", *, completed: bool = True) -> str:
    metrics = {} if win is None else {"win": win}
    return json.dumps(dict(seed=seed, policy=policy, completed=completed, metrics=metrics)) + "\n"


def test_reports_policies_and_counts_completed_losses(compare: CompareRunner) -> None:
    before = row(1, 0) + row(2, 1) + row(3, None) + row(1, 1, "light")
    after = row(1, 1, "light") + row(2, 1) + row(3, None) + row(1, 1)
    code, report = compare(before, after, "1")
    assert code == 0
    heavy = report["policies"]["heavy"]
    assert heavy["entrants"] == {"before": 2, "after": 2}
    assert heavy["means"] == {"before": 0.5, "after": 1.0}
    assert heavy["median_paired_delta"] == 0.5
    assert report["policies"]["light"]["median_paired_delta"] == 0


def test_finds_equal_size_entry_swaps_and_individual_drift(compare: CompareRunner) -> None:
    code, report = compare(
        row(1, 0) + row(2, None) + row(3, 0) + row(4, 1),
        row(1, None) + row(2, 1) + row(3, 1) + row(4, 0),
    )
    assert code == 1
    heavy = report["policies"]["heavy"]
    assert heavy["median_paired_delta"] == 0
    assert heavy["entrants"] == {"before": 3, "after": 3}
    findings = heavy["findings"]
    assert findings["entry_mismatch"]["examples"] == [
        {"seed": 1, "before": 0, "after": None},
        {"seed": 2, "before": None, "after": 1},
    ]
    assert findings["drift"]["count"] == 2


def test_reports_unpaired_incomplete_and_no_usable_pairs(compare: CompareRunner) -> None:
    code, report = compare(row(1, 1) + row(2, 1, completed=False), row(2, 1) + row(3, 0))
    assert code == 1
    heavy = report["policies"]["heavy"]
    assert set(heavy["findings"]) == {"unpaired", "incomplete", "no_pairs"}
    assert heavy["findings"]["unpaired"]["count"] == 2
    assert heavy["median_paired_delta"] is None


@pytest.mark.parametrize(
    ("before", "tolerance"),
    [
        ("", "0"),
        ("{", "0"),
        (row(1, 1) * 2, "0"),
        (row(1, 1, " "), "0"),
        (row(1, 1).replace('"seed": 1', '"seed": true'), "0"),
        (row(1, 1).replace('"completed": true', '"completed": 1'), "0"),
        (row(1, 1).replace('"win": 1', '"win": true'), "0"),
        (row(1, 1).replace('"win": 1', '"win": 1e400'), "0"),
        (row(1, 1).replace('"win": 1', '"win": 1, "other": NaN'), "0"),
        (row(1, 1), "-1"),
        (row(1, 1), "NaN"),
        (row(1, 1), "invalid"),
    ],
)
def test_refuses_invalid_input(compare: CompareRunner, before: str, tolerance: str) -> None:
    code, report = compare(before, row(1, 1), tolerance)
    assert code == 3
    assert report["reason"] == "refused"


@pytest.mark.parametrize(("limit", "status"), [("3", 0), ("2", 1)])
def test_tolerance_bounds_each_seed(compare: CompareRunner, limit: str, status: int) -> None:
    code, report = compare(row(1, 2) + row(2, 4), row(1, 3) + row(2, 7), limit)
    assert code == status
    assert report["policies"]["heavy"]["median_paired_delta"] == 2
