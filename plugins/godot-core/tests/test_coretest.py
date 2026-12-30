"""Core tests without Godot: a fake dotnet on PATH stands in for the SDK."""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from pathlib import Path

import pytest
from godotkit import cli
from godotkit.doctor import Doctor
from godotkit.locate import GodotLocator

Flags = tuple[str, ...]
Json = dict[str, object]
RunCore = Callable[..., tuple[int, Json]]

FAKE_DOTNET = """#!{python}
import json, sys, time
from pathlib import Path
here, args = Path(__file__).parent, sys.argv[1:]
plan = json.loads((here / "plan.json").read_text())
with (here / "calls.jsonl").open("a") as log:
    log.write(json.dumps(args) + "\\n")
if args[0] == "build":
    print(plan.get("compiler", ""))
    sys.exit(plan.get("build", 0))
time.sleep(plan.get("sleep", 0))
print(plan.get("out", ""))
if "--results-directory" in args:
    results = Path(args[args.index("--results-directory") + 1])
    results.mkdir(parents=True, exist_ok=True)
    for index, text in enumerate(plan.get("trx", [])):
        (results / f"run{{index}}.trx").write_text(text)
sys.exit(plan.get("exit", 0))
"""
CONSOLE = ("--kind", "console", "--check", "^ok +", "--summary", "^all passed$")
SDK = ("--kind", "sdk")


def _trx(passed: int, failed: int = 0, skipped: int = 0) -> str:
    ran, outcome = passed + failed, "Failed" if failed else "Completed"
    return (
        '<TestRun xmlns="http://microsoft.com/schemas/VisualStudio/TeamTest/2010">'
        f'<ResultSummary outcome="{outcome}"><Counters total="{ran + skipped}" executed="{ran}" '
        f'passed="{passed}" failed="{failed}"/></ResultSummary></TestRun>'
    )


