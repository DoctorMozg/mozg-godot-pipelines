import json
from pathlib import Path

import pytest
from godotkit.cli import main


def test_annotation_after_capture(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "project.godot").touch()

    def report(action: str, *args: str) -> int:
        return main(["report", action, "--project", str(tmp_path), *args])

    assert report("add", "--project-id", "game", "locked") == 0
    report_id = json.loads(capsys.readouterr().out)["id"]
    assert report("note", report_id, "still locked", "--attach", str(tmp_path / "none.png")) == 0
    capsys.readouterr()
    assert report("list") == 0
    result = json.loads(capsys.readouterr().out)
    assert result["reports"][0]["text"] == "locked"
    assert result["events"][0]["text"] == "still locked"
    assert result["events"][0]["attachment_state"] == "unavailable"
