"""Scaffold a standalone simulation and check the engine boundary using MSBuild."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
from pathlib import Path

from godotkit.output import EXIT_FAILED, EXIT_OK, EXIT_REFUSED, emit

STARTER = Path(__file__).resolve().parents[2] / "data/starter"


def new_core(args: argparse.Namespace) -> int:
    try:
        target = args.directory.resolve()
        shutil.copytree(STARTER, target)
        (target / ".gitignore").write_text("bin/\nobj/\n.godotkit/\nTestResults/\n")
    except OSError as error:
        emit({"cmd": "new-core", "ok": False, "detail": str(error)})
        return EXIT_REFUSED
    emit({"cmd": "new-core", "ok": True, "project": str(target)})
    return EXIT_OK


def _engine_references(target: Path) -> list[str]:
    if target.suffix != ".csproj" or not target.is_file():
        raise ValueError(f"expected a core .csproj, got {target}")
    # Use evaluated references, including linked code and transitive project dependencies.
    result = subprocess.run(
        [
            "dotnet",
            "build",
            str(target),
            "-c",
            "Release",
            "-t:Build",
            "-getItem:ReferencePath",
            "-getProperty:TargetPath",
        ],
        cwd=target.parent,
        capture_output=True,
        timeout=300,
        text=True,
        check=False,
    )
    if result.returncode:
        raise ValueError(f"core build failed: {result.stdout[-800:]} {result.stderr[-800:]}")
    data = json.loads(result.stdout)
    references = data["Items"]["ReferencePath"]
    if not references:
        raise ValueError(f"no resolved references for {target}")
    names = {Path(item["Identity"]).name for item in references}
    return sorted(name for name in names if name.lower().startswith(("godotsharp", "godot.")))


def check_core(args: argparse.Namespace) -> int:
    try:
        found = _engine_references(args.core.resolve())
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as error:
        emit({"cmd": "arch", "ok": False, "detail": str(error)})
        return EXIT_REFUSED
    emit({"cmd": "arch", "ok": not found, "core": str(args.core), "references": found})
    return EXIT_FAILED if found else EXIT_OK
