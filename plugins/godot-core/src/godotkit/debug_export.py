"""Exports one preset to a throwaway folder, lists what it ships and starts the build."""

from __future__ import annotations

import logging
import os
import struct
import subprocess
import tempfile
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path

from godotkit.debug_config import (
    ADAPTERS,
    ADDON,
    BOOT,
    RUNTIME,
    Cfg,
    DebugError,
    Preset,
    find_csproj,
    read_text,
)
from godotkit.gates import GD_DIR
from godotkit.locate import GodotBinary
from godotkit.logjudge import LogJudge
from godotkit.runner import GodotRunner, RunRequest

log = logging.getLogger(__name__)

PROPERTY = "GodotDebugTools"
PROBE = '[autoload]\n\nGodotkitDebug="*{path}"\n'
_MAGIC = b"GDPC"
_ENCRYPTED, _RELATIVE = 1, 2
START_TIMEOUT_S = 60.0
# What the inert boot script becomes in a pack, depending on the script export mode.
_BOOT_FILES = {BOOT, f"{BOOT}c", f"{BOOT}.remap", f"{BOOT}.uid"}


@dataclass(frozen=True)
class Pack:
    """The file table of a Godot 4 PCK, on its own or appended to an executable."""

    path: Path
    files: Mapping[str, tuple[int, int]]

    @classmethod
    def open(cls, path: Path) -> Pack:
        try:
            with path.open("rb") as stream:
                start = 0
                if stream.read(4) != _MAGIC:
                    end = stream.seek(0, os.SEEK_END)
                    stream.seek(max(end - 12, 0))
                    size, magic = struct.unpack("<Q4s", stream.read(12))
                    start = end - 12 - size
                    if magic != _MAGIC or start < 0:
                        raise DebugError("bad_pack", f"{path.name} holds no PCK")
                stream.seek(start + 4)
                version, *_, flags = struct.unpack("<5I", stream.read(20))
                if version not in (2, 3, 4) or flags & _ENCRYPTED:
                    raise DebugError("bad_pack", f"{path.name}: version {version}, flags {flags}")
                (base,) = struct.unpack("<Q", stream.read(8))
                base += start if flags & _RELATIVE else 0
                if version == 2:
                    stream.seek(64, os.SEEK_CUR)
                else:
                    (directory,) = struct.unpack("<Q", stream.read(8))
                    stream.seek(start + directory)
                (count,) = struct.unpack("<I", stream.read(4))
                files = {}
                for _ in range(count):
                    (length,) = struct.unpack("<I", stream.read(4))
                    name = stream.read(length).rstrip(b"\0").decode().removeprefix("res://")
                    offset, size, _, _ = struct.unpack("<QQ16sI", stream.read(36))
                    files[name] = (base + offset, size)
        except (struct.error, UnicodeDecodeError) as error:
            raise DebugError("bad_pack", f"{path.name}: {error}") from error
        return cls(path, files)

    def read(self, name: str) -> bytes:
        offset, size = self.files[name]
        with self.path.open("rb") as stream:
            stream.seek(offset)
            return stream.read(size)


def debug_names(assembly: bytes) -> list[str]:
    """Debug types and script paths named in a .NET assembly's metadata."""
    # Metadata stores type names as NUL-ended UTF-8, and Godot records each script's path.
    marks = {"DebugAdapter": b"DebugAdapter\0", "DebugTools": b"DebugTools\0"}
    marks |= {f"res://{folder}/": f"res://{folder}/".encode() for folder in (ADDON, ADAPTERS)}
    return [name for name, mark in marks.items() if mark in assembly]


def clean_env(env: Mapping[str, str]) -> dict[str, str]:
    """The environment without the MSBuild property, which MSBuild reads in any letter case."""
    return {key: value for key, value in env.items() if key.lower() != PROPERTY.lower()}


@dataclass(frozen=True)
class Exported:
    """`reason` is ok when the build ships what its preset promises; `output` is its own log."""

    reason: str
    detail: dict[str, object]
    output: str = ""


