"""The eval runner against a fake claude on PATH: real cases, no paid session."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from itertools import pairwise
from pathlib import Path
from typing import TypedDict

import pytest
import yaml  # type: ignore[import-untyped]  # PyYAML ships without stubs.

ROOT = Path(__file__).resolve().parents[1]
CASES = ("debug-positive-1", "debug-positive-2", "debug-positive-3", "debug-negative-1")
OWNER = "godot-core:godot-debug"
SETUP = "godotkit debug-setup --project . --public-preset Linux --playtest-preset Playtest"
REPLY: dict[str, object] = {
    "skill": OWNER,
    "answer": f"Public builds exclude the HUD.\n```bash\n{SETUP} --require wave.start\n"
    "audiokit preview door --versions A B --project .\n```",
    "is_error": False,
    "code": 0,
}

# Each session waits for the other three, so a sequential runner fails.
FAKE = """import json, os, pathlib, sys, time
here = pathlib.Path(__file__).parent
prompt = sys.argv[-1]
case, reply = json.loads((here / "replies.json").read_text())[prompt]
guidance = pathlib.Path("AGENTS.md")
seen = {"argv": sys.argv[1:], "cwd": os.getcwd(), "game": os.path.exists("project.godot"),
        "claude": pathlib.Path("CLAUDE.md").read_text(),
        "thinking": os.environ.get("MAX_THINKING_TOKENS"),
        "guidance": guidance.read_text() if guidance.exists() else ""}
(here / (case + ".tmp")).write_text(json.dumps(seen))
(here / (case + ".tmp")).rename(here / (case + ".seen"))
deadline = time.monotonic() + 30
while len(list(here.glob("*.seen"))) < 4:
    if time.monotonic() > deadline:
        sys.exit("sessions do not overlap")
    time.sleep(0.02)
if reply.get("interrupt"):
    import signal
    os.kill(os.getppid(), signal.SIGTERM)
    time.sleep(4)
    (here / "orphan").touch()
if reply["skill"]:
    use = {"type": "tool_use", "id": "t1", "name": "Skill", "input": {"skill": reply["skill"]}}
    print(json.dumps({"type": "assistant", "message": {"content": [use]}}))
    if reply.get("denied"):
        denied = {"type": "tool_result", "tool_use_id": "t1", "is_error": True}
        print(json.dumps({"type": "user", "message": {"content": [denied]}}))
print(json.dumps({"type": "result", "subtype": "success", "result": reply["answer"],
                  "is_error": reply["is_error"]}))
