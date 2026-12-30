"""An opt-in .NET process for repeated, trusted console checks in a watch session."""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[2] / "data/host"


class ConsoleHost:
    def __init__(self, process: subprocess.Popen[str], io: ThreadPoolExecutor) -> None:
        self.process = process
        self.io = io

    def run(
        self, dll: Path, project: Path, selector: str | None, timeout: float
    ) -> tuple[int | None, str]:
        stdin, stdout = self.process.stdin, self.process.stdout
        if not stdin or not stdout or self.process.poll() is not None:
            raise ValueError("console host terminated")
        args = [selector] if selector else []
        request = json.dumps({"target": str(dll), "args": args, "cwd": str(project.parent)})
        print(request, file=stdin, flush=True)
        try:
            line = self.io.submit(stdout.readline).result(timeout=timeout)
        except TimeoutError:
            self.process.kill()
            self.process.wait()
            return None, "console host timed out"
        if not line:
            raise ValueError("console host exited without a verdict")
        data = json.loads(line)
        if (
            not isinstance(data, dict)
            or type(data.get("code")) is not int
            or not isinstance(data.get("output"), str)
        ):
            raise ValueError("invalid console host verdict")
        return data["code"], data["output"]


@contextmanager
def console_host(timeout: float) -> Iterator[ConsoleHost]:
    with tempfile.TemporaryDirectory(prefix="godotkit-host-") as tmp:
        root = shutil.copytree(SOURCE, Path(tmp) / "host")
        try:
            build = subprocess.run(
                ["dotnet", "build", "ConsoleHost.csproj", "-c", "Release"],
                cwd=root,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as error:
            raise ValueError("console host build timed out") from error
        if build.returncode:
            raise ValueError(
                f"console host build failed: {build.stdout[-800:]} {build.stderr[-800:]}"
            )
        with (
            ThreadPoolExecutor(1) as io,
            subprocess.Popen(
                ["dotnet", str(root / "bin/Release/net8.0/ConsoleHost.dll")],
                cwd=root,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                text=True,
            ) as process,
        ):
            try:
                yield ConsoleHost(process, io)
            finally:
                if process.poll() is None:
                    process.kill()
