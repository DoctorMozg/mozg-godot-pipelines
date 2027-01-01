"""Check the official Godot release archive under one wall-clock deadline."""

from __future__ import annotations

import argparse
import http.client
import re
import subprocess
import sys
from contextlib import closing
from datetime import UTC, datetime
from html.parser import HTMLParser

HOST = "godotengine.org"
ARCHIVE = "/download/archive/"
# SGO-603 cold scan, 2027-01-01. The archive was 269 KB and fetched in about a second.
DEADLINE = 8.0
MAX_BYTES = 1024 * 1024


class _Archive(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.versions: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "h4":
            heading = dict(attrs).get("id") or ""
            match = re.fullmatch(r"([0-9]{1,4}(?:\.[0-9]{1,4}){1,2})-stable", heading)
            if match:
                self.versions.append(match[1])


def _fetch() -> int:
    try:
        with closing(http.client.HTTPSConnection(HOST, timeout=DEADLINE)) as connection:
            connection.request(
                "GET",
                ARCHIVE,
                headers={"User-Agent": "godotkit (Godot release compatibility check)"},
            )
            response = connection.getresponse()
            if response.status != 200:
                return 1
            body = response.read(MAX_BYTES + 1)
            if len(body) > MAX_BYTES or response.length:
                return 1
    except (OSError, http.client.HTTPException):
        return 1
    sys.stdout.buffer.write(body)
    return 0


def deadline(value: str) -> float:
    seconds = float(value)
    if not 0 < seconds <= DEADLINE:
        raise argparse.ArgumentTypeError(f"expected seconds in (0, {DEADLINE}], got {value}")
    return seconds


def engine_release(args: argparse.Namespace) -> int:
    from godotkit.output import EXIT_FAILED, EXIT_OK, emit

    # A socket timeout alone cannot bound DNS resolution or a slow trickle of bytes.
    stable = None
    try:
        result = subprocess.run(
            [sys.executable, "-I", "-B", __file__],
            capture_output=True,
            timeout=args.timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        reason = "lookup_timeout"
    except OSError:
        reason = "worker_unavailable"
    else:
        if result.returncode:
            reason = "lookup_failed"
        else:
            page = _Archive()
            page.feed(result.stdout.decode("utf-8", errors="replace"))
            page.close()
            stable = max(page.versions, key=lambda v: tuple(map(int, v.split("."))), default=None)
            reason = "ok" if stable else "archive_unrecognized"
    emit(
        {
            "cmd": "engine-release",
            "ok": stable is not None,
            "reason": reason,
            "source": f"https://{HOST}{ARCHIVE}",
            "checked_at": datetime.now(UTC).isoformat(),
            "stable": stable,
        }
    )
    return EXIT_OK if stable else EXIT_FAILED


if __name__ == "__main__":
    sys.exit(_fetch())
