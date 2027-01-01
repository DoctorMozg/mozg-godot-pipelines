"""audiokit preview: two registered versions of a cue become one verified A/B bundle."""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest
from audiofixtures import RATE, Doc, audio_project, cue_doc, imported, ogg_bytes, sheet_doc, tone
from audiofixtures import write as write_json
from audiokit.cli import EXIT_OK, EXIT_REFUSED, main
from audiokit.contracts import Contract

OLD, NEW, THIRD = (f"01K00000000000000000000{n}" for n in ("AAA", "BBB", "CCC"))
ASSETKIT = """
import json, os, sys
from pathlib import Path
state = json.loads((Path(os.environ["STUB_STATE"]) / "status.json").read_text())
assert sys.argv[1] == "status", sys.argv
print(json.dumps({"ok": True, **state[sys.argv[2]]}))
"""


@dataclass
class Registry:
    """Version records as assetkit writes them, and the status a stand-in assetkit reports."""

    project: Path
    state: Path

    def version(self, version: str, files: dict[str, Path], asset: str = "click-a1b2") -> None:
        entries = [
            {
                "role": role,
                "path": path.relative_to(self.project).as_posix(),
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                "bytes": path.stat().st_size,
                "storage": "staging",
            }
            for role, path in files.items()
        ]
        self.record(version, entries, asset)

    def record(self, version: str, entries: list[Doc], asset: str = "click-a1b2") -> None:
        folder = f"registry/assets/audio/{asset}"
        doc = {"schema": "asset-version/1", "id": version, "asset_id": asset, "files": entries}
        write_json(self.project, f"{folder}/versions/{version}.json", doc)

    def status(self, current: str, pruned: str | None = None, kind: str = "audio") -> None:
        events = [{"type": "prune", "version_id": pruned}] if pruned else []
        row = {"kind": kind, "current_version": current}
        write_json(self.state, "status.json", {"click-a1b2": {"assets": [row], "events": events}})

    def staged(self, name: str, hz: float, seconds: float = 0.05) -> Path:
        return tone(self.project / "registry/staging/click-a1b2" / name, seconds, hz=hz)


@pytest.fixture
def registry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Registry:
    """A project whose ui_click has an older and a current version, two different tones."""
    project, state = tmp_path / "game", tmp_path / "stub"
    project.mkdir()
    state.mkdir()
    (project / "project.godot").write_text("config_version=5\n", encoding="utf-8")
    script = state / "assetkit"
    script.write_text(f"#!{sys.executable}\n{ASSETKIT}", encoding="utf-8")
    script.chmod(0o755)
    monkeypatch.setenv("ASSETKIT", str(script))
    monkeypatch.setenv("STUB_STATE", str(state))
    audio_project(project)
    cues(project, ui_click=cue_doc(asset="click-a1b2"))
    made = Registry(project, state)
    made.version(OLD, {"main": made.staged("old/ui_click.wav", 440)})
    made.version(NEW, {"main": made.staged("new/ui_click.wav", 880)})
    made.status(NEW)
    return made


def cues(project: Path, **docs: Doc) -> None:
    write_json(project, "audio/cues.json", sheet_doc(**docs))


@dataclass
class Preview:
    project: Path
    capsys: pytest.CaptureFixture[str]

    def __call__(self, *args: str, cue: str = "ui_click") -> tuple[int, Doc]:
        versions = args or (OLD, NEW)
        command = ["--project", str(self.project), "preview", cue, "--versions", *versions]
        code = main(command)
        return code, json.loads(self.capsys.readouterr().out)

    def refused(self, *args: str) -> str:
        code, out = self(*args)
        assert (code, out["reason"]) == (EXIT_REFUSED, "refused"), out
        return str(out["detail"])

    def manifest(self, cue: str = "ui_click") -> Doc:
        path = self.project / f"debug/audio/{cue}/manifest.json"
        doc: Doc = json.loads(path.read_text(encoding="utf-8"))
        assert Contract.load("audio-preview").errors(doc) == []
        return doc


@pytest.fixture
def preview(registry: Registry, capsys: pytest.CaptureFixture[str]) -> Preview:
    return Preview(registry.project, capsys)


