"""Files and settings the in-game debug addon lives in, read the way Godot reads them."""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

from godotkit.contracts import Contract

DATA = Path(__file__).resolve().parents[2] / "data"
ADDON = "addons/godot_debug"
BOOT = f"{ADDON}/boot.gd"
RUNTIME = f"{ADDON}/runtime"
ADAPTERS = "debug"
# Indexed by whether the game has C#.
ADAPTER_FILES = ("debug_adapter.gd", "DebugAdapter.cs")
AUTOLOAD = f'"*res://{BOOT}"'
REPORT = "addons/godot_report/report.gd"
PATTERNS = (f"{RUNTIME}/*", f"{ADAPTERS}/*")
FEATURE, REPORT_FEATURE = "godot_debug", "godot_report"
KIT_CONFIG = "godotkit.json"
PREVIEW = "manifest.json"
TOOLS = frozenset(
    {
        "tool:menu",
        "tool:console",
        "tool:hud",
        "tool:spikes",
        "tool:inspector",
        "tool:draw",
        "tool:rendering",
        "tool:time",
        "tool:state",
        "tool:balance",
        "tool:stress",
        "tool:reports",
        "tool:audio",
    }
)
# Checked in every project, whatever its own list names.
ALWAYS = ("tool:menu", "tool:console")
# Actions the addon registers itself, so they do not prove that a game adopted it.
BUILT_IN = frozenset(
    {
        "ai.navigation",
        "balance.compare",
        "balance.export",
        "balance.revert",
        "bookmark.delete",
        "bookmark.list",
        "bookmark.load",
        "bookmark.record",
        "bookmark.save",
        "bookmark.stop",
        "draw.clear",
        "draw.line",
        "draw.rect",
        "hud.budget",
        "hud.toggle",
        "inspect.entities",
        "inspect.node",
        "inspect.tree",
        "metrics.snapshot",
        "physics.collision",
        "physics.stats",
        "render.mode",
        "render.particles",
        "render.shadows",
        "report.history",
        "report.mark",
        "report.open",
        "spikes.clear",
        "spikes.list",
        "spikes.threshold",
        "stress.cancel",
        "stress.ramp",
        "stress.status",
        "time.pause",
        "time.resume",
        "time.scale",
        "time.step",
    }
)
_ACTION = re.compile(r"[A-Za-z_]\w*(?:\.\w+)*", re.ASCII)
_SECTION = re.compile(r"\[([^\]\n]+)\][ \t]*$")
_KEY = re.compile(r"([^\s=;\[][^=\n]*?)[ \t]*=[ \t]*")
_BEGIN, _END = "<!-- godot-debug:begin -->", "<!-- godot-debug:end -->"
_BLOCK = re.compile(rf"[ \t]*{re.escape(_BEGIN)}.*?{re.escape(_END)}\n?", re.S)
# Unset means public outside the editor's Debug build, so a mistake leaves the tools out.
CSPROJ_BLOCK = f"""  {_BEGIN}
  <PropertyGroup Condition="'$(GodotDebugTools)' == '' and '$(Configuration)' == 'Debug'">
    <GodotDebugTools>true</GodotDebugTools>
  </PropertyGroup>
  <PropertyGroup Condition="'$(GodotDebugTools)' == 'true'">
    <DefineConstants>$(DefineConstants);GODOT_DEBUG_TOOLS</DefineConstants>
  </PropertyGroup>
  <ItemGroup Condition="'$(GodotDebugTools)' != 'true'">
    <Compile Remove="{ADDON}/**/*.cs;{ADAPTERS}/**/*.cs" />
  </ItemGroup>
  {_END}
"""


class DebugError(ValueError):
    """A refusal with a stable reason code beside its explanation."""

    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(f"{reason}: {detail}")
        self.reason = reason
        self.detail = detail


@dataclass(frozen=True)
class _Entry:
    section: str
    key: str
    start: int
    end: int


