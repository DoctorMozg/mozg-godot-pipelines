"""Check the kit commands an eval answer shows against the real parsers, without running them."""

from __future__ import annotations

import argparse
import re
import shlex
from collections.abc import Iterator
from itertools import groupby
from pathlib import PurePosixPath
from typing import NoReturn

from audiokit import cli as audiokit_cli
from godotkit import cli as godotkit_cli
from godotkit.debug_config import checked_required

KITS = {
    "godotkit": (godotkit_cli._parser, ("debug-setup", "debug-check")),
    "audiokit": (audiokit_cli._parser, ("preview",)),
}
COMMANDS = tuple(name for _, names in KITS.values() for name in names)
_QUOTE_MARK = re.compile(r"^[ \t]*(?:>[ \t]?)+", re.M)
_ITEM = r"[ \t]*(?:(?:[-*+]|\d+[.)])[ \t]+)?"
_FENCE = re.compile(
    rf"^{_ITEM}(`{{3,}}|~{{3,}})[^\n`]*\n(.*?)(?:^[ \t]*\1[`~]*[ \t]*$|\Z)", re.M | re.S
)
_SPAN = re.compile(r"(?<!`)(`+)(?!`)((?:(?!\n[ \t]*\n).)+?)(?<!`)\1(?!`)", re.S)
_SHOWN = re.compile(r"(?:godotkit|audiokit)\s(?:.*\s)?(?:debug-setup|debug-check|preview)(?!\S)")
# Outside code markup only a name followed by options is a command; the rest is a sentence.
_BARE = re.compile(
    rf"{_ITEM}(?:\$ )?\S*(?:godotkit|audiokit)\s(?:.*\s)?"
    r"(?:debug-setup|debug-check|preview(?:\s+\S+)?)\s+--?\w"
)
# `<your project>` and `$(pwd)` stand for one argument, not for shell syntax.
_STAND_IN = re.compile(r"<([A-Za-z][^<>\n]*)>|\$\(([^()\n]*)\)")
_PREFIX = re.compile(r"[$%]|\w+=.*|(?:.*/)?python3?")


class _Parser(argparse.ArgumentParser):
    """Raises where argparse prints and exits, so a caller's streams stay untouched."""

    def error(self, message: str) -> NoReturn:
        raise ValueError(message)

    def print_help(self, file: object = None) -> NoReturn:
        raise ValueError("--help only prints the usage")


def _snippets(answer: str) -> Iterator[tuple[str, bool]]:
    """Every line that may hold a command, and whether a lone command name is only a mention."""
    text = _QUOTE_MARK.sub("", answer.replace("\r\n", "\n"))
    for fence in _FENCE.finditer(text):
        yield from ((line, False) for line in fence[2].replace("\\\n", " ").split("\n"))
    text = _FENCE.sub("\n", text).replace("\\\n", " ")
    yield from ((span[2].replace("\n", " "), True) for span in _SPAN.finditer(text))
    for line in _SPAN.sub(" ", text).split("\n"):
        if _BARE.match(line):
            yield re.sub(rf"^{_ITEM}", "", line), True


def _invocations(line: str) -> Iterator[tuple[str, list[str]]]:
    """Kit name and arguments of each kit command between the shell operators of a line."""
    plain = _STAND_IN.sub(lambda m: re.sub(r"[^\w./:-]", "_", m[1] or m[2]), line)
    lexer = shlex.shlex(plain, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    for operator, group in groupby(
        lexer, lambda token: bool(token) and set(token) <= set("();<>|&")
    ):
        words = [] if operator else list(group)
        while words and _PREFIX.fullmatch(words[0]):
            del words[0]
        if words and (kit := PurePosixPath(words[0]).name) in KITS:
            yield kit, words[1:]


def _check(kit: str, words: list[str]) -> str:
    """The command that parsed; ValueError says why the kit would refuse it."""
    args = KITS[kit][0](_Parser).parse_args(words)
    if args.command == "debug-setup":
        checked_required(args.require or [])
        named = [*args.public_preset, *args.playtest_preset]
        if len(set(named)) < len(named):
            raise ValueError(f"a preset is named twice: {named}")
    if args.command == "preview" and len(set(args.versions)) < 2:
        raise ValueError(f"A and B are the same version, {args.versions[0]}")
    return str(args.command)


def command_errors(answer: str, required: str | None) -> list[str]:
    """Problems of the debug and preview commands shown, and of a required one that is absent."""
    if required is not None and required not in COMMANDS:
        raise ValueError(f"required must be one of {COMMANDS}, got {required!r}")
    errors: list[str] = []
    valid: set[str] = set()
    for line, mentions in _snippets(answer):
        if not _SHOWN.search(line):
            continue
        try:
            for kit, words in _invocations(line):
                named = [word for word in words if word in KITS[kit][1]]
                if named and not (mentions and len(words) == 1):
                    valid.add(_check(kit, words))
        except ValueError as error:
            errors.append(f"{line.strip()}: {error}")
    if required is not None and required not in valid:
        errors.append(f"no valid {required} command is shown")
    return errors
