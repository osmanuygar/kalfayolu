"""Injects one small bug into source code, or removes a function body.

No LLM involved. The rest of the file (comments, formatting) stays byte-for-byte identical.
"""
from __future__ import annotations

import ast
import re
import warnings
from dataclasses import dataclass

from .i18n import t

MAX_BLANK_LINES = 40  # rewriting anything longer won't fit in ten minutes


def parse(raw: bytes) -> ast.Module:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", SyntaxWarning)
        return ast.parse(raw)


SKILLS = {
    "boundary": ("Boundary conditions", "Sınır koşulları"),
    "logic": ("Boolean logic", "Boolean mantığı"),
    "arithmetic": ("Arithmetic and counters", "Aritmetik ve sayaçlar"),
    "guard": ("Guard conditions", "Koruma koşulları (guard)"),
    "flow": ("Loops and control flow", "Döngü ve akış kontrolü"),
    "rewrite": ("Writing from scratch", "Sıfırdan yazma"),
    "incident": ("Incident analysis", "Olay analizi"),
    "setup": ("Setup and configuration", "Kurulum ve yapılandırma"),
}


def skill_name(key: str) -> str:
    return t(*SKILLS[key])


@dataclass(frozen=True)
class Mutant:
    source: bytes
    skill: str
    line: int
    op: str


class _Src:
    def __init__(self, raw: bytes):
        raw.decode("utf-8")
        if raw.startswith(b"\xef\xbb\xbf"):
            raise ValueError("files with a BOM are not supported")
        self.raw = raw
        self.starts = [0]
        for line in raw.splitlines(keepends=True):
            self.starts.append(self.starts[-1] + len(line))

    def pos(self, line: int, col: int) -> int:
        return self.starts[line - 1] + col

    def start(self, n) -> int:
        return self.pos(n.lineno, n.col_offset)

    def end(self, n) -> int:
        return self.pos(n.end_lineno, n.end_col_offset)

    def replace(self, a: int, b: int, new: bytes) -> bytes:
        return self.raw[:a] + new + self.raw[b:]


def functions(raw: bytes) -> dict[str, ast.FunctionDef | ast.AsyncFunctionDef]:
    """qualname -> function node (nested functions excluded)."""
    out: dict[str, ast.FunctionDef | ast.AsyncFunctionDef] = {}

    def walk(body, prefix):
        for n in body:
            if isinstance(n, ast.ClassDef):
                walk(n.body, prefix + n.name + ".")
            elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                out[prefix + n.name] = n

    walk(parse(raw).body, "")
    return out


COMPARE = {
    ast.Lt: (rb"<(?!=)", b"<=", "boundary"),
    ast.LtE: (rb"<=", b"<", "boundary"),
    ast.Gt: (rb">(?!=)", b">=", "boundary"),
    ast.GtE: (rb">=", b">", "boundary"),
    ast.Eq: (rb"==", b"!=", "logic"),
    ast.NotEq: (rb"!=", b"==", "logic"),
    ast.In: (rb"\bin\b", b"not in", "logic"),
}
BINARY = {
    ast.Add: (rb"\+", b"-"),
    ast.Sub: (rb"-", b"+"),
    ast.FloorDiv: (rb"//", b"/"),
    ast.Mult: (rb"\*", b"+"),
}


def mutants(raw: bytes, qualname: str) -> list[Mutant]:
    src = _Src(raw)
    fn = functions(raw).get(qualname)
    if fn is None:
        return []
    found: list[Mutant] = []

    def between(left, right, pattern, new, skill, op):
        a, b = src.end(left), src.start(right)
        gap = src.raw[a:b]
        m = re.search(pattern, gap)
        if m and b"#" not in gap:
            line = src.raw.count(b"\n", 0, a + m.start()) + 1
            add(src.replace(a + m.start(), a + m.end(), new), skill, line, op)

    def add(new_src, skill, line, op):
        try:
            parse(new_src)
        except (SyntaxError, ValueError):
            return
        if new_src != raw:
            found.append(Mutant(new_src, skill, line, op))

    def drop(body):
        # Removes a guard whose only job is to raise/return/continue.
        if len(body) < 2:
            return
        for st in body:
            if (isinstance(st, ast.If) and not st.orelse and len(st.body) == 1
                    and isinstance(st.body[0], (ast.Raise, ast.Return, ast.Continue))):
                a, b = src.starts[st.lineno - 1], src.starts[st.end_lineno]
                add(src.replace(a, b, b""), "guard", st.lineno, "drop-guard")

    for n in ast.walk(fn):
        for field in ("body", "orelse", "finalbody"):
            block = getattr(n, field, None)
            if isinstance(block, list):
                drop(block)
        if isinstance(n, ast.Compare):
            left = n.left
            for op, right in zip(n.ops, n.comparators):
                if type(op) in COMPARE:
                    pat, new, skill = COMPARE[type(op)]
                    between(left, right, pat, new, skill, type(op).__name__)
                left = right
        elif isinstance(n, ast.BoolOp):
            pat, new = ((rb"\band\b", b"or") if isinstance(n.op, ast.And)
                        else (rb"\bor\b", b"and"))
            for x, y in zip(n.values, n.values[1:]):
                between(x, y, pat, new, "logic", type(n.op).__name__)
        elif isinstance(n, ast.BinOp) and type(n.op) in BINARY:
            pat, new = BINARY[type(n.op)]
            between(n.left, n.right, pat, new, "arithmetic", type(n.op).__name__)
        elif isinstance(n, ast.AugAssign) and isinstance(n.op, (ast.Add, ast.Sub)):
            pat, new = ((rb"\+=", b"-=") if isinstance(n.op, ast.Add) else (rb"-=", b"+="))
            between(n.target, n.value, pat, new, "arithmetic", "AugAssign")
        elif isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.Not):
            add(src.replace(src.start(n), src.start(n.operand), b""), "logic", n.lineno, "Not")
        elif isinstance(n, ast.Constant) and isinstance(n.value, int):  # bool is an int too
            new = str(not n.value if isinstance(n.value, bool) else n.value + 1).encode()
            skill = "logic" if isinstance(n.value, bool) else "boundary"
            add(src.replace(src.start(n), src.end(n), new), skill, n.lineno, "Constant")
        elif isinstance(n, (ast.Break, ast.Continue)):
            new = b"continue" if isinstance(n, ast.Break) else b"break"
            add(src.replace(src.start(n), src.end(n), new), "flow", n.lineno, type(n).__name__)
    return found


def blank(raw: bytes, qualname: str) -> Mutant | None:
    """Removes the body; signature, decorators and docstring stay."""
    src = _Src(raw)
    fn = functions(raw).get(qualname)
    if fn is None:
        return None
    body = fn.body
    if ast.get_docstring(fn, clean=False) is not None:
        body = body[1:]
    if (not body or body[0].lineno == fn.lineno
            or (body[-1].end_lineno or 0) - body[0].lineno >= MAX_BLANK_LINES):
        return None
    first = body[0]
    a, b = src.start(first), src.end(body[-1])
    new = b'raise NotImplementedError("write this body yourself")'
    # A decorated inner definition starts at its first decorator.
    decos = getattr(first, "decorator_list", None)
    if decos:
        a = src.starts[decos[0].lineno - 1] + first.col_offset
    return Mutant(src.replace(a, b, new), "rewrite", first.lineno, "blank")
