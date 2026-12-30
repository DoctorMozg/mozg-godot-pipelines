"""Adapter integration, using a tiny program in place of dotnet."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from design_rig import CliRunner

ADAPTER = """
import json, sys
from pathlib import Path

request = json.load(sys.stdin)
assert Path(sys.argv[1]).is_file()
mode = request["scenario"]
damage = request["parameters"].get("damage", 0)
for seed in reversed(request["seeds"]):
    if mode == "missing" and not seed:
        continue
    for policy in ["rush", "slow"]:
        if mode == "dropped" and damage == 2 and policy == "slow":
            continue
        win = int(seed % 2 == 0) if damage == 2 else 0
        if mode == "regress" and seed >= 4:
            win = 0 if damage else int(seed % 2 == 0)
        row = dict(seed=seed, policy=policy, completed=mode != "unfinished",
                   metrics=dict(win=win, ticks=seed if mode != "nan" else float("nan")))
        print(json.dumps(row))
        if mode == "duplicate":
            print(json.dumps(row))
if mode == "crash":
    sys.exit(1)
"""


@pytest.fixture
def adapter(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    dll = tmp_path / "adapter.dll"
    dll.touch()
    dotnet = tmp_path / "dotnet"
    dotnet.write_text(f"#!{sys.executable}\n" + ADAPTER)
    dotnet.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    return ["--adapter", str(dll), "--seeds", "4", "--scenario"]


SWEEP = ("--parameter", "damage", "--range", "1:3", "--metric", "win", "--target", "0.5")


def test_parallel_and_serial_agree(run_cli: CliRunner, adapter: list[str], tmp_path: Path) -> None:
    out = tmp_path / "results.jsonl"
    args = ("simulate", *adapter, "game")
    code, report = run_cli(*args, "--jobs", "3", "--out", str(out))
    assert code == 0
    assert report["policies"]["rush"] == {"win": 0, "ticks": 1.5}
    assert report["policies"] == run_cli(*args, "--jobs", "1")[1]["policies"]
    rows = [json.loads(line) for line in out.read_text().splitlines()]
    assert [r["seed"] for r in rows] == [0, 0, 1, 1, 2, 2, 3, 3]
    assert run_cli("compare", "--before", str(out), "--after", str(out), "--metric", "win")[0] == 0


@pytest.mark.parametrize(("scenario", "code"), [("game", 0), ("regress", 1)])
def test_holdout_can_veto_but_never_reselect(
    run_cli: CliRunner, adapter: list[str], tmp_path: Path, scenario: str, code: int
) -> None:
    out = tmp_path / "validation.jsonl"
    status, report = run_cli("sweep", *SWEEP, *adapter, scenario, "--out", str(out))
    assert status == code
    assert report["winner"] == 2
    assert report["improved"] is (code == 0)
    assert {json.loads(line)["seed"] for line in out.read_text().splitlines()} == {4, 5, 6, 7}


@pytest.mark.parametrize("bad", ["missing", "dropped", "unfinished", "duplicate", "nan", "crash"])
def test_no_partial_results(
    run_cli: CliRunner, adapter: list[str], tmp_path: Path, bad: str
) -> None:
    out = tmp_path / "bad.jsonl"
    code, report = run_cli("sweep", *SWEEP, *adapter, bad, "--out", str(out))
    assert code == 3
    assert not report["ok"]
    assert report["detail"]
    assert not out.exists()


def test_no_accidental_model_fallback(run_cli: CliRunner) -> None:
    assert run_cli("simulate", "--scenario", "game")[0] == 3


def test_losing_seeds_and_named_baseline(
    run_cli: CliRunner, adapter: list[str], tmp_path: Path
) -> None:
    base = tmp_path / "design/baselines/main.jsonl"
    code, report = run_cli("simulate", *adapter, "game", "--out", str(base))
    assert code == 0
    assert report["all_policies_lost"] == [0, 1, 2, 3]
    assert report["best_win_rate"] == ["rush", "slow"]
    assert report["wall_ms_per_tick"] > 0
    args = ("compare", "--project", str(tmp_path), "--after", str(base), "--metric", "win")
    assert run_cli(*args, "--baseline", "main")[0] == 0
    assert run_cli(*args, "--baseline", "../other")[0] == 3