class PresetExporter:
    def __init__(self, binary: GodotBinary, env: Mapping[str, str], timeout_s: float) -> None:
        self._binary = binary
        self._env = clean_env(env)
        self._timeout_s = timeout_s

    def run(self, project: Path, preset: Preset, args: tuple[str, ...]) -> Exported:
        """Exports, inspects and starts the preset; `args` reach the probe in the build."""
        if preset.platform not in ("Linux", "Linux/X11"):
            raise DebugError(
                "unsupported_platform",
                f"{preset.name} is a {preset.platform} preset; only Linux builds start here",
            )
        detail: dict[str, object] = {
            "preset": preset.name,
            "kind": "playtest" if preset.playtest else "public",
        }
        with tempfile.TemporaryDirectory(prefix="godotkit-export-") as scratch:
            out = Path(scratch) / "out"
            out.mkdir()
            output = self._export(project, preset, Path(scratch))
            verdict = LogJudge().judge(output, 0, timed_out=False)
            build = out / "game"
            if not verdict.ok or not build.is_file():
                detail["export_reason"] = verdict.reason
                detail["issues"] = [issue.line for issue in verdict.issues][:20]
                return Exported("export_failed", {**detail, "tail": output.splitlines()[-20:]})
            pack = Pack.open(out / "game.pck" if (out / "game.pck").is_file() else build)
            reason = self._inspect(project, preset, pack, out, detail)
            if reason != "ok":
                return Exported(reason, detail)
            return Exported("ok", detail, self._start(build, Path(scratch), args))

    def _export(self, project: Path, preset: Preset, scratch: Path) -> str:
        # Runs get their own user folder, and Godot looks for its export templates there.
        data = scratch / "data"
        (data / "godot").mkdir(parents=True)
        home = Path(self._env.get("XDG_DATA_HOME") or Path.home() / ".local/share")
        (data / "godot/export_templates").symlink_to(home / "godot/export_templates")
        env = [("XDG_DATA_HOME", str(data))]
        if preset.playtest:
            env.append((PROPERTY, "true"))
        args = ("--export-release", preset.name, str(scratch / "out/game"))
        request = RunRequest(project, args, self._timeout_s, env=tuple(env))
        result = GodotRunner(self._binary, self._env).run(request)
        if result.timed_out:
            raise DebugError("export_timeout", f"no build within {self._timeout_s} s")
        return result.output

    @staticmethod
    def _inspect(
        project: Path, preset: Preset, pack: Pack, out: Path, detail: dict[str, object]
    ) -> str:
        folders = (f"{ADDON}/", f"{ADAPTERS}/")
        found = sorted(name for name in pack.files if name.lower().startswith(folders))
        detail["tools"] = found
        if preset.playtest:
            absent = [path for path in _expected(project) if not _packed(path, pack)]
            if absent:
                detail["absent"] = absent
                return "tools_absent"
        elif leaked := [name for name in found if name not in _BOOT_FILES]:
            detail["leaked"] = leaked
            return "tools_leaked"
        csproj = find_csproj(project, Cfg(read_text(project / "project.godot")[0], "project"))
        if csproj is None:
            return "ok"
        assembly = _assembly(f"{csproj.stem}.dll", out, pack)
        if assembly is None:
            return "assembly_missing"
        names = debug_names(assembly)
        detail["assembly"] = names
        if preset.playtest:
            return "ok" if "DebugTools" in names else "tools_absent"
        return "tools_leaked" if names else "ok"

    def _start(self, build: Path, scratch: Path, args: tuple[str, ...]) -> str:
        """The build's log; an exported game reads override.cfg beside it, so the probe runs."""
        probe = PROBE.format(path=GD_DIR / "debug_probe.gd")
        build.with_name("override.cfg").write_text(probe, encoding="utf-8")
        env = dict(self._env)
        for name in ("XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME"):
            folder = scratch / f"play-{name.lower()}"
            folder.mkdir()
            env[name] = str(folder)
        log.info("starting the exported build %s", build)
        try:
            done = subprocess.run(
                [str(build), "--headless", "--", *args],
                cwd=build.parent,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                timeout=START_TIMEOUT_S,
                check=False,
            )
        except subprocess.TimeoutExpired as error:
            raise DebugError(
                "start_timeout", f"the build still ran after {START_TIMEOUT_S} s"
            ) from error
        output = done.stdout.decode("utf-8", errors="replace")
        return output if done.returncode == 0 else f"{output}\nERROR: exit {done.returncode}\n"


def _expected(project: Path) -> Iterator[str]:
    """Project files a playtest build has to carry; C# sources of the addon are compiled."""
    for top in (RUNTIME, ADAPTERS):
        for folder, folders, names in os.walk(project / top):
            if ".gdignore" in names:
                folders.clear()
                continue
            folders[:] = [name for name in folders if not name.startswith(".")]
            for name in sorted(names):
                compiled = top == RUNTIME and name.endswith(".cs")
                if not (compiled or name.startswith(".") or name.endswith((".uid", ".import"))):
                    yield (Path(folder) / name).relative_to(project).as_posix()


def _packed(path: str, pack: Pack) -> bool:
    return any(path + suffix in pack.files for suffix in ("", ".remap", ".import"))


def _assembly(name: str, out: Path, pack: Pack) -> bytes | None:
    if beside := next(out.rglob(name), None):
        return beside.read_bytes()
    inside = next((path for path in pack.files if Path(path).name == name), None)
    return None if inside is None else pack.read(inside)
