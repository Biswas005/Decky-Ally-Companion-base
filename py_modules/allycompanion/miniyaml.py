"""A small YAML reader for InputPlumber's device profiles.

Decky's bundled Python has no PyYAML. Profiles use a plain subset: block mappings and sequences
(sequence items indented or not), plain, single- and double-quoted scalars, empty or one-line flow
collections and comments. Anything beyond that (anchors, tags, block scalars, multi-line flow)
raises YamlError, and the caller falls back to a profile it knows.
"""
from __future__ import annotations

import json
import re
from typing import Any, List, Tuple

Line = Tuple[int, str]

_KEY = re.compile(r"""^("(?:[^"\\]|\\.)*"|'(?:[^']|'')*'|[^\s'"#&*!|>%@`\[\]{},?:-][^:#]*?|-[^\s:#][^:#]*?)\s*:(?:\s+(.*))?$""")
_INT = re.compile(r"^[-+]?(?:0|[1-9][0-9_]*)$")
_HEX = re.compile(r"^0x[0-9a-fA-F]+$")
_FLOAT = re.compile(r"^[-+]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][-+]?\d+)?$")


class YamlError(ValueError):
    pass


def _strip_comment(line: str) -> str:
    quote = ""
    for i, c in enumerate(line):
        if quote:
            if c == quote:
                quote = ""
            elif c == "\\" and quote == '"':
                continue
        elif c in "\"'" and (i == 0 or line[i - 1] in " \t:-[{,"):
            quote = c
        elif c == "#" and (i == 0 or line[i - 1] in " \t"):
            return line[:i]
    return line


def _lines(text: str) -> List[Line]:
    out: List[Line] = []
    for raw in text.splitlines():
        line = _strip_comment(raw).rstrip()
        stripped = line.strip()
        if not stripped or stripped == "---" or stripped.startswith("%"):
            continue
        if stripped == "...":
            break
        indent = len(line) - len(line.lstrip(" "))
        if line[indent:indent + 1] == "\t":
            raise YamlError("tab indentation")
        out.append((indent, stripped))
    return out


def _is_item(text: str) -> bool:
    return text == "-" or text.startswith("- ")


def _split_flow(body: str) -> List[str]:
    if any(c in body for c in "[]{}"):
        raise YamlError("nested flow collections")
    return [p.strip() for p in body.split(",") if p.strip()]


def scalar(text: str) -> Any:
    t = text.strip()
    if t[:1] in "&*!|>":
        raise YamlError(f"unsupported value {t[:20]!r}")
    if t.startswith("["):
        if not t.endswith("]"):
            raise YamlError("multi-line flow sequence")
        return [scalar(p) for p in _split_flow(t[1:-1])]
    if t.startswith("{"):
        if not t.endswith("}"):
            raise YamlError("multi-line flow mapping")
        out = {}
        for p in _split_flow(t[1:-1]):
            m = _KEY.match(p)
            if not m:
                raise YamlError(f"bad flow mapping entry {p!r}")
            out[_key(m.group(1))] = scalar(m.group(2) or "~")
        return out
    if t.startswith('"'):
        if len(t) < 2 or not t.endswith('"'):
            raise YamlError("unterminated string")
        try:
            return json.loads(t)
        except ValueError:
            raise YamlError(f"bad string {t[:20]!r}") from None
    if t.startswith("'"):
        if len(t) < 2 or not t.endswith("'"):
            raise YamlError("unterminated string")
        return t[1:-1].replace("''", "'")
    if t in ("~", "null", "Null", "NULL"):
        return None
    if t in ("true", "True", "TRUE"):
        return True
    if t in ("false", "False", "FALSE"):
        return False
    if _INT.match(t):
        return int(t.replace("_", ""))
    if _HEX.match(t):
        return int(t, 16)
    if _FLOAT.match(t):
        return float(t)
    return t


def _key(raw: str) -> str:
    v = scalar(raw)
    return v if isinstance(v, str) else str(v)


def _block(lines: List[Line], pos: int) -> Tuple[Any, int]:
    indent, text = lines[pos]
    if _is_item(text):
        return _seq(lines, pos, indent)
    if _KEY.match(text):
        return _map(lines, pos, indent)
    return scalar(text), pos + 1


def _seq(lines: List[Line], pos: int, indent: int) -> Tuple[list, int]:
    out = []
    while pos < len(lines) and lines[pos][0] == indent and _is_item(lines[pos][1]):
        text = lines[pos][1]
        rest = text[1:].lstrip(" ")
        if not rest:
            if pos + 1 < len(lines) and lines[pos + 1][0] > indent:
                value, pos = _block(lines, pos + 1)
            else:
                value, pos = None, pos + 1
            out.append(value)
            continue
        lines[pos] = (indent + len(text) - len(rest), rest)  # the item's content as its own block
        value, pos = _block(lines, pos)
        out.append(value)
    return out, pos


def _map(lines: List[Line], pos: int, indent: int) -> Tuple[dict, int]:
    out: dict = {}
    while pos < len(lines) and lines[pos][0] == indent and not _is_item(lines[pos][1]):
        m = _KEY.match(lines[pos][1])
        if not m:
            raise YamlError(f"expected a key: {lines[pos][1][:40]!r}")
        key, rest = _key(m.group(1)), m.group(2)
        pos += 1
        if rest:
            out[key] = scalar(rest)
        elif pos < len(lines) and (lines[pos][0] > indent or (lines[pos][0] == indent and _is_item(lines[pos][1]))):
            out[key], pos = _block(lines, pos)
        else:
            out[key] = None
    if pos < len(lines) and lines[pos][0] > indent:
        raise YamlError(f"bad indentation: {lines[pos][1][:40]!r}")
    return out, pos


def load(text: str) -> Any:
    lines = _lines(text)
    if not lines:
        return None
    value, pos = _block(lines, 0)
    if pos != len(lines):
        raise YamlError(f"unexpected content: {lines[pos][1][:40]!r}")
    return value
