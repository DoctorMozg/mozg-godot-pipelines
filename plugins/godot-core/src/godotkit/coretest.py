"""Builds and runs a C# test project with dotnet alone; success needs counted passing checks."""

from __future__ import annotations

import argparse
import logging
import math
import os
import re
import shutil
import signal
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TypedDict

from godotkit.consolehost import ConsoleHost
from godotkit.output import EXIT_FAILED, EXIT_OK, EXIT_REFUSED, EXIT_SETUP, MAX_ISSUES_SHOWN, emit

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class CoreRequest:
    target: Path
    filter: str | None
    # Check and summary patterns of a console runner; None for an SDK test project.
    console: tuple[re.Pattern[str], re.Pattern[str]] | None
    timeout_s: float


class Diagnostic(TypedDict):
    path: str
    line: int
    column: int
    severity: str
    code: str
    message: str


COMPILER = re.compile(
    r"^(.+?)\((\d+),(\d+)(?:,\d+,\d+)?\): (error|warning) (\w+): (.*?)"
    r"(?: \[.*\.csproj\](?:.*\.dll)?)?$"
)


@dataclass(frozen=True)
class Build:
    target: Path
    configuration: str
    code: int | None
    output: str
    duration_ms: float

    @property
    def diagnostics(self) -> list[Diagnostic]:
        issues: list[Diagnostic] = []
        for line in dict.fromkeys(self.output.splitlines()):
            match = COMPILER.match(line.strip())
            if match:
                path, row, col, level, code, text = match.groups()
                issues.append(
                    Diagnostic(
                        path=path,
                        line=int(row),
                        column=int(col),
                        severity=level,
                        code=code,
                        message=text,
                    )
                )
                if len(issues) >= MAX_ISSUES_SHOWN:
                    break
        return issues


@dataclass(frozen=True)
class CoreResult:
    build: Build
    test_ms: float | None
    reason: str
    checks: int = 0
    failures: int = 0
    exit_code: int | None = None
    output: str = ""


@dataclass(frozen=True)
class Evidence:
    checks: int = 0
    failures: int = 0
    failed: bool = False
    missing: str | None = None


