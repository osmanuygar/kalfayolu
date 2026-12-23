"""Dependency-free MCP server (stdio, one JSON-RPC message per line).

The tools never return a solution; an agent can only start exercises, add labs and read the summary.
"""
from __future__ import annotations

import json
import sys

from . import __version__, engine, labs, store

INSTRUCTIONS = """Kalfa Yolu gives the user AI-free practice so their skills don't fade.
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
        if name == "kalfayolu_status":
            return json.dumps(engine.counts(db), ensure_ascii=False)
        if name == "kalfayolu_start":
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


def serve():
    for line in sys.stdin.buffer:
        if not line.strip():
            continue
        try:
            reply = handle(json.loads(line))
        except ValueError:
            reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
        if reply:
            sys.stdout.buffer.write(json.dumps(reply, ensure_ascii=False).encode() + b"\n")
            sys.stdout.buffer.flush()
