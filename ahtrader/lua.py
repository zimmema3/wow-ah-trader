"""Minimal parser for WoW SavedVariables files (Lua table literals)."""
from __future__ import annotations

import re

_TOKEN = re.compile(
    r"""
    (?P<ws>\s+|--\[\[.*?\]\]|--[^\n]*)
  | "(?P<dq>(?:\\.|[^"\\])*)"
  | '(?P<sq>(?:\\.|[^'\\])*)'
  | (?P<num>-?(?:0[xX][0-9a-fA-F]+|\d+\.?\d*(?:[eE][-+]?\d+)?|\.\d+(?:[eE][-+]?\d+)?))
  | (?P<name>[A-Za-z_][A-Za-z0-9_]*)
  | (?P<op>[{}\[\]=,;])
    """,
    re.S | re.X,
)
_ESC = re.compile(r"\\(\d{1,3}|.)", re.S)
_ESC_MAP = {"n": "\n", "t": "\t", "r": "\r", "a": "\a", "b": "\b", "f": "\f", "v": "\v"}


def _unescape(s: str) -> str:
    if "\\" not in s:
        return s

    def rep(m):
        g = m.group(1)
        if g.isdigit():
            return chr(int(g))
        return _ESC_MAP.get(g, g)

    return _ESC.sub(rep, s)


class LuaError(ValueError):
    pass


def _tokens(text: str):
    pos = 0
    n = len(text)
    for m in _TOKEN.finditer(text):
        if m.start() != pos:
            raise LuaError(f"unexpected character at {pos}: {text[pos:pos + 20]!r}")
        pos = m.end()
        kind = m.lastgroup
        if kind == "ws":
            continue
        if kind == "dq" or kind == "sq":
            yield ("str", _unescape(m.group(kind)))
        elif kind == "num":
            v = m.group(kind)
            if v.lower().startswith(("0x", "-0x")):
                yield ("val", int(v, 16))
            elif any(c in v for c in ".eE"):
                yield ("val", float(v))
            else:
                yield ("val", int(v))
        elif kind == "name":
            v = m.group(kind)
            if v == "true":
                yield ("val", True)
            elif v == "false":
                yield ("val", False)
            elif v == "nil":
                yield ("val", None)
            else:
                yield ("name", v)
        else:
            yield ("op", m.group(kind))
    if pos != n:
        raise LuaError(f"unexpected character at {pos}")


class _Parser:
    def __init__(self, text: str):
        self.toks = list(_tokens(text))
        self.i = 0

    def peek(self, k=0):
        j = self.i + k
        return self.toks[j] if j < len(self.toks) else ("eof", None)

    def take(self):
        t = self.peek()
        self.i += 1
        return t

    def expect(self, op):
        t = self.take()
        if t != ("op", op):
            raise LuaError(f"expected {op!r}, got {t!r} at token {self.i}")

    def value(self):
        kind, v = self.take()
        if kind in ("str", "val"):
            return v
        if (kind, v) == ("op", "{"):
            return self.table()
        raise LuaError(f"unexpected token {(kind, v)!r} at {self.i}")

    def table(self):
        out = {}
        auto = 1
        while True:
            t = self.peek()
            if t == ("op", "}"):
                self.take()
                break
            if t == ("op", "["):
                self.take()
                key = self.value()
                self.expect("]")
                self.expect("=")
                out[key] = self.value()
            elif t[0] == "name" and self.peek(1) == ("op", "="):
                self.take()
                self.take()
                out[t[1]] = self.value()
            else:
                out[auto] = self.value()
                auto += 1
            if self.peek() in (("op", ","), ("op", ";")):
                self.take()
        return out

    def assignments(self):
        out = {}
        while self.peek()[0] != "eof":
            kind, name = self.take()
            if kind != "name":
                raise LuaError(f"expected variable name, got {(kind, name)!r}")
            self.expect("=")
            out[name] = self.value()
        return out


def loads(text: str):
    """Parse a single Lua value (table/string/number)."""
    p = _Parser(text)
    return p.value()


def load_saved_variables(text: str) -> dict:
    """Parse `NAME = value` assignments of a SavedVariables file."""
    return _Parser(text).assignments()