class TestBundle:
    def test_copies_both_versions_and_names_the_current_one(
        self, registry: Registry, preview: Preview
    ) -> None:
        code, out = preview()
        assert (code, out["folder"], out["warnings"]) == (EXIT_OK, "debug/audio/ui_click", [])
        assert out["variants"] == {"A": OLD, "B": NEW}
        doc = preview.manifest()
        assert (doc["asset"], doc["bus"], doc["gain_db"]) == ("click-a1b2", "UI", -5)
        assert doc["current_version"] == NEW
        for variant, folder in (("A", "old"), ("B", "new")):
            entry = doc["variants"][variant]["files"][0]
            source = registry.project / f"registry/staging/click-a1b2/{folder}/ui_click.wav"
            copy = registry.project / "debug/audio/ui_click" / entry["file"]
            assert copy.read_bytes() == source.read_bytes()
            assert entry["sha256"] == hashlib.sha256(source.read_bytes()).hexdigest()
            assert entry["source_path"] == source.relative_to(registry.project).as_posix()
            assert (entry["format"], entry["rate"]) == ("wav", RATE)

    def test_two_cues_side_by_side_and_another_folder(
        self, registry: Registry, preview: Preview
    ) -> None:
        tone(registry.project / "audio/ui/ui_back.wav")
        back = cue_doc(asset="click-a1b2", files=["audio/ui/ui_back.wav"])
        cues(registry.project, ui_click=cue_doc(asset="click-a1b2"), ui_back=back)
        assert preview()[0] == preview(cue="ui_back")[0] == EXIT_OK
        folder = registry.project / "debug/audio"
        assert sorted(p.name for p in folder.iterdir()) == ["ui_back", "ui_click"]
        code, out = preview(OLD, NEW, "--out", "listen")
        assert (code, out["folder"]) == (EXIT_OK, "listen/ui_click")
        assert "outside debug/" in out["warnings"][0]

    def test_variations_keep_the_recorded_order(self, registry: Registry, preview: Preview) -> None:
        names = ["ui_click_2", "ui_click_10"]
        for name in names:
            tone(registry.project / f"audio/ui/{name}.wav")
        (registry.project / "audio/ui/ui_click.wav").unlink()
        files = [f"audio/ui/{name}.wav" for name in names]
        cues(registry.project, ui_click=cue_doc(asset="click-a1b2", files=files))
        takes = {name: registry.staged(f"third/{name}.wav", 300) for name in names}
        takes["source"] = registry.staged("third/session.wav", 200)
        registry.version(THIRD, takes)
        code, out = preview(THIRD, NEW)
        entries = preview.manifest()["variants"]["A"]["files"]
        assert [(e["role"], e["file"]) for e in entries] == [
            ("ui_click_2", "A/1.audio"),
            ("ui_click_10", "A/2.audio"),
        ]
        assert (code, out["warnings"]) == (EXIT_OK, ["A has 2 files and B has 1"])

    def test_writes_nothing_to_the_registry(self, registry: Registry, preview: Preview) -> None:
        def snapshot() -> dict[str, bytes]:
            root = registry.project / "registry"
            return {str(p): p.read_bytes() for p in root.rglob("*") if p.is_file()}

        before = snapshot()
        assert preview()[0] == EXIT_OK
        assert snapshot() == before


class TestLoaderSettings:
    def test_wav_uses_the_shipped_import_and_the_cue_loop(
        self, registry: Registry, preview: Preview
    ) -> None:
        shipped = imported(registry.project, "audio/ui/ui_click.wav")
        text = shipped.read_text().replace("compress/mode=2", "compress/mode=0")
        shipped.write_text(text.replace("force/mono=false", "force/mono=true"))
        loop = {"mode": "pingpong", "begin_s": 0.01, "end_s": 0.04}
        cues(registry.project, ui_click=cue_doc(asset="click-a1b2", loop=loop))
        assert preview()[0] == EXIT_OK
        settings = preview.manifest()["variants"]["A"]["files"][0]["import"]
        assert settings == {
            "force/8_bit": False,
            "force/mono": True,
            "force/max_rate": False,
            "force/max_rate_hz": 44100,
            "edit/trim": False,
            "edit/normalize": False,
            "edit/loop_mode": 3,
            "edit/loop_begin": 480,
            "edit/loop_end": 1920,
            "compress/mode": 0,
        }

    def test_wav_without_an_import_uses_godot_defaults(self, preview: Preview) -> None:
        assert preview()[0] == EXIT_OK
        settings = preview.manifest()["variants"]["B"]["files"][0]["import"]
        assert (settings["compress/mode"], settings["edit/loop_mode"]) == (2, 1)
        assert (settings["edit/loop_end"], len(settings)) == (-1, 10)

    def test_ogg_loops_to_the_end_and_warns_about_end_s(
        self, registry: Registry, preview: Preview
    ) -> None:
        path = registry.project / "registry/staging/click-a1b2/ogg/ui_click.ogg"
        path.parent.mkdir(parents=True)
        path.write_bytes(ogg_bytes(seconds=1.5))
        registry.version(THIRD, {"main": path})
        loop = {"mode": "forward", "begin_s": 0.01, "end_s": 0.04}
        cues(registry.project, ui_click=cue_doc(asset="click-a1b2", loop=loop))
        code, out = preview(THIRD, NEW)
        entry = preview.manifest()["variants"]["A"]["files"][0]
        assert (code, entry["format"]) == (EXIT_OK, "ogg")
        assert entry["import"] == {"loop": True, "loop_offset": 0.01}
        assert out["warnings"] == ["A/1.audio loops to its end: ogg ignores end_s"]

    def test_loop_past_the_end_is_refused(self, registry: Registry, preview: Preview) -> None:
        loop = {"mode": "forward", "end_s": 2.0}
        cues(registry.project, ui_click=cue_doc(asset="click-a1b2", loop=loop))
        assert "loop ends at 2.0 s, past its 0.05 s" in preview.refused()


