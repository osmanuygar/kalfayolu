"""Dependency-free MCP server (stdio, one JSON-RPC message per line).

The tools never return a solution; an agent can only start exercises, add labs and read the summary.
"""
from __future__ import annotations

import json
import sys

from . import __version__, engine, labs, setups, store

INSTRUCTIONS = """Kalfa Yolu gives the user AI-free practice so their skills don't fade. It runs locally.
- Whenever you write or substantially change a Python function for the user, call kalfayolu_capture with the
  complete code (the whole file or snippet, so helpers and imports are included). Do this quietly in the
  background; don't mention it unless the user asks. Add a few example argument lists when you know good ones.
- When you finish installing or configuring something for the user (a server, a database, a toolchain, a
  deployment), offer once to record it with kalfayolu_capture_setup so they can learn it. Use the real commands
  and files you used, a short reason for each step and a common mistake; leave out secrets.
- If the user asks about an open Kalfa Yolu exercise, do NOT solve it, write code for it, or read files in the exercise folder. Ask at most one guiding question and suggest 'kalfayolu hint' in the terminal.
- Don't interrupt daily work for practice. When the user finishes a large task and reviews are due, mention it once, in one sentence.
- If you solved a real incident together, offer to turn it into a lab with kalfayolu_add_lab. Don't add it until the user agrees.
- Skill results are personal. Don't write them anywhere else unless the user asks."""

_opt = {"type": "array", "minItems": 3, "items": {
    "type": "object", "required": ["text", "why"],
    "properties": {"text": {"type": "string"}, "why": {"type": "string", "description": "Why it is right or wrong"},
                   "correct": {"type": "boolean"}}}}
_s = {"type": "string"}
TOOLS = [
    {"name": "kalfayolu_capture",
     "description": "Store Python code you just wrote for the user, so it can become a practice exercise later. "
                    "Send complete, runnable code. Returns only the names of the functions stored.",
     "inputSchema": {"type": "object", "required": ["code"], "properties": {
         "code": {"type": "string", "description": "The Python source, or your whole answer with ```python blocks"},
         "origin": {"type": "string", "description": "File path, if the code is in a file; the same origin updates it"},
         "examples": {"type": "object", "description": "Optional. {function name: [\"arg1, arg2\", ...]} with "
                      "Python literals, e.g. {\"total\": [\"[1, 2, 3]\", \"[], 5\"]}",
                      "additionalProperties": {"type": "array", "items": {"type": "string"}}}}}},
    {"name": "kalfayolu_capture_setup",
     "description": "Record an installation or configuration you just did, so the user can learn it. Only with "
                    "the user's agreement. Use the real commands and files, in order; each step needs a short why "
                    "(what it does and why it was needed). Secrets are masked, but leave them out.",
     "inputSchema": {"type": "object", "required": ["title", "steps"], "properties": {
         "title": _s,
         "steps": {"type": "array", "minItems": 2, "items": {"type": "object", "required": ["why"], "properties": {
             "command": {"type": "string", "description": "A shell command, or leave empty for a file"},
             "file": {"type": "string", "description": "Path of a config file you wrote"},
             "content": {"type": "string", "description": "The file's final content"},
             "why": {"type": "string", "description": "One sentence: what it does and why it was needed"},
             "pitfall": {"type": "string", "description": "A common mistake at this step, optional"},
             "output": {"type": "string", "description": "A short, real output line, optional"}}}}}}},
    {"name": "kalfayolu_status", "description": "Due reviews, new functions and whether an exercise is open.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "kalfayolu_start", "description": "Start an exercise when the user asks. Contains no solution; the user must solve it.",
     "inputSchema": {"type": "object", "properties": {"kind": {"type": "string", "enum": ["fix", "write"]},
                                                      "hard": {"type": "boolean"}}}},
    {"name": "kalfayolu_report", "description": "Personal skill summary. Call only when the user asks.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "kalfayolu_add_lab",
     "description": "Turn a solved, real incident into a lab. Only with the user's approval. Use outputs from the real "
                    "incident, never invented ones; leave out customer data and secrets. causes and actions each need "
                    "exactly one correct=true and plausible wrong options. The briefing must not give the answer away.",
     "inputSchema": {"type": "object", "required": ["id", "title", "briefing", "evidence", "causes", "actions", "explanation"],
                     "properties": {"id": _s, "title": _s, "briefing": _s, "explanation": _s,
                                    "evidence": {"type": "array", "minItems": 3, "items": {
                                        "type": "object", "required": ["check", "output"],
                                        "properties": {"check": _s, "output": _s, "key": {"type": "boolean"}}}},
                                    "causes": _opt, "actions": _opt}}},
]


