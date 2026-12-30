"""Development selectors execute the mapped groups with a fresh build per batch."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest
from godotkit.cli import main


@pytest.fixture
def managed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    groups = {}
    (tmp_path / "Tests.csproj").touch()
    for name in ("combat", "store"):
        groups[name] = {
            "kind": "console",
            "target": "Tests.csproj",
            "check": "^ok ",
            "summary": "^pass$",
            "paths": [f"src/{name}/**", "shared/*.cs"],
            "filter": name,
        }
    (tmp_path / "godotkit.dev.json").write_text(json.dumps({"groups": groups}))
    tool = tmp_path / "dotnet"
    tool.write_text(f"""#!{sys.executable}
import sys
from pathlib import Path
with open('calls','a') as f:
    print(sys.argv[1],sys.argv[-1],file=f)
if sys.argv[1]=='run':
    print('ok '+sys.argv[-1])
    if not Path('bad-'+sys.argv[-1]).exists(): print('pass')
""")
    tool.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    return tmp_path


def test_one_build_and_sticky_failures(managed: Path) -> None:
    args = ["test", "--project", str(managed)]
    (managed / "bad-store").touch()
    assert main([*args, "--affected", "--changed", "shared/helper.cs"]) == 1
    calls = managed / "calls"
    assert calls.read_text().splitlines() == ["build Release", "run combat", "run store"]
    assert main([*args, "--group", "combat"]) == 0
    assert main([*args, "--failed"]) == 1
    assert calls.read_text().endswith("run store\n")
    (managed / "bad-store").unlink()
    assert main([*args, "--failed"]) == 0
    assert main([*args, "--failed"]) != 0


@pytest.mark.parametrize("path", ["outside.cs", "shared/Core.props", "src/combat/X.csproj"])
def test_unknown_and_project_inputs_run_all(
    managed: Path, capsys: pytest.CaptureFixture[str], path: str
) -> None:
    assert main(["test", "--project", str(managed), "--affected", "--changed", path, "--list"]) == 0
    assert json.loads(capsys.readouterr().out)["groups"] == ["combat", "store"]
    assert not (managed / "calls").exists()


def test_nested_change_and_full_gate(managed: Path) -> None:
    args = ["test", "--project", str(managed)]
    assert main([*args, "--affected", "--changed", "src/store/items/Pick.cs"]) == 0
    calls = managed / "calls"
    assert calls.read_text().splitlines() == ["build Release", "run store"]
    assert main([*args, "--full"]) == 0
    assert "run --no-launch-profile" in calls.read_text()
    assert main([*args, "--group", "missing"]) == 3


def test_catalog_keeps_failure_after_repair(
    managed: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    args = ["dev", "--project", str(managed), "--once", "--group", "store"]
    bad = managed / "bad-store"
    bad.touch()
    assert main(args) == 1
    bad.unlink()
    assert main(args) == 0
    capsys.readouterr()
    assert main(["regressions", "missing_summary", "--project", str(managed)]) == 0
    [row] = json.loads(capsys.readouterr().out)["matches"]
    assert row["name"] == "store"
    assert row["reason"] == "missing_summary"


def test_watch_notices_changes_during_build(managed: Path) -> None:
    from godotkit.session import Watch

    (managed / "obj").mkdir()
    (managed / "obj/build.cs").touch()
    source = managed / "src/store/Item.cs"
    source.parent.mkdir(parents=True)
    watch = Watch(managed)
    (managed / "obj/build.cs").write_text("ignore")
    assert watch.poll() == []
    source.write_text("edit")
    assert watch.poll() == ["src/store/Item.cs"]
    source.unlink()
    assert watch.poll() == ["src/store/Item.cs"]


def test_competing_batch_is_refused_and_releases_after_exit(managed: Path) -> None:
    from godotkit.session import exclusive

    args = ["test", "--project", str(managed), "--group", "store"]
    with exclusive(managed):
        assert main(args) == 3
        assert not (managed / "calls").exists()
    assert main(args) == 0


@pytest.mark.parametrize(
    ("line", "expected"),
    [("7 checks, 1 failures", 1), ("0 checks, 0 failures", 1), ("3 checks, 0 failures", 0)],
)
def test_scene_counts_require_real_success(
    managed: Path, monkeypatch: pytest.MonkeyPatch, line: str, expected: int
) -> None:
    (managed / "project.godot").touch()
    (managed / "fight.tscn").touch()
    group = {
        "kind": "scene",
        "scene": "res://fight.tscn",
        "paths": ["**"],
        "target": "Tests.csproj",
        "summary": r"(?P<checks>\d+) checks, (?P<failures>\d+) failures",
    }
    (managed / "godotkit.dev.json").write_text(json.dumps({"groups": {"scene": group}}))
    engine = managed / "godot"
    engine.write_text(
        f"#!{sys.executable}\nimport sys\n"
        f"print('4.7.2.stable.mono' if '--version' in sys.argv else {line!r})"
    )
    engine.chmod(0o755)
    monkeypatch.setenv("GODOT_BIN", str(engine))
    monkeypatch.setenv("PATH", str(managed) + os.pathsep + os.defpath)
    assert main(["test", "--full", "--project", str(managed)]) == expected


def test_full_does_not_repeat_identical_suites(managed: Path) -> None:
    assert main(["test", "--project", str(managed), "--full"]) == 0
    assert (managed / "calls").read_text().splitlines() == [
        "build Release",
        "run --no-launch-profile",
    ]


def test_moving_a_source_selects_both_groups(
    managed: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import subprocess

    monkeypatch.setenv("PATH", os.defpath)
    old = managed / "src/combat/Unit.cs"
    old.parent.mkdir(parents=True)
    old.write_text("class Unit {}")
    (managed / "src/store").mkdir()
    for args in (
        ["init", "-q"],
        ["add", "."],
        ["-c", "user.name=test", "-c", "user.email=test@example.org", "commit", "-qm", "Initial"],
        ["mv", "src/combat/Unit.cs", "src/store/Unit.cs"],
    ):
        subprocess.run(["git", *args], cwd=managed, check=True)
    assert main(["test", "--project", str(managed), "--affected", "--list"]) == 0
    assert json.loads(capsys.readouterr().out)["groups"] == ["combat", "store"]


def test_failure_is_kept_when_another_group_cannot_start(
    managed: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from godotkit.managed import Batch
    from godotkit.profiles import Group

    def failure(self: Batch, group: Group) -> dict[str, object]:
        if group.name == "store":
            raise ValueError("console host exited without a verdict")
        return {"ok": False, "reason": "timeout", "name": group.name}

    monkeypatch.setattr(Batch, "run", failure)
    args = ["test", "--project", str(managed)]
    assert main([*args, "--affected", "--changed", "shared/shared.cs"]) == 1
    capsys.readouterr()
    assert main([*args, "--failed", "--list"]) == 0
    assert json.loads(capsys.readouterr().out)["groups"] == ["combat", "store"]