class Cfg:
    """A Godot ConfigFile edited in place; strings and brackets may span lines."""

    def __init__(self, text: str, name: str) -> None:
        self.text = text
        self._name = name
        self._scan()

    def _scan(self) -> None:
        self._entries: dict[tuple[str, str], _Entry] = {}
        self._headers: dict[str, int] = {}
        section, position = "", 0
        while position < len(self.text):
            line_end = self.text.find("\n", position)
            line_end = len(self.text) if line_end < 0 else line_end
            if header := _SECTION.match(self.text, position, line_end):
                section = header[1]
                if section in self._headers:
                    raise DebugError("bad_config", f"{self._name} repeats [{section}]")
                self._headers[section] = line_end
            elif key := _KEY.match(self.text, position, line_end):
                line_end = self._value_end(key.end())
                if (section, key[1]) in self._entries:
                    raise DebugError("bad_config", f"{self._name} repeats [{section}] {key[1]}")
                self._entries[section, key[1]] = _Entry(section, key[1], key.end(), line_end)
            position = line_end + 1

    def _value_end(self, start: int) -> int:
        depth, quoted, position = 0, False, start
        while position < len(self.text):
            char = self.text[position]
            if quoted:
                if char == "\\":
                    position += 1
                elif char == '"':
                    quoted = False
            elif char == '"':
                quoted = True
            elif char in "[{(":
                depth += 1
            elif char in "]})":
                depth -= 1
            elif char == "\n" and depth <= 0:
                return position
            position += 1
        if quoted or depth > 0:
            raise DebugError("bad_config", f"{self._name} has an unfinished value")
        return len(self.text)

    def sections(self) -> list[str]:
        return list(self._headers)

    def get(self, section: str, key: str) -> str | None:
        entry = self._entries.get((section, key))
        return None if entry is None else self.text[entry.start : entry.end].strip()

    def string(self, section: str, key: str) -> str:
        """The text of a quoted value, empty when the key is absent."""
        raw = self.get(section, key)
        if raw is None:
            return ""
        try:
            value = json.loads(raw, strict=False)
        except json.JSONDecodeError as error:
            raise DebugError("bad_config", f"{self._name} [{section}] {key}: {error}") from error
        if not isinstance(value, str):
            raise DebugError("bad_config", f"{self._name} [{section}] {key} is not text")
        return value

    def set(self, section: str, key: str, value: str) -> None:
        entry = self._entries.get((section, key))
        inside = [item for item in self._entries.values() if item.section == section]
        if entry is not None:
            self._splice(entry.start, entry.end, value)
        elif inside:
            self._splice(inside[-1].end, inside[-1].end, f"\n{key}={value}")
        elif section in self._headers:
            end = self._headers[section]
            self._splice(end, end, f"\n\n{key}={value}")
        else:
            self.text = self.text.rstrip("\n") + f"\n\n[{section}]\n\n{key}={value}\n"
        self._scan()

    def _splice(self, start: int, end: int, value: str) -> None:
        self.text = self.text[:start] + value + self.text[end:]


@dataclass(frozen=True)
class Preset:
    section: str
    name: str
    platform: str
    features: tuple[str, ...]
    include: tuple[str, ...]
    exclude: tuple[str, ...]

    @property
    def playtest(self) -> bool:
        return FEATURE in self.features


def read_presets(cfg: Cfg) -> list[Preset]:
    found = []
    for section in cfg.sections():
        if not re.fullmatch(r"preset\.\d+", section):
            continue
        lists = [
            tuple(part.strip() for part in cfg.string(section, key).split(",") if part.strip())
            for key in ("custom_features", "include_filter", "exclude_filter")
        ]
        name, platform = cfg.string(section, "name"), cfg.string(section, "platform")
        found.append(Preset(section, name, platform, *lists))
    names = [preset.name for preset in found]
    if repeated := sorted({name for name in names if names.count(name) > 1}):
        raise DebugError("bad_config", f"export_presets.cfg repeats the presets {repeated}")
    return found


def load_presets(root: Path) -> list[Preset]:
    path = root / "export_presets.cfg"
    return read_presets(Cfg(read_text(path)[0], path.name)) if path.is_file() else []


def hiding(filters: Iterable[str], files: Iterable[str]) -> list[str]:
    """Filters that match one of the files, as Godot's case-insensitive String.matchn does."""
    names = list(files)
    return [item for item in filters if any(_matches(item, name) for name in names)]


def _matches(pattern: str, path: str) -> bool:
    parts = {"*": ".*", "?": "[^.]"}
    regex = "".join(parts.get(char, re.escape(char)) for char in pattern)
    return any(re.fullmatch(regex, name, re.I | re.S) for name in (path, f"res://{path}"))


def bare(pattern: str) -> str:
    return pattern.removeprefix("res://")


def sources(managed: bool) -> dict[str, Path]:
    """Installed path of every addon script this plugin ships, with the file it comes from."""
    files = sorted((DATA / "debug").glob("*.gd"))
    if managed:
        files += sorted((DATA / "debug").glob("*.cs"))
    if DATA / "debug/boot.gd" not in files:
        raise DebugError("addon_incomplete", f"no boot.gd in {DATA / 'debug'}")
    return {BOOT if f.name == "boot.gd" else f"{RUNTIME}/{f.name}": f for f in files}


def shipped() -> dict[str, list[str]]:
    path = DATA / "shipped.json"
    found: dict[str, list[str]] = json.loads(path.read_text()) if path.is_file() else {}
    return found


