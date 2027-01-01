import json
from pathlib import Path
from typing import TypedDict, cast

import pytest
from godotkit.cli import main
from godotkit.report_summary import Group


class Result(TypedDict):
    id: str
    groups: list[Group]
    markdown: str


def test_priority_regroup_and_recurrence(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "project.godot").touch()

    def report(action: str, *args: str) -> Result:
        assert main(["report", action, "--project", str(tmp_path), *args]) == 0
        return cast(Result, json.loads(capsys.readouterr().out))

    first = report("add", "--project-id", "game", "locked", "--build", "A")["id"]
    other = report("add", "locked", "--build", "A")["id"]
    report("note", first, "door", "--impact", "blocker")
    assert report("summary")["groups"][0]["ids"] == [first]
    report("status", first, "verified", "--reason", "checked in build A")
    later = report("add", "locked", "--build", "B", "--session", "trial")["id"]
    report("group", later, first, "--reason", "same confirmed door")
    result = report("summary")
    assert result["groups"][0]["ids"] == [first, later]
    assert result["groups"][0]["recurrence"] is True
    assert result["groups"][0]["status"] == "inbox"
    assert result["groups"][0]["known_sessions"] == 1
    assert "Exposure unknown" in result["markdown"]
    assert report("summary", "--build", "B")["groups"][0]["ids"] == [later]
    report("split", later, "--reason", "separate cause")
    assert len(report("summary")["groups"]) == 3
    assert other in report("summary")["markdown"]
    report("group", later, first, "--reason", "recheck together")
    report("split", first, "--reason", "different trigger")
    result = report("summary")
    assert len(result["groups"]) == 3
    assert result["groups"][0]["ids"] == [first]
    assert result["groups"][0]["status"] == "inbox"
    assert len(report("summary", "--status", "verified")["groups"]) == 0