@pytest.fixture
def bin_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The only PATH folder; with no Godot anywhere, a lookup would end in no_godot."""
    folder = tmp_path / "bin"
    folder.mkdir()
    monkeypatch.setenv("PATH", str(folder))
    monkeypatch.delenv("GODOT_BIN", raising=False)
    return folder


@pytest.fixture
def target(tmp_path: Path) -> Path:
    """A project whose stale report of nine passes must never be counted."""
    project = tmp_path / "core tests" / "Core.Tests.csproj"
    (project.parent / "TestResults").mkdir(parents=True)
    (project.parent / "TestResults" / "old.trx").write_text(_trx(9))
    project.write_text("<Project/>")
    return project


@pytest.fixture
def core(bin_dir: Path, target: Path, capsys: pytest.CaptureFixture[str]) -> RunCore:
    """Runs core-test on the target while the fake dotnet follows the given plan."""

    def run(*flags: str, **plan: object) -> tuple[int, Json]:
        (bin_dir / "plan.json").write_text(json.dumps(plan))
        dotnet = bin_dir / "dotnet"
        dotnet.write_text(FAKE_DOTNET.format(python=sys.executable))
        dotnet.chmod(0o644 if plan.get("absent") else 0o755)
        code = cli.main(["core-test", "--target", str(target), *flags])
        return code, json.loads(capsys.readouterr().out.strip().splitlines()[-1])

    return run


class TestCoreTest:
    def test_sdk_builds_release_then_sums_every_report(self, core: RunCore, bin_dir: Path) -> None:
        code, out = core(*SDK, "--filter", "Name~Wall Hit", trx=[_trx(2), _trx(3)])
        assert (code, out["ok"], out["reason"]) == (0, True, "ok")
        assert (out["checks"], out["failures"]) == (5, 0)
        build, test = map(json.loads, (bin_dir / "calls.jsonl").read_text().splitlines())
        assert [call[0] for call in (build, test) if "Release" in call] == ["build", "test"]
        assert test[test.index("--filter") + 1] == "Name~Wall Hit"

    def test_console_passes_one_filter_argument(self, core: RunCore, bin_dir: Path) -> None:
        text = "ok  wall\nnot ok-ish\nok  roof\nall passed\n\n"
        code, out = core(*CONSOLE, "--filter=--suite=a b; exit 9", out=text)
        assert (code, out["reason"], out["checks"], out["failures"]) == (0, "ok", 2, 0)
        assert (bin_dir / "calls.jsonl").read_text().endswith(' "--suite=a b; exit 9"]\n')

    @pytest.mark.parametrize(
        ("flags", "plan", "reason"),
        [
            (SDK, {"build": 1, "trx": [_trx(1)]}, "build_failed"),
            (SDK, {"exit": 1, "trx": [_trx(2), _trx(1, failed=1)]}, "test_failures"),
            (SDK, {"trx": [_trx(0)]}, "zero_checks"),
            (SDK, {"trx": [_trx(3).replace('executed="3"', 'executed="0"')]}, "missing_report"),
            (SDK, {"trx": [_trx(0, skipped=3)]}, "zero_checks"),
            (SDK, {}, "missing_report"),
            (SDK, {"trx": [_trx(2), "<TestRun>"]}, "missing_report"),
            (SDK, {"exit": 1, "trx": [_trx(2)]}, "exit_code"),
            (CONSOLE, {"out": "all passed"}, "zero_checks"),
            (CONSOLE, {"out": "ok  wall\nall passed\nlate crash"}, "missing_summary"),
            (CONSOLE, {"exit": 1, "out": "ok  wall\nall passed"}, "exit_code"),
            ((*SDK, "--timeout", "1"), {"sleep": 20, "trx": [_trx(1)]}, "timeout"),
        ],
    )
    def test_reason(self, core: RunCore, flags: Flags, plan: Json, reason: str) -> None:
        code, out = core(*flags, **plan)
        assert (code, out["ok"], out["reason"]) == (1, False, reason)
        assert out["failures"] == (1 if reason == "test_failures" else 0)

    @pytest.mark.parametrize(
        "flags",
        [
            (*SDK, "--timeout", "0"),
            ("--kind", "console"),
            (*CONSOLE, "--check", "["),
            (*CONSOLE, "--summary", " "),
            (*SDK, "--target", "/nowhere/Core.csproj"),
        ],
    )
    def test_bad_input_runs_nothing(self, core: RunCore, bin_dir: Path, flags: Flags) -> None:
        assert core(*flags)[0] == 3
        assert not (bin_dir / "calls.jsonl").exists()

    def test_missing_dotnet_is_a_setup_error(self, core: RunCore) -> None:
        code, out = core(*SDK, absent=True)
        assert (code, out["reason"]) == (2, "no_dotnet")


@pytest.mark.parametrize("found", ["/usr/bin/dotnet", None])
def test_doctor_reports_optional_dotnet(tmp_path: Path, found: str | None) -> None:
    which = {"dotnet": found}.get
    report = Doctor({}, GodotLocator({}, which=which), which=which).report(tmp_path)
    assert report["tools"]["dotnet"] == found
    assert any(note.startswith("dotnet missing") for note in report["notes"]) is (found is None)


def test_timing_separates_build_and_execution(core: RunCore) -> None:
    _, result = core(*SDK, trx=[_trx(1)])
    assert isinstance(result["build_ms"], float)
    assert isinstance(result["test_ms"], float)
    assert result["diagnostics"] == []


def test_compiler_error_survives_truncated_output(core: RunCore) -> None:
    problem = "/tmp/Core Test/Sim.cs(31,9): error CS0103: Bad name [Core.csproj]"
    _, result = core(*SDK, build=1, compiler="\n".join([problem, problem, *["noise"] * 30]))
    assert result["test_ms"] is None
    assert result["diagnostics"] == [
        {
            "path": "/tmp/Core Test/Sim.cs",
            "line": 31,
            "column": 9,
            "severity": "error",
            "code": "CS0103",
            "message": "Bad name",
        }
    ]


def test_msbuild_target_path_does_not_leak_into_error_message(core: RunCore) -> None:
    problem = "/Core.cs(4,1): error CS0103: Missing [/Core.csproj]/bin/Release/Core.dll"
    _, result = core(*SDK, build=1, compiler=problem)
    assert isinstance(result["diagnostics"], list)
    assert result["diagnostics"][0]["message"] == "Missing"
