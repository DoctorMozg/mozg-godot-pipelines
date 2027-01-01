"""Two registered versions of a cue, copied into one folder the running game can play."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path

from audiokit.contracts import Contract
from audiokit.headers import HeaderError, read_info
from audiokit.kits import Kit
from audiokit.loops import import_values, read_import
from audiokit.records import EXTENSIONS, CueSheet, Json, RecordsError

log = logging.getLogger(__name__)

PREVIEW_DIR = Path("debug") / "audio"
MANIFEST = "manifest.json"
_VERSION_ID = re.compile(r"[0-9A-HJKMNP-TV-Z]{26}")
# Roles of files kept beside a sound that the cue never plays.
SIDE_ROLES = frozenset({"source", "preview", "prompt"})
# ResourceImporterWAV's own defaults (class docs, Godot 4.7.2, 2027-01-01).
WAV_DEFAULTS: dict[str, Json] = {
    "force/8_bit": False,
    "force/mono": False,
    "force/max_rate": False,
    "force/max_rate_hz": 44100,
    "edit/trim": False,
    "edit/normalize": False,
    "edit/loop_mode": 0,
    "edit/loop_begin": 0,
    "edit/loop_end": -1,
    "compress/mode": 2,
}


@dataclass(frozen=True)
class PreviewRequest:
    cue: str
    versions: tuple[str, str]
    out: Path | None = None


@dataclass(frozen=True)
class Source:
    """One verified registry file and its manifest entry."""

    data: bytes
    entry: dict[str, Json]


def check_versions(first: str, second: str) -> None:
    if first == second:
        raise RecordsError(f"A and B are the same version, {first}")


class Preview:
    """Builds the bundle; the registry is only read and no decision is written."""

    def __init__(self, sheet: CueSheet, kit: Kit, ffprobe: str | None) -> None:
        self.sheet, self.kit, self.ffprobe = sheet, kit, ffprobe
        self.project = sheet.project
        self.warnings: list[str] = []

    def run(self, request: PreviewRequest) -> dict[str, Json]:
        cue = self.sheet.linted(request.cue)
        asset = cue.get("asset")
        if not isinstance(asset, str):
            raise RecordsError(f"cue {request.cue} has no asset; run audiokit register first")
        first, second = request.versions
        check_versions(first, second)
        records = {"A": self._record(asset, first), "B": self._record(asset, second)}
        current = self._current(asset, request.versions)
        self.warnings = []
        sources = {name: self._sources(name, record, cue) for name, record in records.items()}
        counts = {name: len(files) for name, files in sources.items()}
        if counts["A"] != counts["B"]:
            self.warnings.append(f"A has {counts['A']} files and B has {counts['B']}")
        manifest = {
            "schema": "audio-preview/1",
            "cue": request.cue,
            "asset": asset,
            "bus": cue["bus"],
            "gain_db": cue.get("gain_db", 0),
            "loop": _loop(cue),
            "current_version": current,
            "variants": {
                name: {"version_id": record["id"], "files": [s.entry for s in sources[name]]}
                for name, record in records.items()
            },
        }
        errors = Contract.load("audio-preview").errors(manifest)
        if errors:
            raise RecordsError(f"the bundle breaks its contract: {'; '.join(errors)}")
        target = self._target(request)
        _swap(target, manifest, [s for files in sources.values() for s in files])
        log.info("preview of %s: A %s, B %s in %s", request.cue, first, second, target)
        return {
            "cue": request.cue,
            "asset": asset,
            "folder": self._shown(target),
            "current_version": current,
            "variants": {"A": first, "B": second},
            "files": counts,
            "warnings": self.warnings,
        }

    def _record(self, asset: str, version: str) -> Json:
        if not _VERSION_ID.fullmatch(version):
            raise RecordsError(f"{version!r} is not a version id")
        found = sorted(self.project.glob(f"registry/assets/*/*/versions/{version}.json"))
        if not found:
            raise RecordsError(
                f"{version} is not a version of {asset}; register it with audiokit register"
            )
        try:
            record = json.loads(found[0].read_text(encoding="utf-8"))
        except ValueError as error:
            raise RecordsError(f"{found[0]} is not valid JSON: {error}") from error
        if record["asset_id"] != asset:
            raise RecordsError(f"{version} belongs to {record['asset_id']}, not {asset}")
        return record

    def _current(self, asset: str, versions: tuple[str, str]) -> str:
        status = self.kit.run("status", asset, "--project", str(self.project))
        row = status["assets"][0]
        if row.get("kind") != "audio":
            raise RecordsError(f"asset {asset} holds {row.get('kind')} files, not audio")
        pruned = {e["version_id"] for e in status["events"] if e["type"] == "prune"}
        for version in versions:
            if version in pruned:
                raise RecordsError(f"{version} was pruned; its files left the project")
        return str(row["current_version"])

    def _sources(self, variant: str, record: Json, cue: Json) -> list[Source]:
        files = [f for f in record["files"] if Path(f["path"]).suffix.lower() in EXTENSIONS]
        main = [f for f in files if f["role"] == "main"]
        files = main or [f for f in files if f["role"] not in SIDE_ROLES]
        if not files:
            raise RecordsError(f"{record['id']} holds no audio file the cue could play")
        return [
            self._source(f"{variant}/{number}.audio", file, cue, number - 1)
            for number, file in enumerate(files, start=1)
        ]

    def _source(self, name: str, file: Json, cue: Json, index: int) -> Source:
        recorded = str(file["path"])
        path = (self.project / recorded).resolve()
        if not path.is_relative_to(self.project):
            raise RecordsError(f"{recorded} is outside the project")
        if not path.is_file():
            raise RecordsError(f"{recorded} is gone; the version cannot be played")
        data = path.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        if digest != file["sha256"]:
            raise RecordsError(f"{recorded} does not match the sha256 its version recorded")
        suffix = path.suffix.lower()
        rate = self._rate(path, cue)
        if suffix != ".wav" and "end_s" in _loop(cue):
            self.warnings.append(f"{name} loops to its end: {suffix[1:]} ignores end_s")
        entry = {
            "role": file["role"],
            "file": name,
            "source_path": recorded,
            "format": suffix[1:],
            "sha256": digest,
            "rate": rate,
            "import": self._settings(cue, index, suffix, rate),
        }
        return Source(data, entry)

    def _rate(self, path: Path, cue: Json) -> int | None:
        if path.suffix.lower() == ".mp3" and self.ffprobe is None:
            self.warnings.append(f"{path.name}: rate and loop points unchecked without ffprobe")
            return None
        try:
            info = read_info(path, self.ffprobe)
        except HeaderError as error:
            raise RecordsError(str(error)) from error
        loop, length = _loop(cue), info.duration_s
        begin, end = loop.get("begin_s", 0), loop.get("end_s", 0)
        if loop["mode"] != "none" and begin >= length:
            raise RecordsError(f"{path.name}: loop begins at {begin} s, past its {length:g} s")
        # Half a frame of slack, so an end written at the file's own length passes.
        if path.suffix.lower() == ".wav" and end > length + 0.5 / info.rate:
            raise RecordsError(f"{path.name}: loop ends at {end} s, past its {length:g} s")
        return info.rate

    def _settings(self, cue: Json, index: int, suffix: str, rate: int | None) -> dict[str, Json]:
        # Ogg and MP3 loop in seconds, so an unknown rate changes nothing for them.
        wanted = {k: json.loads(v) for k, v in import_values(cue, rate or 0, suffix).items()}
        if suffix != ".wav":
            return {"loop": wanted["loop"], "loop_offset": wanted.get("loop_offset", 0)}
        wanted.pop("force/8_bit")
        return WAV_DEFAULTS | self._shipped(cue, index) | wanted

    def _shipped(self, cue: Json, index: int) -> dict[str, Json]:
        """The importer settings of the cue file this one would replace."""
        files = cue["files"]
        path = self.project / f"{files[min(index, len(files) - 1)]}.import"
        if not path.name.lower().endswith(".wav.import") or not path.is_file():
            return {}
        params = read_import(path)
        try:
            return {key: json.loads(params[key]) for key in WAV_DEFAULTS if key in params}
        except ValueError as error:
            raise RecordsError(f"{path} has a setting audiokit cannot read: {error}") from error

    def _target(self, request: PreviewRequest) -> Path:
        # A relative folder counts from the project, as the default one does.
        root = (self.project / (request.out or PREVIEW_DIR)).resolve()
        if not root.is_relative_to(self.project):
            if request.out is None:
                raise RecordsError(f"{PREVIEW_DIR} leads outside the project")
        elif not root.is_relative_to(self.project / "debug"):
            self.warnings.append(f"{self._shown(root)} is outside debug/, which exports exclude")
        target = root / request.cue
        if target.is_symlink():
            raise RecordsError(f"{target} is a link; remove it first")
        if target.exists() and not _untouched(target):
            raise RecordsError(f"{target} was edited since it was made; move it aside first")
        return target

    def _shown(self, path: Path) -> str:
        inside = path.is_relative_to(self.project)
        return path.relative_to(self.project).as_posix() if inside else str(path)


def _loop(cue: Json) -> dict[str, Json]:
    loop = cue.get("loop", {"mode": "none"})
    return {k: loop[k] for k in ("mode", "begin_s", "end_s") if loop.get(k) is not None}


def _untouched(folder: Path) -> bool:
    """True when the folder holds exactly the files its manifest lists, with their hashes."""
    try:
        manifest = json.loads((folder / MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if Contract.load("audio-preview").errors(manifest):
        return False
    entries = [f for v in manifest["variants"].values() for f in v["files"]]
    listed = {f["file"]: f["sha256"] for f in entries}
    found = {p.relative_to(folder).as_posix(): p for p in folder.rglob("*") if not p.is_dir()}
    if found.keys() != listed.keys() | {MANIFEST}:
        return False
    return all(
        hashlib.sha256(found[name].read_bytes()).hexdigest() == sha for name, sha in listed.items()
    )


def _swap(target: Path, manifest: Json, sources: list[Source]) -> None:
    """Builds the folder beside the target and moves it in whole, or leaves the old one."""
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=f".{target.name}-", dir=target.parent) as scratch:
            built, old = Path(scratch) / "new", Path(scratch) / "old"
            for source in sources:
                path = built / source.entry["file"]
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(source.data)
            text = json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"
            (built / MANIFEST).write_text(text, encoding="utf-8")
            replaced = target.exists()
            if replaced:
                target.rename(old)
            try:
                built.rename(target)
            except OSError:
                if replaced:
                    old.rename(target)
                raise
    except OSError as error:
        raise RecordsError(f"cannot write {target}: {error}") from error
