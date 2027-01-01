"""All installable files must be recognized when a project upgrades."""

import json
from hashlib import sha256
from pathlib import Path


def test_recognize_shipped_addons() -> None:
    data = Path(__file__).parents[1] / "data"
    shipped = json.loads((data / "shipped.json").read_text())
    for addon in ("report", "debug"):
        for path in (data / addon).iterdir():
            if path.suffix in {".gd", ".cs"}:
                key = path.relative_to(data).as_posix()
                assert sha256(path.read_bytes()).hexdigest() in shipped[key], key
