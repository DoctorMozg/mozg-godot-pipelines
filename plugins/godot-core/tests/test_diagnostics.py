"""Optional .NET tools cannot silently reuse stale captures."""

import csv
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from godotkit.cli import main

HEADER = "Timestamp,Provider,Counter Name,Counter Type,Mean/Increment\n"


@pytest.mark.parametrize("tool", ["trace", "counters"])
def test_capture_only_accepts_fresh_nonempty_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    dest = tmp_path / ("out.csv" if tool == "counters" else "out.nettrace")
    args = ["diagnostics", tool, "--pid", "42", "--seconds", "1", "--out", str(dest)]
    assert main(args) == 2
    command = tmp_path / f"dotnet-{tool}"
    command.write_text(f"#!{sys.executable}\n")
    command.chmod(0o755)
    assert main(args) == 1
    sample = HEADER + "12:00,System.Runtime,CPU,Metric,0\n" if tool == "counters" else "sample"
    command.write_text(
        f"#!{sys.executable}\nimport sys,pathlib\n"
        "assert sys.argv[sys.argv.index('--process-id')+1]=='42'\n"
        "assert sys.argv[sys.argv.index('--duration')+1]=='00:00:00:01'\n"
        f"pathlib.Path(sys.argv[sys.argv.index('--output')+1]).write_text({sample!r})\n"
    )
    assert main(args) == 0
    assert main(args) == 3
    assert dest.read_text() == sample


def test_game_meter_needs_a_sample(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    dest = tmp_path / "game.csv"
    command = tmp_path / "dotnet-counters"
    args = ["diagnostics", "counters", "--pid", "42", "--seconds", "60", "--out", str(dest)]
    command.write_text(
        f"#!{sys.executable}\nimport sys,pathlib\n"
        "provider=sys.argv[sys.argv.index('--counters')+1]\n"
        "row='12:00,Crowd,active,Metric,12\\n' if provider=='Crowd' else ''\n"
        f"pathlib.Path(sys.argv[sys.argv.index('--output')+1]).write_text({HEADER!r}+row)\n"
    )
    command.chmod(0o755)
    assert main(args) == 1
    assert not dest.exists()
    assert main([*args, "--provider", "Crowd"]) == 0
    assert "Crowd,active,Metric,12" in dest.read_text()


@pytest.mark.live_godot
def test_live_managed_diagnostics(tmp_path: Path) -> None:
    for tool in ("dotnet", "dotnet-counters", "dotnet-trace"):
        if not shutil.which(tool):
            pytest.skip(f"{tool} missing")
    game = tmp_path / "Outpost"
    assert main(["new-core", str(game)]) == 0
    runner = game / "tests"
    (runner / "Program.cs").write_text(
        "using Outpost;\n"
        "var b = Battle.Start(1);\n"
        'Console.WriteLine("ready");\n'
        "var stop = Task.Run(() => Console.ReadLine());\n"
        "while (!stop.IsCompleted) {\n"
        '    var action = b.Tick == 0 ? "approach" : b.Charge > 0 ? "fire" : "reload";\n'
        "    b = b.Over ? Battle.Start(1) : b.Step(action);\n"
        "    Thread.Sleep(1);\n"
        "}\n"
    )
    subprocess.run(["dotnet", "build", "-c", "Release"], cwd=runner, check=True, timeout=90)
    with subprocess.Popen(
        ["dotnet", "bin/Release/net8.0/Checks.dll"],
        cwd=runner,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as proc:
        assert proc.stdout is not None
        assert proc.stdout.readline().strip() == "ready"
        flags = ["--pid", str(proc.pid), "--seconds", "5"]
        counters, trace = tmp_path / "c.csv", tmp_path / "t.nettrace"
        assert main(["diagnostics", "counters", *flags, "--out", str(counters)]) == 0
        with counters.open() as source:
            assert any(row["Provider"] == "System.Runtime" for row in csv.DictReader(source))
        assert main(["diagnostics", "trace", *flags, "--out", str(trace)]) == 0
        with trace.open("rb") as stream:
            assert stream.read(8) == b"Nettrace"
