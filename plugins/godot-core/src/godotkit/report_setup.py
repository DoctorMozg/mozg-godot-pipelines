"""Preview or install the optional in-game report bridge."""

from __future__ import annotations

import argparse
import difflib
import json
import re
import tempfile
from hashlib import sha256
from pathlib import Path

from godotkit.output import EXIT_OK, EXIT_REFUSED, emit

SCRIPT = "addons/godot_report/report.gd"
ASSETS = Path(__file__).resolve().parents[2] / "data/report"
# Hashes of every version ever shipped, by script path under data/.
SHIPPED = ASSETS.parent / "shipped.json"
TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
SECTION = re.compile(r"^\[([^\]\n]+)\][ \t]*$", re.MULTILINE)


def add_setup(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    parser = commands.add_parser("report-setup", help="preview the optional game reporting bridge")
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--project-id", required=True)
    parser.add_argument("--apply", action="store_true")


def _action(key: int, button: int) -> str:
    return (
        '{\n"deadzone": 0.5,\n"events": ['
        f'Object(InputEventKey,"physical_keycode":{key}), '
        f'Object(InputEventJoypadButton,"device":-1,"button_index":{button})]\n'
        "}"
    )


def _settings(text: str, section: str, additions: dict[str, str]) -> str:
    sections = list(SECTION.finditer(text))
    matching = [index for index, entry in enumerate(sections) if entry[1] == section]
    if not matching:
        return (
            text.rstrip("\n")
            + f"\n\n[{section}]\n"
            + "".join(f"{key}={value}\n" for key, value in additions.items())
        )
    if len(matching) != 1:
        raise ValueError(f"project.godot repeats [{section}]")
    index = matching[0]
    end = sections[index + 1].start() if index + 1 < len(sections) else len(text)
    body = text[sections[index].end() : end]
    new_values = []
    for key, value in additions.items():
        existing = list(re.finditer(rf"^{re.escape(key)}[ \t]*=", body, re.MULTILINE))
        if not existing:
            new_values.append(f"{key}={value}\n")
        elif len(existing) != 1 or (
            section != "input" and body[existing[0].end() :].partition("\n")[0].strip() != value
        ):
            raise ValueError(f"project.godot already defines [{section}] {key}")
    if not new_values:
        return text
    return text[:end].rstrip("\n") + "\n\n" + "".join(new_values) + "\n" + text[end:]


def _is_shipped(path: Path) -> bool:
    shipped = json.loads(SHIPPED.read_text(encoding="utf-8"))
    return sha256(path.read_bytes()).hexdigest() in shipped.get(f"report/{path.name}", [])


def _replace(path: Path, original: str, updated: str) -> None:
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as out:
        staged = Path(out.name)
        try:
            out.write(updated)
            out.close()
            staged.chmod(path.stat().st_mode)
            if path.read_text(encoding="utf-8") != original:
                raise ValueError(f"{path.name} changed during setup")
            staged.replace(path)
        finally:
            staged.unlink(missing_ok=True)


def setup(args: argparse.Namespace) -> int:
    try:
        project_id: str = args.project_id
        if not TOKEN.fullmatch(project_id):
            raise ValueError("project ID must be 1 to 64 letters, digits, underscores or hyphens")
        root = args.project.resolve()
        config = root / "project.godot"
        script = root / SCRIPT
        scripts = [script, script.with_name("editor.gd")]
        for path in (config, *scripts, script.parent, script.parent.parent):
            if path.is_symlink():
                raise ValueError(f"setup refuses symlink {path}")
        original = config.read_text()
        files = {path: (ASSETS / path.name).read_text() for path in scripts}
        upgrades = {
            path: path.read_text()
            for path, source in files.items()
            if path.exists() and path.read_text() != source
        }
        for path in upgrades:
            if not _is_shipped(path):
                raise ValueError(f"setup would replace edited file {path}")
        missing = {path: source for path, source in files.items() if not path.exists()}
        updated = _settings(original, "autoload", {"GodotReport": f'"*res://{SCRIPT}"'})
        updated = _settings(updated, "godot_report", {"project_id": f'"{project_id}"'})
        # Godot 4 Key and JoyButton enum values, verified against 4.7.2 on 2027-01-01.
        updated = _settings(
            updated,
            "input",
            {"godot_report_mark": _action(4194339, 8), "godot_report_open": _action(4194340, 7)},
        )
        diff = "".join(
            difflib.unified_diff(
                original.splitlines(keepends=True),
                updated.splitlines(keepends=True),
                fromfile="a/project.godot",
                tofile="b/project.godot",
            )
        )
        if args.apply:
            if missing:
                script.parent.mkdir(parents=True, exist_ok=True)
                for path, source in missing.items():
                    with path.open("x", encoding="utf-8") as stream:
                        stream.write(source)
            for path, previous in upgrades.items():
                _replace(path, previous, files[path])
            if updated != original:
                _replace(config, original, updated)
    except (OSError, ValueError) as error:
        emit({"cmd": "report-setup", "ok": False, "detail": str(error)})
        return EXIT_REFUSED
    emit(
        {
            "cmd": "report-setup",
            "ok": True,
            "applied": args.apply,
            "diff": diff,
            "create": [path.relative_to(root).as_posix() for path in missing],
            "upgrade": [path.relative_to(root).as_posix() for path in upgrades],
            "project_id": project_id,
        }
    )
    return EXIT_OK
