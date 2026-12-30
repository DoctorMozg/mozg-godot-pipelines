"""Game review routing and evidence acceptance."""

import json
from pathlib import Path

import pytest
from studiokit.cli import main


@pytest.fixture
def evidence(repo: Path) -> Path:
    report = repo.parent / "report.json"
    finding = {
        "file": "scripts/hud.gd",
        "line": 1,
        "impact": "No visible orders after restart",
        "reproduce": "Issue an order then reload",
        "evidence": "No orders in the HUD",
        "confidence": "confirmed",
        "fix": "Refresh on load",
        "test": "Replay a saved order",
        "kind": "correctness",
        "severity": "high",
    }
    report.write_text(json.dumps({"gameplay": [finding]}))
    return report


def test_map_includes_untracked_code_and_deep_review(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (repo / "Save.cs").write_text("class Save {}")
    args = ["review", "--project", str(repo)]
    assert main(args) == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["paths"] == ["Save.cs"]
    assert {"godot-csharp", "simulation", "gamedev-test"} <= set(plan["reviewers"])
    assert main([*args, "--deep"]) == 0
    assert len(json.loads(capsys.readouterr().out)["reviewers"]) == 7


def test_report_cannot_silently_omit_a_specialist(repo: Path, evidence: Path) -> None:
    args = ["review", "--project", str(repo), "--report", str(evidence), "--focus"]
    assert main([*args, "gameplay"]) == 1
    assert main([*args, "gameplay,balance"]) == 3
    assert main([*args, "imaginary"]) == 3


@pytest.mark.parametrize(
    "bad",
    [
        {"line": 99},
        {"file": "../report.json"},
        {"test": " "},
        {"kind": "performance"},
        {"confidence": "likely"},
    ],
)
def test_refuse_unsupported_claims(repo: Path, evidence: Path, bad: dict[str, object]) -> None:
    data = json.loads(evidence.read_text())
    data["gameplay"][0].update(bad)
    evidence.write_text(json.dumps(data))
    assert (
        main(["review", "--project", str(repo), "--report", str(evidence), "--focus", "gameplay"])
        == 3
    )


def test_hypothesis_does_not_block(
    repo: Path, evidence: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data = json.loads(evidence.read_text())
    data["gameplay"][0].update(kind="performance", confidence="hypothesis")
    evidence.write_text(json.dumps(data))
    assert (
        main(["review", "--project", str(repo), "--report", str(evidence), "--focus", "gameplay"])
        == 0
    )
    assert len(json.loads(capsys.readouterr().out)["hypotheses"]) == 1


def test_every_role_can_be_dispatched(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["review", "--project", str(repo), "--deep"]) == 0
    plugin = Path(__file__).resolve().parents[1]
    for name in json.loads(capsys.readouterr().out)["reviewers"]:
        agent = plugin / "agents" / f"{name}-reviewer.md"
        assert f"name: {name}-reviewer\n" in agent.read_text()
        assert "tools: Read, Grep, Glob\n" in agent.read_text()


def test_performance_focus_covers_cpu_engine_and_rendering(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["review", "--project", str(repo), "--focus", "simulation,performance"]) == 0
    assert json.loads(capsys.readouterr().out)["reviewers"] == [
        "godot-csharp",
        "rendering",
        "simulation",
    ]


def test_duplicate_reviews_cannot_override_findings(repo: Path, evidence: Path) -> None:
    evidence.write_text(evidence.read_text()[:-1] + ', "gameplay":[]}')
    assert (
        main(["review", "--project", str(repo), "--focus", "gameplay", "--report", str(evidence)])
        == 3
    )
