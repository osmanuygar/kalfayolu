"""Incident labs: collect evidence, diagnose, choose the first action. No LLM needed to run them."""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

from . import store
from .i18n import lang

BUILTIN = Path(__file__).parent / "labs"
# Every quantifier is bounded so that a long input can't make these slow (ReDoS).
_NAME = r"(?:password|passwd|pwd|pass|secret|token|api[_-]?key|apikey|access[_-]?key|private[_-]?key|credentials?|auth)"
SECRET = [
    (re.compile(r"-----BEGIN [A-Z ]{0,40}PRIVATE KEY-----.{0,10000}?(-----END [A-Z ]{0,40}PRIVATE KEY-----|$)", re.S),
     "-----PRIVATE KEY***-----"),
    (re.compile(r"(?i)\b(bearer|basic|token)\s{1,5}[\w.~+/=-]{8,2000}"), r"\1 ***"),
    (re.compile(r"(?i)(\b[\w.-]{0,40}" + _NAME + r"[\w.-]{0,40})(\"?\s{0,5}[:=]\s{0,5}\"?)[^\s\",;]{1,500}"), r"\1\2***"),
    (re.compile(r"(?i)(--?" + _NAME + r"\b[\w-]{0,20})(=|\s{1,5})(?!-)[^\s\",;]{1,500}"), r"\1\2***"),
    (re.compile(r"(?i)(\s-u\s{1,5}|--user[\s=]{1,5})([^\s:]{1,100}):[^\s]{1,500}"), r"\1\2:***"),
    (re.compile(r"(?i)\b(mysql|mysqladmin|mysqldump)\b([^\n]{0,200}?\s-p)(?!\s)[^\s]{1,200}"), r"\1\2***"),
    (re.compile(r"://[^/\s:@]{1,200}:[^/\s@]{1,500}@"), "://***:***@"),
    (re.compile(r"\b(AKIA|ASIA)[0-9A-Z]{16}\b"), "***"),
    (re.compile(r"\b(ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,255}\b|\bgithub_pat_[\w]{20,255}"), "***"),
    (re.compile(r"\bsk-(ant-)?[\w-]{20,255}"), "***"),
    (re.compile(r"\bxox[abprs]-[\w-]{10,255}"), "***"),
    (re.compile(r"\bAIza[\w-]{35}\b"), "***"),
    (re.compile(r"\b(glpat|npm|pypi)-[\w-]{20,255}"), "***"),
    (re.compile(r"\beyJ[\w-]{1,4000}\.[\w-]{1,4000}\.[\w-]{1,4000}"), "***"),
    (re.compile(r"[\w.+-]{1,64}@[\w-]{1,63}(\.[\w-]{1,63}){1,8}"), "***@***"),
    (re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b"), "x.x.x.x"),
]
MAX_LAB = 100_000  # bytes of JSON


def redact(v):
    if isinstance(v, str):
        for pat, new in SECRET:
            v = pat.sub(new, v)
        return v
    if isinstance(v, list):
        return [redact(x) for x in v]
    if isinstance(v, dict):
        return {k: redact(x) for k, x in v.items()}
    return v


def validate(d) -> list[str]:
    err = []
    if not isinstance(d, dict):
        return ["a lab must be a JSON object"]
    try:
        if len(json.dumps(d, ensure_ascii=False)) > MAX_LAB:
            return [f"a lab must be smaller than {MAX_LAB // 1000} KB"]
    except (TypeError, ValueError):
        return ["a lab must be plain JSON"]
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{2,60}", str(d.get("id", ""))):
        err.append("id: lowercase letters, digits and dashes (3-61 characters)")
    for k in ("title", "briefing", "explanation"):
        if not isinstance(d.get(k), str) or not d[k].strip():
            err.append(f"{k}: must be non-empty text")

    def items(key, fields, low):
        v = d.get(key)
        if not isinstance(v, list) or len(v) < low:
            err.append(f"{key}: needs at least {low} items")
            return []
        for i, x in enumerate(v):
            if not isinstance(x, dict) or any(not isinstance(x.get(f), str) or not x[f] for f in fields):
                err.append(f"{key}[{i}]: {', '.join(fields)} must be text")
                return []
        return v

    ev = items("evidence", ("check", "output"), 3)
    if ev and not any(e.get("key") is True for e in ev):
        err.append("evidence: at least one item needs key=true")
    for key in ("causes", "actions"):
        opts = items(key, ("text", "why"), 3)
        if opts and sum(o.get("correct") is True for o in opts) != 1:
            err.append(f"{key}: exactly one option needs correct=true")
    return err


def user_dir() -> Path:
    p = store.home() / "labs"
    p.mkdir(exist_ok=True)
    return p


def load() -> dict[str, dict]:
    out = {}
    builtin = BUILTIN / lang()
    for folder in (builtin, user_dir()):
        for f in sorted(folder.glob("*.json")):
            try:
                if f.stat().st_size > MAX_LAB * 2:
                    continue
                d = json.loads(f.read_text("utf-8"))
            except (OSError, ValueError, RecursionError):
                continue
            if not validate(d):
                d["custom"] = folder != builtin
                out[d["id"]] = d
    return out


def save(d) -> Path:
    err = validate(d)
    if err:
        raise ValueError("; ".join(err))
    if (BUILTIN / "en" / f"{d['id']}.json").exists():
        raise ValueError("this id belongs to a built-in lab")
    path = user_dir() / f"{d['id']}.json"
    if path.exists():
        raise ValueError("this id already exists")
    path.write_text(json.dumps(redact(d), ensure_ascii=False, indent=2), "utf-8")
    return path


def record(db, lab, cause_ok, action_ok, checks, confidence, theory):
    row = db.execute("SELECT step FROM lab_state WHERE lab=?", (lab,)).fetchone()
    ok = cause_ok and action_ok
    step, due = store.next_step(row["step"] if row else 0, "solo" if ok else "failed")
    db.execute("INSERT INTO lab_runs(lab,cause_ok,action_ok,checks,confidence,theory,at) VALUES(?,?,?,?,?,?,?)",
               (lab, int(cause_ok), int(action_ok), checks, confidence, theory, time.time()))
    db.execute("INSERT INTO lab_state VALUES(?,?,?) ON CONFLICT(lab) DO UPDATE SET step=excluded.step,"
               "due_at=excluded.due_at", (lab, step, due))
    db.commit()
    return due
