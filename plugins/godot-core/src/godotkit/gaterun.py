"""`godotkit gate`: every check a commit needs, in one run, ending in a receipt."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from godotkit.arch import CONFIG_FILE
from godotkit.baseline import Baseline
from godotkit.cmd_files import LINT_SUFFIXES, arch_findings, lint_findings
from godotkit.debug_check import DebugChecker
from godotkit.depgraph import DependencyGraph
from godotkit.external import ExternalLinters
from godotkit.feel import FeelConfig, FeelProbe
from godotkit.gates import BootGate, ParseGate, StrictGate, judge_parse
from godotkit.importer import ImportRequest, ProjectImporter
from godotkit.lint import Finding, project_sources
from godotkit.perf import PerfConfig, ScaleProbe
from godotkit.reach import compare, reach_stats
from godotkit.receipts import Receipt, Step, now, tree_hash
from godotkit.replay import ReplayProbe
from godotkit.runner import GodotRunner
from godotkit.strict import ProjectFile
from godotkit.testing import EntryCatalog, SuiteRunner, failure_note
from godotkit.worktree import head_commit

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class GateRequest:
    project: Path
    timeout_s: float = 600.0
    jobs: int = 4
    base: str = "HEAD"


class Gate:
    """Steps run in order; a failing step does not stop the rest, so one run shows everything."""

    def __init__(self, runner: GodotRunner, request: GateRequest) -> None:
        self._runner = runner
        self._project = request.project
        self._timeout_s = request.timeout_s
        self._jobs = request.jobs
        self._base = request.base
        self._known = Baseline.load(request.project)
        self._external = ExternalLinters()

    def run(self) -> Receipt:
        steps: list[Callable[[], Step]] = [
            self._import,
            self._check,
            self._strict,
            self._lint,
            self._gdformat,
            self._gdlint,
            self._arch,
            self._boot,
            self._debug,
            self._test,
            self._perf,
            self._feel,
        ]
        results = tuple(_timed(step) for step in steps)
        head = head_commit(self._project)
        tree = tree_hash(self._project)
        version = self._runner.binary.version
        reach = None if head is None else self._reach()
        return Receipt("gate", now(), version, head or "", tree, results, reach)

    def _reach(self) -> dict[str, object] | None:
        base = DependencyGraph.scan_commit(self._project, self._base)
        if base is None:
            log.info("no project at %s: reach has no base to compare against", self._base)
            return None
        # Only entries present at the base compare like with like.
        entries = [entry.path for entry in EntryCatalog(self._project).entries()]
        shared = [path for path in entries if path in base.edges()]
        current = reach_stats(DependencyGraph.scan_working_tree(self._project), shared)
        return compare(current, reach_stats(base, shared), self._base)

    def _import(self) -> Step:
        report = ProjectImporter(self._runner).run(ImportRequest(self._project, self._timeout_s))
        churn = list(report.churn or ())
        detail: dict[str, object] = {"cold": report.cold, "churn": churn[:20]}
        if not report.verdict.ok:
            return Step("import", "fail", report.verdict.reason, 0.0, detail)
        if churn:
            # Generated files are rebuilt, never merged; stale ones get committed first.
            return Step("import", "fail", "generated_files_changed", 0.0, detail)
        return Step("import", "pass", "ok", 0.0, detail)

    def _check(self) -> Step:
        outcome = ParseGate(self._runner).run(self._project, self._timeout_s)
        judged = judge_parse(outcome, self._known, "check")
        detail: dict[str, object] = {
            "summary": outcome.verdict.summary,
            "shaders": outcome.shaders_checked,
            "failed": [finding.path for finding in outcome.findings()][:20],
            "dependency_failed": len(outcome.dependency_failed),
        }
        if judged.baseline is not None:
            detail["baseline"] = judged.baseline
        return Step("check", "pass" if judged.ok else "fail", judged.reason, 0.0, detail)

    def _strict(self) -> Step:
        # Opt-in through the baseline: a project at the profile is already held to it by check.
        if self._known is None or "strict" not in self._known.gates:
            return Step("strict", "not_applicable", "no strict counts in the baseline", 0.0)
        outcome = StrictGate(self._runner).run(self._project, self._timeout_s)
        judged = judge_parse(outcome, self._known, "strict")
        detail: dict[str, object] = {"baseline": judged.baseline}
        return Step("strict", "pass" if judged.ok else "fail", judged.reason, 0.0, detail)

    def _boot(self) -> Step:
        settings = ProjectFile(self._project / "project.godot").values("application")
        if not settings.get("run/main_scene"):
            return Step("boot", "not_applicable", "no main scene", 0.0)
        outcome = BootGate(self._runner).run(self._project, self._timeout_s)
        detail: dict[str, object] = {"input": outcome.input_state, "counts": outcome.verdict.counts}
        return Step("boot", "pass" if outcome.ok else "fail", outcome.reason, 0.0, detail)

    def _debug(self) -> Step:
        outcome = DebugChecker(self._runner).run(self._project, self._timeout_s)
        return Step("debug", outcome.status, outcome.reason, 0.0, outcome.detail)

    def _test(self) -> Step:
        entries = EntryCatalog(self._project).entries()
        if not entries:
            return Step("test", "not_applicable", "no test entries", 0.0)
        results = SuiteRunner(self._runner, self._jobs, self._timeout_s).run(
            self._project, entries, native=None
        )
        ran = [result for result in results if result.verdict is not None]
        broken = [result for result in ran if result.verdict and not result.verdict.ok]
        failed = [result.entry.name for result in broken]
        checks = sum(
            (result.verdict.summary or {}).get("checks", 0) for result in ran if result.verdict
        )
        detail: dict[str, object] = {
            "ran": len(ran),
            "skipped": len(results) - len(ran),
            "skipped_why": {r.entry.name: r.skipped for r in results if r.skipped},
            "checks": checks,
            "failed": failed,
            "why": {result.entry.name: failure_note(self._project, result) for result in broken},
            "seconds": {result.entry.name: round(result.duration_s, 3) for result in ran},
        }
        return Step(
            "test", "fail" if failed else "pass", "test_failures" if failed else "ok", 0.0, detail
        )

    def _perf(self) -> Step:
        try:
            config = PerfConfig.read(self._project)
        except ValueError as error:
            return Step("perf", "fail", "refused", 0.0, {"error": str(error)})
        if config is None:
            return Step("perf", "not_applicable", "no perf section in godotkit.json", 0.0)
        # Headless, so draw calls stay unmeasured here; `godotkit perf --native` judges them.
        outcome = ScaleProbe(self._runner).run(self._project, config, self._timeout_s, None)
        detail: dict[str, object] = {
            "table": [dict(result) for result in outcome.results],
            "budget": config.budget,
            "unmeasured": list(outcome.unmeasured),
        }
        return Step("perf", "pass" if outcome.ok else "fail", outcome.reason, 0.0, detail)

    def _feel(self) -> Step:
        try:
            config = FeelConfig.read(self._project)
        except (OSError, ValueError) as error:
            return Step("feel", "fail", "refused", 0.0, {"error": str(error)})
        if config is None:
            return Step("feel", "not_applicable", "no feel section in godotkit.json", 0.0)
        probe = FeelProbe(ReplayProbe(self._runner))
        outcome = probe.run(self._project, config, self._timeout_s, None)
        detail: dict[str, object] = {"report": outcome.report, "breaches": list(outcome.breaches)}
        return Step("feel", "pass" if outcome.ok else "fail", outcome.reason, 0.0, detail)

    def _lint(self) -> Step:
        files = project_sources(self._project, LINT_SUFFIXES)
        findings = lint_findings(self._project, files, self._external)
        return self._findings_step("lint", findings, {"files": len(files)})

    def _gdformat(self) -> Step:
        return self._external_tool("gdformat")

    def _gdlint(self) -> Step:
        return self._external_tool("gdlint")

    def _external_tool(self, name: str) -> Step:
        """gdtoolkit is optional; a missing tool is named so the lint step is not read as full."""
        pinned = name in _pre_commit_text(self._project)
        detail: dict[str, object] = {"path": self._external.tools[name], "pinned": pinned}
        if self._external.tools[name] is None:
            return Step(name, "not_run", f"{name} not found on PATH", 0.0, detail)
        return Step(name, "pass", "ok, findings are in the lint step", 0.0, detail)

    def _arch(self) -> Step:
        if not (self._project / CONFIG_FILE).is_file():
            return Step("arch", "not_applicable", f"no {CONFIG_FILE}", 0.0)
        return self._findings_step("arch", arch_findings(self._project), {})

    def _findings_step(self, name: str, findings: list[Finding], detail: dict[str, object]) -> Step:
        new = findings
        if self._known is not None:
            judgement = self._known.judge(name, findings)
            new = judgement.new
            detail = {**detail, "tolerated": judgement.tolerated}
        shown = [f"{finding.path}:{finding.line} {finding.rule}" for finding in new[:20]]
        detail = {**detail, "new": len(new), "findings": shown}
        return Step(name, "fail" if new else "pass", "violations" if new else "ok", 0.0, detail)


def _pre_commit_text(project: Path) -> str:
    path = project / ".pre-commit-config.yaml"
    return path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""


def _timed(step: Callable[[], Step]) -> Step:
    start = time.monotonic()
    result = step()
    duration = round(time.monotonic() - start, 3)
    log.info("gate step %s: %s (%s) in %.1f s", result.name, result.status, result.reason, duration)
    return Step(result.name, result.status, result.reason, duration, result.detail)
