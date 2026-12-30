"""Local development sessions share a build lock and retain searchable failure evidence."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from godotkit.output import EXIT_OK, EXIT_REFUSED, emit
from godotkit.profiles import IGNORED

# Local polling cadence in seconds, 2026-12-31. Coalesce editor saves before building.
POLL = 0.4


@contextmanager
def exclusive(root: Path) -> Iterator[None]:
    folder = root / ".godotkit"
    folder.mkdir(exist_ok=True)
    with (folder / "build.lock").open("a+b") as lock:
        try:
            if sys.platform == "win32":
                import msvcrt

                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise ValueError(f"cannot lock {root} for a managed build: {error}") from error
        yield


def _raise(error: OSError) -> None:
    raise error


class Watch:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.before = self._snapshot()

    def _snapshot(self) -> dict[str, tuple[int, int]]:
        files: dict[str, tuple[int, int]] = {}
        for directory, dirs, names in os.walk(self.root, onerror=_raise):
            dirs[:] = [name for name in dirs if name not in IGNORED]
            for name in names:
                path = Path(directory) / name
                try:
                    stat = path.stat()
                except FileNotFoundError:
                    continue
                files[path.relative_to(self.root).as_posix()] = (stat.st_mtime_ns, stat.st_size)
        return files

    def poll(self) -> list[str]:
        previous, self.before = self.before, self._snapshot()
        return sorted(
            key
            for key in previous.keys() | self.before.keys()
            if previous.get(key) != self.before.get(key)
        )

    def next_edit(self) -> list[str]:
        # Keep the pre-build snapshot until here so saves during the build are never lost.
        while True:
            time.sleep(POLL)
            changed = self.poll()
            if changed:
                time.sleep(POLL)
                return sorted(set(changed) | set(self.poll()))


def record(root: Path, rows: list[dict[str, object]]) -> None:
    failed = [row for row in rows if not row["ok"]]
    if failed:
        with (root / ".godotkit/regressions.jsonl").open("a", encoding="utf-8") as out:
            for row in failed:
                print(json.dumps({"time": time.time(), **row}), file=out)


def regressions(args: argparse.Namespace) -> int:
    path = args.project / ".godotkit/regressions.jsonl"
    try:
        matches = []
        if path.exists():
            with path.open(encoding="utf-8") as source:
                for line in source:
                    if args.query.casefold() in line.casefold():
                        matches.append(json.loads(line))
        emit({"cmd": "regressions", "ok": True, "matches": matches})
        return EXIT_OK
    except (OSError, ValueError) as error:
        emit({"cmd": "regressions", "ok": False, "detail": str(error)})
        return EXIT_REFUSED
