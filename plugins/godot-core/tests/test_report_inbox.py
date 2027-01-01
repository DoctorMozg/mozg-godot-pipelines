import json
from pathlib import Path
from typing import TypedDict

import pytest
from godotkit.cli import main


class Result(TypedDict):
    imported: int
    duplicate: int
    reports: list[object]
    rejected: list[object]


def test_offline_and_import(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    project = tmp_path / "project"
    project.mkdir()
    (project / "project.godot").touch()
    spool = tmp_path / "spool"
    spool.mkdir()

    def run(*args: str) -> tuple[int, Result]:
        code = main(["report", args[0], "--project", str(project), *args[1:]])
        return code, json.loads(capsys.readouterr().out)

    assert run("add", "--project-id", "game", "blocked")[0] == 0
    assert run("add", "blocked")[0] == 0
    raw = {
        "version": 1,
        "id": "mark",
        "project_id": "game",
        "source": "game",
        "marker": True,
        "captured_at": "2027-01-01T00:00:00Z",
    }
    (spool / "mark.json").write_text(json.dumps(raw))
    (spool / "temp.tmp").write_text("{")
    assert run("import", "--project-id", "game", str(spool))[1]["imported"] == 1
    assert run("import", "--project-id", "game", str(spool))[1]["duplicate"] == 1
    assert len(run("list")[1]["reports"]) == 3
    (spool / "mark.json").write_text(json.dumps({**raw, "text": "conflicting"}))
    (spool / "bad.json").write_text("{")
    assert len(run("import", "--project-id", "game", str(spool))[1]["rejected"]) == 2
    assert run("import", "--project-id", "other", str(spool))[0] == 3
    assert len(run("list")[1]["reports"]) == 3