class TestRefusals:
    def test_versions(self, registry: Registry, preview: Preview) -> None:
        assert "register it with audiokit register" in preview.refused(OLD, THIRD)
        assert "are the same version" in preview.refused(OLD, OLD)
        registry.version(THIRD, {"main": registry.staged("x/boom.wav", 100)}, asset="boom-c3d4")
        assert "belongs to boom-c3d4, not click-a1b2" in preview.refused(OLD, THIRD)
        registry.status(NEW, pruned=OLD)
        assert f"{OLD} was pruned" in preview.refused()
        assert not (registry.project / "debug").exists()

    def test_a_version_id_is_not_a_path(self, preview: Preview) -> None:
        assert "is not a version id" in preview.refused("../../asset", NEW)

    def test_files(self, registry: Registry, preview: Preview, tmp_path: Path) -> None:
        old = registry.project / "registry/staging/click-a1b2/old/ui_click.wav"
        tone(old, hz=500)
        assert "does not match the sha256" in preview.refused()
        old.unlink()
        assert "is gone" in preview.refused()
        outside = tone(tmp_path / "outside.wav")
        digest = hashlib.sha256(outside.read_bytes()).hexdigest()
        entry = {"role": "main", "path": "../outside.wav", "sha256": digest, "storage": "staging"}
        registry.record(OLD, [entry])
        assert "outside the project" in preview.refused()
        registry.record(OLD, [entry | {"path": "registry/cover.png"}])
        assert "holds no audio file" in preview.refused()

    def test_cue(self, registry: Registry, preview: Preview) -> None:
        cues(registry.project, ui_click=cue_doc())
        assert "has no asset" in preview.refused()
        cues(registry.project, ui_click=cue_doc(asset="click-a1b2", bus="Nope"))
        assert "fails lint" in preview.refused()
        cues(registry.project, ui_click=cue_doc(asset="click-a1b2"))
        registry.status(NEW, kind="image")
        assert "holds image files, not audio" in preview.refused()


class TestReplacement:
    def test_an_untouched_bundle_is_replaced_whole(
        self, registry: Registry, preview: Preview
    ) -> None:
        assert preview()[0] == EXIT_OK
        assert preview(NEW, OLD)[0] == EXIT_OK
        assert preview.manifest()["variants"]["A"]["version_id"] == NEW
        assert [p.name for p in (registry.project / "debug/audio").iterdir()] == ["ui_click"]

    @pytest.mark.parametrize("edit", ["changed", "added", "missing", "escaping", "foreign"])
    def test_an_edited_bundle_is_kept(
        self, registry: Registry, preview: Preview, edit: str
    ) -> None:
        assert preview()[0] == EXIT_OK
        folder = registry.project / "debug/audio/ui_click"
        manifest = folder / "manifest.json"
        if edit == "changed":
            (folder / "A/1.audio").write_bytes(b"mine")
        elif edit == "added":
            (folder / "notes.txt").write_text("mine")
        elif edit == "missing":
            (folder / "B/1.audio").unlink()
        elif edit == "escaping":
            manifest.write_text(manifest.read_text().replace("A/1.audio", "A/../../1.audio"))
        else:
            manifest.write_text("{}")
        before = {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()}
        assert "was edited" in preview.refused(NEW, OLD)
        assert {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()} == before

    def test_a_linked_target_is_refused(
        self, registry: Registry, preview: Preview, tmp_path: Path
    ) -> None:
        assert preview()[0] == EXIT_OK
        folder = registry.project / "debug/audio/ui_click"
        shutil.move(folder, tmp_path / "elsewhere")
        folder.symlink_to(tmp_path / "elsewhere")
        assert "is a link" in preview.refused()

    def test_a_failed_swap_restores_the_old_bundle(
        self, registry: Registry, preview: Preview, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        assert preview()[0] == EXIT_OK
        rename = Path.rename

        def fail_into_place(self: Path, target: Path) -> Path:
            if self.name == "new":
                raise OSError("disk full")
            return rename(self, target)

        monkeypatch.setattr(Path, "rename", fail_into_place)
        assert "disk full" in preview.refused(NEW, OLD)
        assert preview.manifest()["variants"]["A"]["version_id"] == OLD
        assert [p.name for p in (registry.project / "debug/audio").iterdir()] == ["ui_click"]
