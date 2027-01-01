"""Check both hosts can resolve the optimizer agents with separate tool scopes."""

from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("skill", ["godot-optimize", "godot-render-optimize", "godot-sim-optimize"])
@pytest.mark.parametrize(
    ("agent", "permissions"),
    [("engine-usage", {"Read", "Glob", "Grep"}), ("engine-releases", {"WebSearch", "WebFetch"})],
)
def test_optimizer_agent_bindings(skill: str, agent: str, permissions: set[str]) -> None:
    instructions = (PLUGIN / "skills" / skill / "SKILL.md").read_text()
    assert f"godot-core:{agent}" in instructions
    assert f"<plugin>/agents/{agent}.md" in instructions
    brief = (PLUGIN / "agents" / f"{agent}.md").read_text()
    metadata = dict(line.split(": ", 1) for line in brief.split("---", 2)[1].splitlines() if line)
    assert metadata["name"] == agent
    assert set(metadata["tools"].split(", ")) == permissions
    assert metadata["omitClaudeMd"] == "true"