sys.exit(reply["code"])
"""


class Session(TypedDict):
    argv: list[str]
    cwd: str
    game: bool
    thinking: str | None
    guidance: str
    claude: str


class Rig:
    def __init__(self, folder: Path) -> None:
        self.bin, self.temp = folder / "bin", folder / "temp"
        self.bin.mkdir()
        self.temp.mkdir()
        (self.bin / "claude").write_text(f"#!{sys.executable}\n{FAKE}")
        (self.bin / "claude").chmod(0o755)
        self.prompts = {name: self._prompt(name) for name in CASES}

    @staticmethod
    def _prompt(name: str) -> str:
        path = ROOT / "plugins/godot-core/evals" / name / "case.yaml"
        return str(yaml.safe_load(path.read_text())["execution"]["prompt"])

    def run(self, mode: str, **changes: dict[str, object]) -> subprocess.CompletedProcess[str]:
        replies = {name: dict(REPLY) for name in CASES}
        replies["debug-negative-1"] |= {
            "skill": "godot-optimize",
            "answer": "Measure it with the profiler.",
        }
        for name, change in changes.items():
            replies[name.replace("_", "-")] |= change
        table = {self.prompts[name]: (name, reply) for name, reply in replies.items()}
        (self.bin / "replies.json").write_text(json.dumps(table))
        env = os.environ | {
            "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}",
            "TMPDIR": str(self.temp),
            "MAX_THINKING_TOKENS": "4096",
        }
        command = [sys.executable, "tools/eval_run.py", mode]
        return subprocess.run(
            command, cwd=ROOT, env=env, capture_output=True, text=True, timeout=120
        )

    def sessions(self) -> dict[str, Session]:
        return {path.stem: json.loads(path.read_text()) for path in self.bin.glob("*.seen")}


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    return Rig(tmp_path)


@pytest.mark.parametrize(
    ("mode", "model", "thinking"),
    [("fast", "claude-opus-4-6", "0"), ("full", "claude-opus-5-6", None)],
)
def test_passing_run(rig: Rig, mode: str, model: str, thinking: str | None) -> None:
    done = rig.run(mode)
    assert done.returncode == 0, done.stdout + done.stderr
    sessions = rig.sessions()
    assert set(sessions) == set(CASES)
    folders = {Path(seen["cwd"]) for seen in sessions.values()}
    assert len(folders) == len(CASES)
    assert not any(folder.is_relative_to(ROOT) for folder in folders)
    assert all(folder.is_relative_to(rig.temp) and not folder.exists() for folder in folders)
    for case, seen in sessions.items():
        row = next(line for line in done.stdout.splitlines() if case in line)
        assert "PASS" in row
        assert re.search(r"\d+(?:\.\d+)?s\b", row)
        argv = seen["argv"]
        options = dict(pairwise(argv))
        assert options["--model"] == model
        assert options["--max-turns"] == "16"
        assert options["--output-format"] == "stream-json"
        assert options["--tools"] == "Skill,Read,Glob,Grep"
        assert {"-p", "--verbose"} <= set(argv)
        for plugin in ("godot-core", "godot-audio"):
            assert ("--plugin-dir", str(ROOT / "plugins" / plugin)) in pairwise(argv)
        assert "@AGENTS.md" in seen["claude"]
        assert seen["thinking"] == thinking
        assert seen["game"]
        assert "godot-debug" in seen["guidance"]


@pytest.mark.parametrize(
    ("case", "change"),
    [
        pytest.param("debug-positive-1", {"skill": None}, id="owner-silent"),
        pytest.param("debug-positive-1", {"denied": True}, id="owner-denied"),
        pytest.param("debug-positive-1", {"skill": "godot-optimize"}, id="other-skill"),
        pytest.param("debug-positive-3", {"answer": "Use audiokit preview."}, id="no-command"),
        pytest.param(
            "debug-positive-1",
            {"answer": "godotkit debug-setup --project . --require wave.start"},
            id="public",
        ),
        pytest.param("debug-negative-1", {"skill": OWNER}, id="owner-on-negative"),
        pytest.param("debug-negative-1", {"answer": "No idea."}, id="regex"),
        pytest.param(
            "debug-positive-2",
            {"answer": f"HUD:\n```bash\n{SETUP} --require tool:hud\n```"},
            id="refused-command",
        ),
        pytest.param("debug-positive-3", {"code": 3}, id="claude-exit"),
        pytest.param("debug-positive-3", {"is_error": True}, id="error-result"),
    ],
)
def test_one_failure_fails_the_run(rig: Rig, case: str, change: dict[str, object]) -> None:
    done = rig.run("fast", **{case.replace("-", "_"): change})
    assert done.returncode != 0
    assert set(rig.sessions()) == set(CASES)
    for name in CASES:
        row = next(line for line in done.stdout.splitlines() if name in line)
        assert ("FAIL" if name == case else "PASS") in row
    if case == "debug-positive-2":
        assert "missing_game_action" in done.stdout
    assert not any(rig.temp.iterdir())


def test_unknown_mode_starts_no_session(rig: Rig) -> None:
    done = rig.run("slow")
    assert done.returncode != 0
    assert {"fast", "full"} <= set(re.findall(r"\w+", done.stdout + done.stderr))
    assert rig.sessions() == {}


def test_deadline_stops_a_stalled_session(tmp_path: Path) -> None:
    from eval_run import invoke

    command = [sys.executable, "-c", "import time; time.sleep(30)"]
    with pytest.raises(subprocess.TimeoutExpired):
        invoke(command, tmp_path, dict(os.environ), 0.2)


def test_cli_failure_with_only_a_stdout_diagnostic(rig: Rig) -> None:
    done = rig.run("fast", debug_positive_3={"code": 1, "answer": "rate limit", "is_error": True})
    assert done.returncode != 0
    assert re.search("debug-positive-3 .*FAIL .*exit 1.*rate limit", done.stdout)


@pytest.mark.skipif(os.name != "posix", reason="POSIX process groups")
def test_interrupt_reaps_live_sessions(rig: Rig) -> None:
    done = rig.run("fast", debug_positive_1={"interrupt": True})
    assert done.returncode != 0
    assert "interrupted" in done.stdout
    assert not (rig.bin / "orphan").exists()
    assert not any(rig.temp.iterdir())
