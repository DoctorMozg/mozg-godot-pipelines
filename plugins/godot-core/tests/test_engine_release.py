"""The release check must return before a stalled lookup can block optimization."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from godotkit import engine_release
from godotkit.cli import main
from godotkit.output import EXIT_FAILED, EXIT_OK


@pytest.fixture
def worker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    script = tmp_path / "fetch.py"
    monkeypatch.setattr(engine_release, "__file__", str(script))
    return script


def test_latest_stable_uses_numeric_order(worker: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # Synthetic archive entries follow godotengine.org/download/archive/ on 2027-01-01.
    worker.write_text(
        """print('<h4 id="4.11-rc1">4.11-rc1</h4><h4 id="4.9.9-stable">4.9.9-stable</h4>'
      '<h4 id="4.10.1-stable">4.10.1-stable</h4><h4 id="4.10-stable">4.10-stable</h4>')"""
    )
    assert main(["engine-release"]) == EXIT_OK
    report = json.loads(capsys.readouterr().out)
    assert report["ok"]
    assert report["stable"] == "4.10.1"
    assert report["source"] == "https://godotengine.org/download/archive/"
    assert report["checked_at"]


@pytest.mark.parametrize(
    ("source", "reason"),
    [
        ("print('no release data')", "archive_unrecognized"),
        ("raise SystemExit(1)", "lookup_failed"),
        (
            "print('<h4 id=\"4.8-stable\">4.8-stable</h4>', flush=True)\n"
            "import time; time.sleep(10)",
            "lookup_timeout",
        ),
    ],
)
def test_no_unverified_release(
    worker: Path, source: str, reason: str, capsys: pytest.CaptureFixture[str]
) -> None:
    worker.write_text(source)
    start = time.monotonic()
    assert main(["engine-release", "--timeout", "0.5"]) == EXIT_FAILED
    assert time.monotonic() - start < 5
    report = json.loads(capsys.readouterr().out)
    assert not report["ok"]
    assert report["reason"] == reason
    assert report["stable"] is None


@pytest.mark.parametrize("seconds", ["nan", "inf", "0", "-1", "999"])
def test_invalid_deadline(seconds: str) -> None:
    with pytest.raises(SystemExit, match="2"):
        main(["engine-release", "--timeout", seconds])