def tool_files(root: Path, managed: bool) -> list[str]:
    """What a playtest export has to contain: the addon and everything under debug/."""
    found = set(sources(managed))
    written = any((root / ADAPTERS / name).is_file() for name in ADAPTER_FILES)
    if not written:
        found.add(f"{ADAPTERS}/{ADAPTER_FILES[managed]}")
    for folder, _, names in os.walk(root / ADAPTERS):
        found.update((Path(folder) / name).relative_to(root).as_posix() for name in names)
    return sorted(found)


def read_text(path: Path) -> tuple[str, str]:
    """A file's text with LF endings, and the line ending to write back."""
    try:
        text = path.read_bytes().decode("utf-8")
    except UnicodeDecodeError as error:
        raise DebugError("bad_config", f"{path} is not UTF-8: {error}") from error
    windows = "\r\n" in text and text.count("\n") == text.count("\r\n")
    return (text.replace("\r\n", "\n"), "\r\n") if windows else (text, "\n")


def find_csproj(root: Path, settings: Cfg) -> Path | None:
    """The project file Godot builds, None for a game without C#."""
    name = settings.string("dotnet", "project/assembly_name")
    if name and (named := root / f"{name}.csproj").is_file():
        return named
    found = sorted(root.glob("*.csproj"))
    if len(found) > 1:
        names = [path.name for path in found]
        raise DebugError("ambiguous_csproj", f"set dotnet/project/assembly_name to one of {names}")
    return found[0] if found else None


def with_block(text: str, name: str) -> str:
    """The project file with the current marked block as its last element."""
    if text.count(_BEGIN) != text.count(_END) or text.count(_BEGIN) > 1:
        raise DebugError("bad_csproj", f"{name} has a damaged godot-debug block")
    rest = _BLOCK.sub("", text)
    if "<GodotDebugTools" in rest:
        raise DebugError("property_in_use", f"{name} sets GodotDebugTools outside the block")
    head, closing, tail = rest.rpartition("</Project>")
    if not closing:
        raise DebugError("bad_csproj", f"{name} has no closing </Project>")
    return f"{head.rstrip()}\n{CSPROJ_BLOCK}{closing}{tail}"


def read_kit_config(root: Path) -> dict[str, object]:
    path = root / KIT_CONFIG
    if not path.is_file():
        return {}
    try:
        data = json.loads(read_text(path)[0])
    except json.JSONDecodeError as error:
        raise DebugError("bad_config", f"{KIT_CONFIG}: {error}") from error
    if not isinstance(data, dict) or not isinstance(data.get("debug", {}), dict):
        raise DebugError("bad_config", f"{KIT_CONFIG} and its debug section must be objects")
    return data


def checked_required(names: object) -> list[str]:
    """A list of tool and action IDs with at least one that the game itself has to provide."""
    if not isinstance(names, list) or not all(isinstance(name, str) for name in names):
        raise DebugError("bad_required", f"debug.required must list action IDs, got {names!r}")
    for name in names:
        if name not in TOOLS and not _ACTION.fullmatch(name):
            raise DebugError("bad_required", f"{name!r} is no action ID or built-in tool")
    if all(name in TOOLS or name in BUILT_IN for name in names):
        raise DebugError("missing_game_action", "name at least one action of the game's own")
    return list(dict.fromkeys(names))


def foreign_debug_files(root: Path) -> Iterator[str]:
    """Anything in a debug folder that is not a complete, unchanged sound preview."""
    # Export filters ignore case, so Debug/ would be stripped from public builds as well.
    for folder in sorted(path for path in root.iterdir() if path.name.lower() == ADAPTERS):
        if folder.name != ADAPTERS or folder.is_symlink() or not folder.is_dir():
            yield folder.name
            continue
        for entry in sorted(folder.iterdir()):
            if entry.name != "audio" or entry.is_symlink() or not entry.is_dir():
                yield entry.relative_to(root).as_posix()
                continue
            for cue in sorted(entry.iterdir()):
                if cue.is_symlink() or not _is_preview(cue):
                    yield cue.relative_to(root).as_posix()


def _is_preview(bundle: Path) -> bool:
    manifest = bundle / PREVIEW
    entries = list(bundle.rglob("*"))
    if any(path.is_symlink() for path in (manifest, *entries)) or not manifest.is_file():
        return False
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except ValueError:
        return False
    # The contract limits file names to <variant>/<n>.audio, so none can leave the bundle.
    if Contract.load("audio-preview").errors(data):
        return False
    rows = [row for variant in data["variants"].values() for row in variant["files"]]
    hashes = {bundle / row["file"]: row["sha256"] for row in rows}
    if {path for path in entries if not path.is_dir()} != {manifest, *hashes}:
        return False
    return all(
        hashlib.sha256(path.read_bytes()).hexdigest() == digest for path, digest in hashes.items()
    )
