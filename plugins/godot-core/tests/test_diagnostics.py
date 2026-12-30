"""Optional .NET tools cannot silently reuse stale captures."""

import sys
from pathlib import Path

import pytest
from godotkit.cli import main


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
    command.write_text(
        f"#!{sys.executable}\nimport sys,pathlib\n"
        "assert sys.argv[sys.argv.index('--process-id')+1]=='42'\n"
        "pathlib.Path(sys.argv[sys.argv.index('--output')+1]).write_text('sample')\n"
    )
    assert main(args) == 0
    assert main(args) == 3
    assert dest.read_text() == "sample"
