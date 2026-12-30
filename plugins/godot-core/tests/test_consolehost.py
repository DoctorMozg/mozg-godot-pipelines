"""Real .NET host reloads the current build and its project references."""

from __future__ import annotations

import json
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

HOST = Path(__file__).resolve().parents[1] / "data" / "host"


def _build(dotnet: str, project: Path) -> Path:
    subprocess.run([dotnet, "build", str(project), "-c", "Release"], check=True, timeout=120)
    return project.parent / "bin" / "Release" / "net8.0" / f"{project.stem}.dll"


@pytest.mark.live_godot
def test_host_reloads_dependencies_and_recovers_after_failure(tmp_path: Path) -> None:
    dotnet = shutil.which("dotnet")
    if not dotnet:
        pytest.skip("dotnet missing")
    host = _build(dotnet, shutil.copytree(HOST, tmp_path / "host") / "ConsoleHost.csproj")
    core, app = tmp_path / "core", tmp_path / "checks"
    core.mkdir()
    app.mkdir()
    (core / "Core.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup>'
        "<TargetFramework>net8.0</TargetFramework></PropertyGroup></Project>"
    )
    project = app / "Checks.csproj"
    project.write_text(
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType>'
        "<TargetFramework>net8.0</TargetFramework></PropertyGroup>"
        '<ItemGroup><ProjectReference Include="../core/Core.csproj" /></ItemGroup></Project>'
    )
    (app / "Program.cs").write_text("""
using System;
await System.Threading.Tasks.Task.Yield();
if (Console.ReadLine() != null) return 9;
if (!System.IO.File.Exists("Checks.csproj")) return 10;
if (args.Length == 0) throw new InvalidOperationException("missing filter");
Console.Error.WriteLine(args[0]);
Console.WriteLine(Rules.Next());
return Rules.Next();
""")
    with (
        ThreadPoolExecutor(1) as io,
        subprocess.Popen(
            [dotnet, str(host)], text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE
        ) as process,
    ):
        try:
            assert process.stdin is not None
            assert process.stdout is not None
            for value in (1, 8):
                (core / "Rules.cs").write_text(
                    f"public static class Rules {{ static int n = {value}; "
                    "public static int Next() => n++; }"
                )
                dll = _build(dotnet, project)
                for args in ([], ["--suite=focus"], ["--suite=focus"]):
                    request = json.dumps({"target": str(dll), "args": args, "cwd": str(app)})
                    print(request, file=process.stdin, flush=True)
                    result = json.loads(io.submit(process.stdout.readline).result(timeout=20))
                    if args:
                        assert result["code"] == value + 1
                        assert result["output"].splitlines() == [args[0], str(value)]
                    else:
                        assert result["code"] != 0
                        assert "missing filter" in result["output"]
            process.stdin.close()
            assert process.wait(timeout=10) == 0
        finally:
            if process.poll() is None:
                process.kill()


@pytest.mark.live_godot
def test_dev_builds_and_checks_unusual_assembly_name(tmp_path: Path) -> None:
    from godotkit.cli import main

    if not shutil.which("dotnet"):
        pytest.skip("dotnet missing")
    (tmp_path / "Tests.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType>'
        "<AssemblyName>Example</AssemblyName><TargetFramework>net8.0</TargetFramework>"
        "</PropertyGroup></Project>"
    )
    (tmp_path / "Program.cs").write_text(
        'System.Console.WriteLine("ok " + args[0]); System.Console.WriteLine("done");'
    )
    config = {
        "kind": "console",
        "paths": ["**"],
        "check": "^ok focus$",
        "summary": "^done$",
        "filter": "focus",
        "target": "Tests.csproj",
    }
    (tmp_path / "godotkit.dev.json").write_text(json.dumps({"groups": {"one": config}}))
    assert main(["dev", "--host", "--project", str(tmp_path), "--once"]) == 0