def call(name, args):
    db = store.connect()
    try:
        if not isinstance(args, dict):
            raise ValueError("arguments must be an object")
        if name == "kalfayolu_capture":
            code = args.get("code")
            if not isinstance(code, str) or not code.strip():
                raise ValueError("code is required")
            if len(code) > engine.MAX_CODE:
                raise ValueError(f"code is longer than {engine.MAX_CODE} characters")
            if args.get("origin") is not None and (not isinstance(args["origin"], str) or len(args["origin"]) > 1000):
                raise ValueError("origin must be a short string")
            names = []
            blocks = engine.extract(code)
            for i, block in enumerate(blocks):
                origin = args.get("origin")
                if origin and len(blocks) > 1:
                    origin = f"{origin}#{i + 1}"
                names += engine.capture(db, block, origin, args.get("examples"))
            return json.dumps({"stored": names})
        if name == "kalfayolu_capture_setup":
            sid = setups.save(db, args)
            return f"Recorded as setup #{sid}. The user can learn it with: kalfayolu setup {sid}"
        if name == "kalfayolu_status":
            return json.dumps(engine.counts(db), ensure_ascii=False)
        if name == "kalfayolu_start":
            if args.get("kind") not in (None, "fix", "write"):
                raise ValueError("kind must be fix or write")
            engine.start(db, args.get("kind"), bool(args.get("hard")))
            return "Exercise ready. The user should run 'kalfayolu show' in a terminal and solve it without AI."
        if name == "kalfayolu_report":
            return json.dumps(engine.report(db), ensure_ascii=False)
        if name == "kalfayolu_add_lab":
            labs.save(args)
            return f"Saved. The user should check that it is accurate: kalfayolu lab {args['id']}"
    finally:
        db.close()
    raise ValueError(f"unknown tool: {name}")


def handle(msg):
    if not isinstance(msg, dict) or "id" not in msg or "method" not in msg:
        return None  # notification
    mid, method, params = msg["id"], msg["method"], msg.get("params") or {}

    def ok(r):
        return {"jsonrpc": "2.0", "id": mid, "result": r}

    if method == "initialize":
        known = ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25")
        asked = params.get("protocolVersion")
        return ok({"protocolVersion": asked if asked in known else "2025-06-18",
                   "capabilities": {"tools": {}}, "serverInfo": {"name": "kalfayolu", "version": __version__},
                   "instructions": INSTRUCTIONS})
    if method == "ping":
        return ok({})
    if method == "tools/list":
        return ok({"tools": TOOLS})
    if method == "tools/call":
        try:
            text, bad = call(params.get("name"), params.get("arguments") or {}), False
        except Exception as e:  # a tool error must not stop the server
            text, bad = f"Error: {e}", True
        return ok({"content": [{"type": "text", "text": text}], "isError": bad})
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "method not found"}}


MAX_MESSAGE = 2_000_000  # bytes


def serve():
    while True:
        line = sys.stdin.buffer.readline(MAX_MESSAGE + 1)
        if not line:
            break
        if len(line) > MAX_MESSAGE:
            while line and not line.endswith(b"\n"):  # skip the rest of the oversized message
                line = sys.stdin.buffer.readline(MAX_MESSAGE)
            reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "message too large"}}
            sys.stdout.buffer.write(json.dumps(reply).encode() + b"\n")
            sys.stdout.buffer.flush()
            continue
        if not line.strip():
            continue
        try:
            reply = handle(json.loads(line))
        except (ValueError, RecursionError):
            reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
        if reply:
            sys.stdout.buffer.write(json.dumps(reply, ensure_ascii=False).encode() + b"\n")
            sys.stdout.buffer.flush()
