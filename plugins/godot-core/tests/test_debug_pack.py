"""Inspect exported files and managed names without launching Godot."""

import struct
from pathlib import Path

import pytest
from godotkit import debug_config
from godotkit.debug_export import Pack, debug_names


class TestPack:
    @staticmethod
    def write(path: Path, prefix: bytes = b"", flags: int = 2) -> None:
        entries = b"".join(
            struct.pack("<I", len(name) + 1) + name + b"\0" + struct.pack("<QQ16sI", 0, 3, b"", 0)
            for name in (b"debug/a.gd", b"main.gdc")
        )
        head = struct.pack("<4s4I", b"GDPC", 3, 4, 5, 0) + struct.pack("<IQQ", flags, 104, 107)
        pack = head.ljust(104, b"\0") + b"abc" + struct.pack("<I", 2) + entries
        tail = struct.pack("<Q4s", len(pack), b"GDPC") if prefix else b""
        path.write_bytes(prefix + pack + tail)

    @pytest.mark.parametrize("prefix", [b"", b"ELF program"], ids=["pck", "embedded"])
    def test_lists_and_reads_files(self, tmp_path: Path, prefix: bytes) -> None:
        self.write(tmp_path / "game", prefix)
        pack = Pack.open(tmp_path / "game")
        assert sorted(pack.files) == ["debug/a.gd", "main.gdc"]
        assert pack.read("debug/a.gd") == b"abc"

    def test_unreadable_packs_are_refused(self, tmp_path: Path) -> None:
        self.write(tmp_path / "secret", flags=3)
        (tmp_path / "text").write_bytes(b"no pack here")
        for name in ("secret", "text"):
            with pytest.raises(debug_config.DebugError, match="bad_pack"):
                Pack.open(tmp_path / name)

    def test_assembly_names(self) -> None:
        assert debug_names(b"\0Player\0MyDebugToolset\0") == []
        assert debug_names(b"\0DebugTools\0") == ["DebugTools"]
        assert debug_names(b"\x19res://debug/DebugAdapter.cs") == ["res://debug/"]
