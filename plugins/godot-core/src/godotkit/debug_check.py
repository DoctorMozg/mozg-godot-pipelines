"""`godotkit debug-check`: the adopted debug tools work, and public presets leave them out."""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from godotkit.debug_config import (
    ADDON,
    ALWAYS,
    AUTOLOAD,
    BOOT,
    PATTERNS,
    REPORT,
    REPORT_FEATURE,
    Cfg,
    DebugError,
    Preset,
    bare,
    checked_required,
    find_csproj,
    hiding,
    load_presets,
    read_kit_config,
    read_text,
    tool_files,
    with_block,
)
from godotkit.debug_export import PROBE, Exported, PresetExporter, clean_env
from godotkit.debug_refs import static_references
from godotkit.gates import GD_DIR, probe_override
from godotkit.importer import ProjectImporter
from godotkit.locate import GodotLocator, GodotNotFound
from godotkit.logjudge import LogJudge
from godotkit.output import EXIT_FAILED, EXIT_OK, EXIT_REFUSED, EXIT_SETUP, emit
from godotkit.runner import GodotRunner, RunRequest

log = logging.getLogger(__name__)

DEBUG_LINE = re.compile(r"^GODOTKIT_DEBUG (?P<json>\{.*\})$", re.M)


def add_check(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    parser = commands.add_parser("debug-check", help="required debug tools work, presets hold")
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--export", metavar="PRESET", help="also export, inspect and start it")
    parser.add_argument("--timeout", type=float, default=300.0, help="seconds per Godot run")
    parser.add_argument("--log", type=Path, help="write the Godot output of the check here")


@dataclass(frozen=True)
class DebugOutcome:
    """`status` is pass, fail or not_applicable, as in a gate step."""

    status: str
    reason: str
    detail: dict[str, object] = field(default_factory=dict)
    output: str = ""


@dataclass(frozen=True)
class Adoption:
    required: tuple[str, ...]
    scene: str | None
    csproj: Path | None
    findings: tuple[tuple[str, str], ...]

    @property
    def probe_args(self) -> tuple[str, ...]:
        return ("--godotkit-debug=" + ",".join(self.required),)


def read_adoption(root: Path) -> Adoption | None:
    """What the project promises and the rules it breaks; None when it never adopted the addon."""
    kit = read_kit_config(root)
    installed = (root / BOOT).is_file()
    if "debug" not in kit and not (root / ADDON).is_dir():
        return None
    if "debug" not in kit:
        raise DebugError("missing_section", "godotkit.json has no debug section; run debug-setup")
    if not installed:
        raise DebugError("addon_missing", f"{BOOT} is gone; run debug-setup")
    section = kit["debug"]
    assert isinstance(section, dict)
    required = checked_required(section.get("required"))
    settings = Cfg(read_text(root / "project.godot")[0], "project.godot")
    csproj = find_csproj(root, settings)
    scene = section.get("verify_scene")
    findings: list[tuple[str, str]] = []
    if scene is None and not settings.string("application", "run/main_scene"):
        findings.append(("bad_verify_scene", "no main scene; set debug.verify_scene"))
    elif scene is not None and not _is_scene(root, scene):
        findings.append(("bad_verify_scene", f"debug.verify_scene is no scene: {scene!r}"))
    if settings.get("autoload", "GodotDebug") != AUTOLOAD:
        findings.append(("autoload_missing", f"project.godot needs GodotDebug={AUTOLOAD}"))
    presets = load_presets(root)
    for preset in presets:
        findings += _preset_findings(root, preset, csproj is not None)
    if csproj is not None:
        text = read_text(csproj)[0]
        if with_block(text, csproj.name) != text:
            findings.append(("csproj_block", f"{csproj.name} lacks the current debug block"))
    findings += [("static_reference", found) for found in static_references(root, presets)]
    return Adoption(tuple(dict.fromkeys((*required, *ALWAYS))), scene, csproj, tuple(findings))


def _is_scene(root: Path, scene: object) -> bool:
    if not isinstance(scene, str) or not scene.startswith("res://"):
        return False
    path = root / scene.removeprefix("res://")
    return path.suffix in (".tscn", ".scn") and path.is_file()


def _preset_findings(root: Path, preset: Preset, managed: bool) -> list[tuple[str, str]]:
    excluded = {bare(item) for item in preset.exclude}
    if not preset.playtest:
        absent = [item for item in PATTERNS if item not in excluded]
        detail = f"{preset.name} ships the tools; its exclude filter lacks {absent}"
        return [("public_preset", detail)] if absent else []
    included = {bare(item) for item in preset.include}
    problems = [f"no include filter {item}" for item in PATTERNS if item not in included]
    if (root / REPORT).is_file() and REPORT_FEATURE not in preset.features:
        problems.append(f"no feature {REPORT_FEATURE}")
    if hidden := hiding(preset.exclude, tool_files(root, managed)):
        problems.append(f"exclude filters hide the tools: {hidden}")
    return [("playtest_preset", f"{preset.name}: {'; '.join(problems)}")] if problems else []


class DebugChecker:
    def __init__(self, runner: GodotRunner) -> None:
        self._runner = runner

    def run(self, root: Path, timeout_s: float) -> DebugOutcome:
        try:
            adoption = read_adoption(root)
            if adoption is None:
                return DebugOutcome("not_applicable", "the debug addon is not installed")
            return self.verify(root, adoption, timeout_s)
        except DebugError as error:
            return DebugOutcome("fail", error.reason, {"error": error.detail})

    def verify(self, root: Path, adoption: Adoption, timeout_s: float) -> DebugOutcome:
        if adoption.findings:
            rows = [{"rule": rule, "detail": detail} for rule, detail in adoption.findings]
            return DebugOutcome("fail", adoption.findings[0][0], {"findings": rows})
        if adoption.csproj is not None:
            self._build(adoption.csproj, timeout_s)
        ProjectImporter(self._runner).import_if_fresh(root, timeout_s, "debug check")
        scene = (adoption.scene,) if adoption.scene else ()
        override = PROBE.format(path=GD_DIR / "debug_probe.gd")
        with probe_override(root, override, "debug probe"):
            result = self._runner.run(
                RunRequest(root, (*scene, "--", *adoption.probe_args), timeout_s)
            )
        verdict = LogJudge().judge(result.output, result.exit_code, result.timed_out)
        reason, detail = judge_report(result.output, adoption.required)
        # A crash or timeout explains a missing report better than the report's absence does.
        if not verdict.ok and reason in ("ok", "no_debug_report"):
            reason = verdict.reason
            detail["issues"] = [issue.line for issue in verdict.issues][:20]
        status = "pass" if reason == "ok" else "fail"
        return DebugOutcome(status, reason, detail, result.output)

    def _build(self, csproj: Path, timeout_s: float) -> None:
        """Godot runs a C# game from its last build, which may predate the adapters."""
        if "mono" not in self._runner.binary.version:
            raise DebugError("needs_dotnet_godot", "a C# game needs the .NET build of Godot")
        dotnet = shutil.which("dotnet")
        if dotnet is None:
            raise DebugError("no_dotnet", "a C# game needs the dotnet SDK on PATH")
        log.info("building %s with the debug tools", csproj)
        done = subprocess.run(
            [dotnet, "build", str(csproj), "-c", "Debug", "--nologo", "-v", "quiet"],
            cwd=csproj.parent,
            env=clean_env(os.environ),
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
        if done.returncode != 0:
            raise DebugError("build_failed", (done.stdout + done.stderr)[-1500:])


def judge_report(output: str, required: tuple[str, ...]) -> tuple[str, dict[str, object]]:
    """Why the probe's report falls short, or ok, with each tool it asked for."""
    match = DEBUG_LINE.search(output)
    if match is None:
        return "no_debug_report", {}
    report = json.loads(match["json"])
    tools = report["tools"]
    detail: dict[str, object] = {"scene": report["scene"], "tools": tools}
    if not report["registry"]:
        return "no_registry", detail
    absent = {"available": False, "missing": "not reported"}
    missing = {
        name: str(tools.get(name, absent)["missing"])
        for name in required
        if not tools.get(name, absent)["available"]
    }
    if missing:
        return "required_missing", {**detail, "missing": missing}
    failed = {name: tools[name]["error"] for name in required if tools[name]["error"]}
    return ("action_failed", {**detail, "failed": failed}) if failed else ("ok", detail)


def _judge_build(exported: Exported, preset: Preset, adoption: Adoption) -> DebugOutcome:
    """The started build holds every required tool, or none of them when it is public."""
    detail: dict[str, object] = dict(exported.detail)
    if exported.reason != "ok":
        return DebugOutcome("fail", exported.reason, {"export": detail})
    verdict = LogJudge().judge(exported.output, 0, timed_out=False)
    reason, report = judge_report(exported.output, adoption.required)
    if not preset.playtest and reason != "no_debug_report":
        reason = "ok" if reason == "no_registry" else "tools_leaked"
    if not verdict.ok and reason in ("ok", "no_debug_report"):
        reason = verdict.reason
    if reason != "ok":
        detail |= {"report": report, "tail": exported.output.splitlines()[-20:]}
    return DebugOutcome("pass" if reason == "ok" else "fail", reason, {"export": detail})


def check(args: argparse.Namespace) -> int:
    root: Path = args.project.resolve()
    try:
        outcome = _check(root, args)
    except GodotNotFound as error:
        emit({"cmd": "debug-check", "ok": False, "reason": "no_godot", "detail": str(error)})
        return EXIT_SETUP
    except DebugError as error:
        emit({"cmd": "debug-check", "ok": False, "reason": error.reason, "detail": error.detail})
        return EXIT_REFUSED
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        emit({"cmd": "debug-check", "ok": False, "reason": "refused", "detail": str(error)})
        return EXIT_REFUSED
    ok = outcome.status != "fail"
    emit(
        {
            "cmd": "debug-check",
            "ok": ok,
            "status": outcome.status,
            "reason": outcome.reason,
            **outcome.detail,
        }
    )
    return EXIT_OK if ok else EXIT_FAILED


def _check(root: Path, args: argparse.Namespace) -> DebugOutcome:
    if not (root / "project.godot").is_file():
        raise DebugError("no_project", f"no project.godot in {root}")
    if args.timeout <= 0:
        raise DebugError("bad_timeout", f"--timeout must be positive, got {args.timeout}")
    preset = _named(root, args.export) if args.export is not None else None
    try:
        adoption = read_adoption(root)
    except DebugError as error:
        return DebugOutcome("fail", error.reason, {"error": error.detail})
    if adoption is None:
        return DebugOutcome("not_applicable", "the debug addon is not installed")
    binary = GodotLocator(os.environ).locate()
    outcome = DebugChecker(GodotRunner(binary)).verify(root, adoption, args.timeout)
    if args.log is not None:
        args.log.write_text(outcome.output, encoding="utf-8")
    if outcome.status != "pass" or preset is None:
        return outcome
    exporter = PresetExporter(binary, os.environ, args.timeout)
    exported = exporter.run(root, preset, adoption.probe_args)
    built = _judge_build(exported, preset, adoption)
    return DebugOutcome(built.status, built.reason, {**outcome.detail, **built.detail})


def _named(root: Path, name: str) -> Preset:
    presets = {preset.name: preset for preset in load_presets(root)}
    if name not in presets:
        raise DebugError("unknown_preset", f"no preset {name!r}; there are {sorted(presets)}")
    return presets[name]
