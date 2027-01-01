"""Run the initialized RTS evaluations on the logged-in Claude CLI (billable)."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from pathlib import Path
from threading import Event

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT / "plugins/godot-core"
AUDIO = ROOT / "plugins/godot-audio"
if __name__ == "__main__":
    sys.path[:0] = [str(CORE / "src"), str(AUDIO / "src")]

from eval_cases import Case, failure_reason, grade, load_cases  # noqa: E402

# SGO-639 benchmark profiles, 2027-01-02. Keep per-case settings in case.yaml.
MODELS = {"fast": "claude-opus-4-6", "full": "claude-opus-5-6"}
STOP = Event()


def initialize(game: Path) -> None:
    shutil.copytree(
        ROOT / "testbeds/rts", game, ignore=shutil.ignore_patterns(".godot", ".godotkit", "*.log")
    )
    subprocess.run(["git", "init", "-q"], cwd=game, check=True)
    preview = [str(CORE / "bin/godotkit"), "guidance", "--project", "."]
    plan = json.loads(subprocess.check_output(preview, cwd=game))
    if not plan.get("approval"):
        raise ValueError("guidance preview missing approval")
    subprocess.check_output([*preview, "--apply", plan["approval"]], cwd=game)


def invoke(command: list[str], game: Path, env: dict[str, str], timeout: float) -> str:
    if STOP.is_set():
        raise InterruptedError("interrupted before launch")
    with subprocess.Popen(
        command, cwd=game, env=env, start_new_session=True, text=True,
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    ) as child:  # fmt: skip
        deadline = time.monotonic() + timeout
        while not STOP.is_set() and (remaining := deadline - time.monotonic()) > 0:
            try:
                stream, stderr = child.communicate(timeout=min(remaining, 0.5))
                break
            except subprocess.TimeoutExpired:
                continue
        else:
            # Helpers may hold the pipes open after the CLI exits.
            if os.name == "posix":
                with suppress(ProcessLookupError):
                    os.killpg(child.pid, signal.SIGKILL)
            else:
                child.kill()
            if STOP.is_set():
                raise InterruptedError("interrupted")
            raise subprocess.TimeoutExpired(command, timeout)
        if child.returncode:
            reason = failure_reason(stream) or stderr.strip()[-300:] or "no diagnostic"
            raise RuntimeError(f"Claude exit {child.returncode}: {reason}")
        return stream


def evaluate(case: Case, mode: str) -> bool:
    env = os.environ.copy()
    if mode == "fast":
        env["MAX_THINKING_TOKENS"] = "0"
    else:
        env.pop("MAX_THINKING_TOKENS", None)
    tools = ",".join(case.allowed_tools)
    command = [
        "claude", "-p", "--strict-mcp-config", "--setting-sources", "project",
        "--no-session-persistence", "--model", MODELS[mode], "--effort", "low",
        "--plugin-dir", str(AUDIO), "--plugin-dir", str(CORE),
        "--tools", tools, "--allowedTools", tools,
        "--output-format", "stream-json", "--verbose", "--max-turns", str(case.max_turns),
        "--", case.prompt,
    ]  # fmt: skip
    start = time.monotonic()
    try:
        with tempfile.TemporaryDirectory(prefix="godot-eval-") as tmp:
            game = Path(tmp) / "rts"
            initialize(game)
            stream = invoke(command, game, env, case.timeout_seconds)
            errors = grade(case, stream)
    except subprocess.TimeoutExpired:
        errors = [f"timeout after {case.timeout_seconds}s"]
    except subprocess.CalledProcessError as error:
        errors = [f"setup exit {error.returncode}: {str(error.output or error)[-300:]}"]
    except (OSError, ValueError, RuntimeError) as error:
        errors = [str(error)]
    status = "FAIL " + "; ".join(errors) if errors else "PASS"
    print(f"{case.name} {time.monotonic() - start:.1f}s {status}", flush=True)
    return not errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=MODELS)
    mode = parser.parse_args().mode
    cases = load_cases()
    start = time.monotonic()
    print(f"Running {len(cases)} cases with {MODELS[mode]}", flush=True)
    with ThreadPoolExecutor(max_workers=len(cases)) as pool:
        passed = sum(pool.map(lambda case: evaluate(case, mode), cases))
    print(f"{passed}/{len(cases)} passed in {time.monotonic() - start:.1f}s")
    return int(STOP.is_set() or passed != len(cases))


if __name__ == "__main__":
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: STOP.set())
    sys.exit(main())
