"""Parser for Lua files that only contain a data table literal (`return { ... }`).

Path of Building ships its game data (gems, passive tree) this way. Only the
literal subset is supported: tables, strings, numbers, booleans and nil.
Tables whose keys are exactly 1..n become Python lists, others become dicts.
"""

from __future__ import annotations

import re
from typing import Any

_TOKEN = re.compile(
    r"""
    (?P<ws>\s+|--\[(?P<eq>=*)\[.*?\](?P=eq)\]|--[^\n]*)
  | (?P<str>"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*')
  | (?P<lstr>\[(?P<leq>=*)\[.*?\](?P=leq)\])
  | (?P<num>0[xX][0-9a-fA-F]+|(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)
  | (?P<name>[A-Za-z_][A-Za-z0-9_]*)
  | (?P<op>[{}\[\]=,;-])
    """,
    re.S | re.X,
)

_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "a": "\a", "b": "\b", "f": "\f", "v": "\v"}
_ESCAPE_RE = re.compile(r"\\(\d{1,3}|.)", re.S)


class LuaDataError(ValueError):
    pass


def _unescape(body: str) -> str:
    def repl(m: re.Match[str]) -> str:
        e = m.group(1)
        if e.isdigit():
            return chr(int(e))
        return _ESCAPES.get(e, e)

    return _ESCAPE_RE.sub(repl, body)


def _tokenize(text: str) -> list[tuple[str, Any]]:
    tokens: list[tuple[str, Any]] = []
    pos, end = 0, len(text)
    while pos < end:
        m = _TOKEN.match(text, pos)
        if not m:
            line = text.count("\n", 0, pos) + 1
            raise LuaDataError(f"unexpected character {text[pos]!r} at line {line}")
        kind = m.lastgroup
        if kind in ("eq", "leq"):  # inner groups never end a match; resolve outer group
            kind = "ws" if m.group("ws") is not None else "lstr"
        val = m.group(0)
        if kind == "str":
            tokens.append(("val", _unescape(val[1:-1])))
        elif kind == "lstr":
            n = len(m.group("leq") or "")
            s = val[n + 2 : -(n + 2)]
            tokens.append(("val", s[1:] if s.startswith("\n") else s))
        elif kind == "num":
            if val[:2] in ("0x", "0X"):
                tokens.append(("val", int(val, 16)))
            elif re.fullmatch(r"\d+", val):
                tokens.append(("val", int(val)))
            else:
                tokens.append(("val", float(val)))
        elif kind == "name":
            if val == "true":
                tokens.append(("val", True))
            elif val == "false":
                tokens.append(("val", False))
            elif val == "nil":
                tokens.append(("val", None))
            else:
                tokens.append(("name", val))
        elif kind == "op":
            tokens.append(("op", val))
        pos = m.end()
    return tokens


class _Parser:
    def __init__(self, tokens: list[tuple[str, Any]]):
        self.t = tokens
        self.i = 0

    def peek(self, offset: int = 0) -> tuple[str, Any]:
        j = self.i + offset
        return self.t[j] if j < len(self.t) else ("eof", None)

    def expect_op(self, op: str) -> None:
        kind, val = self.peek()
        if kind != "op" or val != op:
            raise LuaDataError(f"expected {op!r}, got {val!r} (token {self.i})")
        self.i += 1

    def value(self) -> Any:
        kind, val = self.peek()
        if kind == "val":
            self.i += 1
            return val
        if kind == "op" and val == "-":
            self.i += 1
            nkind, nval = self.peek()
            if nkind != "val" or not isinstance(nval, (int, float)):
                raise LuaDataError(f"expected number after '-' (token {self.i})")
            self.i += 1
            return -nval
        if kind == "op" and val == "{":
            return self.table()
        raise LuaDataError(f"unexpected token {val!r} (token {self.i})")

    def table(self) -> Any:
        self.expect_op("{")
        result: dict[Any, Any] = {}
        next_index = 1
        while True:
            kind, val = self.peek()
            if kind == "op" and val == "}":
                self.i += 1
                break
            if kind == "op" and val == "[":
                self.i += 1
                key = self.value()
                self.expect_op("]")
                self.expect_op("=")
                result[key] = self.value()
            elif kind == "name" and self.peek(1) == ("op", "="):
                self.i += 2
                result[val] = self.value()
            else:
                result[next_index] = self.value()
                next_index += 1
            kind, val = self.peek()
            if kind == "op" and val in (",", ";"):
                self.i += 1
        n = len(result)
        if n and all(isinstance(k, int) and not isinstance(k, bool) for k in result) and set(result) == set(range(1, n + 1)):
            return [result[k] for k in range(1, n + 1)]
        return result


def loads(text: str) -> Any:
    """Parse the data table returned by a Lua data file."""
    tokens = _tokenize(text)
    if tokens and tokens[0] == ("name", "return"):
        tokens = tokens[1:]
    parser = _Parser(tokens)
    result = parser.value()
    if parser.i != len(tokens):
        raise LuaDataError(f"trailing tokens after table (token {parser.i})")
    return result