def add_core_parser(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    core = commands.add_parser("core-test", help="build and run C# tests with dotnet, no Godot")
    core.add_argument("--target", type=Path, required=True, help="the .csproj to build and run")
    core.add_argument("--kind", choices=("sdk", "console"), required=True)
    core.add_argument("--filter", help="dotnet test filter, or one argument for the console app")
    core.add_argument("--check", help="console: regex of a line that reports one passing check")
    core.add_argument("--summary", help="console: regex the last nonblank line must match")
    core.add_argument("--timeout", type=float, default=300.0, help="seconds for build and tests")


def core_test(args: argparse.Namespace) -> int:
    try:
        request = _request(args)
    except ValueError as error:
        emit({"cmd": "core-test", "ok": False, "reason": "refused", "detail": str(error)})
        return EXIT_REFUSED
    dotnet = shutil.which("dotnet")
    if dotnet is None:
        emit({"cmd": "core-test", "ok": False, "reason": "no_dotnet", "detail": "not on PATH"})
        return EXIT_SETUP
    result = CoreRunner(dotnet, request).run()
    emit({"cmd": "core-test", "target": str(request.target), **core_report(result)})
    return EXIT_OK if result.reason == "ok" else EXIT_FAILED


def core_report(result: CoreResult) -> dict[str, object]:
    ok = result.reason == "ok"
    return {
        "ok": ok,
        "reason": result.reason,
        "checks": result.checks,
        "failures": result.failures,
        "exit_code": result.exit_code,
        "build_ms": result.build.duration_ms,
        "test_ms": result.test_ms,
        "diagnostics": result.build.diagnostics,
        "output_tail": [] if ok else result.output.splitlines()[-MAX_ISSUES_SHOWN:],
    }


def _request(args: argparse.Namespace) -> CoreRequest:
    target: Path = args.target.resolve()
    if target.suffix != ".csproj" or not target.is_file():
        raise ValueError(f"--target is not an existing .csproj file: {target}")
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        raise ValueError(f"--timeout must be positive, got {args.timeout}")
    if args.filter is not None and not args.filter.strip():
        raise ValueError("--filter is blank: leave it out to run every test")
    console = None
    if args.kind == "console":
        console = (_pattern("--check", args.check), _pattern("--summary", args.summary))
    elif args.check is not None or args.summary is not None:
        raise ValueError("--check and --summary need --kind console")
    return CoreRequest(target, args.filter, console, args.timeout)


def _pattern(flag: str, text: str | None) -> re.Pattern[str]:
    if text is None or not text.strip():
        raise ValueError(f"--kind console needs a nonblank {flag}")
    try:
        pattern = re.compile(text)
    except re.error as error:
        raise ValueError(f"{flag} is not a valid regex: {text!r}: {error}") from error
    if pattern.search(""):
        raise ValueError(f"{flag} matches an empty line, so it proves nothing: {text!r}")
    return pattern


class CoreRunner:
    def __init__(self, dotnet: str, request: CoreRequest, host: ConsoleHost | None = None) -> None:
        self._host = host if request.console and host and host.process.poll() is None else None
        self._dotnet = dotnet
        self._request = request
        self._deadline = time.monotonic() + request.timeout_s

    def build(self, *, debug: bool = False) -> Build:
        config = "Debug" if debug else "Release"
        target = self._request.target
        start = time.monotonic()
        args = ["build", str(target), "-c", config]
        if self._host:
            # Without an explicit target, MSBuild only evaluates the property, skipping compilation.
            args.extend(["-t:Build", "-getProperty:TargetPath"])
        code, output = self._dotnet_run(args)
        return Build(target, config, code, output, _elapsed(start))

    def run(self, build: Build | None = None) -> CoreResult:
        build = build or self.build()
        if build.target != self._request.target or build.configuration != "Release":
            raise ValueError(f"wrong build for {self._request.target}: {build.target}")
        if build.code != 0:
            reason = "timeout" if build.code is None else "build_failed"
            return CoreResult(build, None, reason, exit_code=build.code, output=build.output)
        start = time.monotonic()
        target = str(build.target)
        # A new folder per run, so a report left by an earlier run is never counted.
        with tempfile.TemporaryDirectory(prefix="godotkit-trx-") as folder:
            if self._host:
                dll = Path(build.output.strip().splitlines()[-1] if build.output.strip() else "")
                if not dll.is_absolute() or dll.suffix != ".dll" or not dll.is_file():
                    raise ValueError(f"build returned no assembly path for {target}")
                code, output = self._host.run(
                    dll,
                    build.target,
                    self._request.filter,
                    max(0, self._deadline - time.monotonic()),
                )
            else:
                code, output = self._dotnet_run(self._test_args(target, folder))
            if self._request.console is None:
                evidence = _read_reports(Path(folder))
            else:
                evidence = _read_console(output, *self._request.console)
        return CoreResult(
            build,
            _elapsed(start),
            _reason(code, evidence),
            evidence.checks,
            evidence.failures,
            code,
            output,
        )

    def _test_args(self, target: str, folder: str) -> list[str]:
        text = self._request.filter
        if self._request.console is None:
            args = ["test", target, "-c", "Release", "--no-build"]
            args += ["--logger", "trx", "--results-directory", folder]
            return args if text is None else [*args, "--filter", text]
        args = ["run", "--project", target, "-c", "Release", "--no-build", "--no-launch-profile"]
        return args if text is None else [*args, "--", text]

    def _dotnet_run(self, args: Sequence[str]) -> tuple[int | None, str]:
        """Exit code and output; the code is None when the shared deadline passed."""
        log.info("running dotnet %s", " ".join(args))
        # A file, not a pipe: build servers outlive dotnet and would hold a pipe open.
        with tempfile.TemporaryFile() as sink:
            process = subprocess.Popen(
                [self._dotnet, *args],
                cwd=self._request.target.parent,
                stdin=subprocess.DEVNULL,
                stdout=sink,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
            code: int | None = None
            try:
                code = process.wait(timeout=max(0.0, self._deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                log.warning("dotnet %s passed the %s s limit", args[0], self._request.timeout_s)
            finally:
                if process.returncode is None:
                    # The test host is a child of dotnet, so the whole group has to go.
                    if os.name == "posix":
                        os.killpg(process.pid, signal.SIGKILL)
                    else:
                        process.kill()
                    process.wait()
            sink.seek(0)
            return code, sink.read().decode("utf-8", errors="replace")


def _elapsed(start: float) -> float:
    return round((time.monotonic() - start) * 1000, 2)


def _reason(code: int | None, evidence: Evidence) -> str:
    if code is None:
        return "timeout"
    if evidence.failed:
        return "test_failures"
    if code != 0:
        return "exit_code"
    return evidence.missing or ("ok" if evidence.checks > 0 else "zero_checks")


def _read_console(output: str, check: re.Pattern[str], summary: re.Pattern[str]) -> Evidence:
    lines = [line for line in output.splitlines() if line.strip()]
    complete = bool(lines and summary.search(lines[-1]))
    # The summary line is no check, even when the check pattern matches it too.
    checks = sum(bool(check.search(line)) for line in (lines[:-1] if complete else lines))
    return Evidence(checks, missing=None if complete else "missing_summary")


def _read_reports(folder: Path) -> Evidence:
    checks = failures = 0
    reports = sorted(folder.glob("*.trx"))
    failed, missing = False, None if reports else "missing_report"
    for report in reports:
        try:
            summary = ET.parse(report).getroot().find("{*}ResultSummary")
            counters = None if summary is None else summary.find("{*}Counters")
            if summary is None or counters is None:
                raise ValueError("no ResultSummary with Counters")
            passed, bad = int(counters.get("passed", "")), int(counters.get("failed", ""))
            executed = int(counters.get("executed", ""))
            if min(passed, bad) < 0 or executed != passed + bad:
                raise ValueError("inconsistent TRX execution counts")
        except (ET.ParseError, ValueError) as error:
            log.warning("unusable report %s: %s", report.name, error)
            missing = "missing_report"
            continue
        checks, failures = checks + passed, failures + bad
        # A crashed test host marks the summary Failed while its failed counter stays 0.
        failed = failed or bad > 0 or summary.get("outcome") not in ("Completed", "Passed")
    return Evidence(checks, failures, failed, missing)
