"""Capturing code, exercise generation and grading. No git, no test suite needed."""
from __future__ import annotations

import ast
import difflib
import hashlib
import json
import random
import re
import shutil
import time
from pathlib import Path

from . import mutate, oracle, setups, store
from .i18n import t

MAX_RUNS = 20        # max grading runs per "next"
PROBE_AFTER = 21     # days
CONTROL_PERCENT = 20
MIN_LINES = 3        # shorter functions aren't worth an exercise
MAX_CODE = 200_000   # bytes; larger input is ignored (parsing it could be slow or crash)
MAX_EXAMPLES = 20
MAX_EXAMPLE_LEN = 500
FENCE = re.compile(r"```[ \t]*(python|py|python3)?[ \t]*\n(.*?)```", re.S | re.I)


class KalfaYoluError(Exception):
    pass


# ---------- capturing code ----------

def extract(text: str) -> list[str]:
    """Code from an LLM answer: fenced ```python blocks, or the whole text if it is code."""
    blocks = [m[2] for m in FENCE.finditer(text) if m[1] or not re.match(r"\s*[{<$]", m[2])]
    return blocks or [text]


def capture(db, source, origin=None, examples=None, only=None) -> list[str]:
    """Stores the top-level functions in source. Returns the names stored or updated.

    origin: where the code came from (a file path or a label). Same origin + name = same function.
    examples: {func: ["arg1, arg2", ...]} example calls, optional.
    only: limit to these function names (e.g. the part an agent just edited).
    """
    raw = source.encode("utf-8") if isinstance(source, str) else source
    raw = raw.replace(b"\r\n", b"\n").lstrip(b"\xef\xbb\xbf")
    if len(raw) > MAX_CODE:
        return []
    try:
        funcs = mutate.functions(raw)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return []
    examples = examples if isinstance(examples, dict) else {}
    origin = origin or "snippet-" + hashlib.sha256(raw).hexdigest()[:8]
    stored = []
    for name, fn in funcs.items():
        if "." in name or (only is not None and name not in only):
            continue  # methods need an instance; only top-level functions
        if (fn.end_lineno or 0) - fn.lineno < MIN_LINES:
            continue
        given = examples.get(name)
        given = [e for e in given if isinstance(e, str) and len(e) <= MAX_EXAMPLE_LEN] if isinstance(given, list) else []
        ex = json.dumps(given[:MAX_EXAMPLES], ensure_ascii=False)
        key = hashlib.sha256(f"{origin}:{name}".encode()).digest()
        control = int(key[0] * 100 // 256 < CONTROL_PERCENT)
        old = db.execute("SELECT source FROM units WHERE origin=? AND func=?", (origin, name)).fetchone()
        if old is None:
            db.execute("INSERT INTO units(origin,func,source,examples,added_at,control) VALUES(?,?,?,?,?,?)",
                       (origin, name, raw, ex, time.time(), control))
        elif _body(old["source"], name) != _body(raw, name):
            db.execute("UPDATE units SET source=?,examples=?,inputs=NULL,unchecked=NULL WHERE origin=? AND func=?",
                       (raw, ex, origin, name))
        else:
            continue
        stored.append(name)
    db.commit()
    return stored


def capture_text(db, text, origin=None, examples=None) -> list[str]:
    """Stores the functions in text: plain code, or an AI answer with ```python blocks.

    With several blocks, each gets its own origin (origin#1, origin#2...) so they don't overwrite each other.
    """
    names = []
    blocks = extract(text)
    for i, block in enumerate(blocks):
        label = f"{origin}#{i + 1}" if origin and len(blocks) > 1 else origin
        names += capture(db, block, label, examples)
    return names


def _body(raw, name):
    try:
        fn = mutate.functions(raw).get(name)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None
    return ast.dump(fn) if fn else None


def changed_functions(raw: bytes, new_text: str) -> set[str]:
    """Top-level functions in raw that contain any line of new_text."""
    lines = {x.strip() for x in new_text.splitlines() if len(x.strip()) > 3}
    src = raw.decode("utf-8", "replace").splitlines()
    out = set()
    for name, fn in mutate.functions(raw).items():
        body = {x.strip() for x in src[fn.lineno - 1:fn.end_lineno]}
        if lines & body or (not lines and new_text.strip() in "\n".join(src[fn.lineno - 1:fn.end_lineno])):
            out.add(name)
    return out


def hook(payload: dict, db) -> list[str]:
    """Claude Code PostToolUse payload: Python functions, plus commands and config files for setups."""
    tool, inp = payload.get("tool_name"), payload.get("tool_input") or {}
    path = inp.get("file_path") or ""
    if tool == "Bash" or (tool in ("Write", "Edit", "MultiEdit") and not path.endswith(".py")):
        setups.hook(payload, db)
        return []
    if not path.endswith(".py") or _looks_like_test(path):
        return []
    try:
        p = Path(path)
        if not p.is_file() or p.stat().st_size > MAX_CODE:
            return []
        raw = p.read_bytes()
    except OSError:
        return []
    if tool == "Write":
        only = None
    elif tool == "Edit":
        only = changed_functions(raw, inp.get("new_string") or "")
    elif tool == "MultiEdit":
        only = set()
        for e in inp.get("edits") or []:
            only |= changed_functions(raw, e.get("new_string") or "")
    else:
        return []
    return capture(db, raw, origin=str(Path(path).resolve()), only=only)


def _looks_like_test(path: str) -> bool:
    p = Path(path)
    return (any(x in ("test", "tests") for x in p.parts[:-1])
            or p.name.startswith("test_") or p.name.endswith("_test.py") or p.name == "conftest.py")


# ---------- exercises ----------

def active(db):
    return db.execute("SELECT e.*,u.origin,u.func,u.step,u.added_at FROM exercises e JOIN units u ON u.id=e.unit_id "
                      "WHERE e.result IS NULL ORDER BY e.id DESC LIMIT 1").fetchone()


def _candidates(db, probe):
    now = time.time()
    if probe:
        old = now - PROBE_AFTER * store.DAY
        base = ("SELECT * FROM units u WHERE added_at<=? AND control=? AND unchecked IS NULL {} AND NOT EXISTS("
                "SELECT 1 FROM exercises e WHERE e.unit_id=u.id AND e.probe=1) ORDER BY RANDOM()")
        ctrl = db.execute(base.format(""), (old, 1)).fetchall()
        prac = db.execute(base.format("AND EXISTS(SELECT 1 FROM exercises e WHERE e.unit_id=u.id "
                                      "AND e.result IS NOT NULL)"), (old, 0)).fetchall()
        done = {r[0]: r[1] for r in db.execute(
            "SELECT u.control,COUNT(*) FROM exercises e JOIN units u ON u.id=e.unit_id "
            "WHERE e.probe=1 GROUP BY 1")}
        return ctrl + prac if done.get(1, 0) <= done.get(0, 0) else prac + ctrl
    q = "SELECT * FROM units WHERE control=0 AND unchecked IS NULL AND "
    due = db.execute(q + "due_at<=? ORDER BY due_at", (now,)).fetchall()
    new = db.execute(q + "due_at IS NULL ORDER BY RANDOM()").fetchall()
    return due + new


def _inputs(db, unit):
    """-> (inputs, expected), computing and storing the inputs the first time."""
    raw, func = unit["source"], unit["func"]
    why = oracle.unusable(raw, func)
    if why:
        raise oracle.OracleError(why)
    if unit["inputs"]:
        inputs = json.loads(unit["inputs"])
        expected = oracle.run(raw, func, inputs)
        if sum(r[0] == "ok" for r in expected) >= oracle.MIN_OK:
            return inputs, expected
    inputs, expected = oracle.baseline(raw, func, json.loads(unit["examples"] or "[]"))
    db.execute("UPDATE units SET inputs=? WHERE id=?", (json.dumps(inputs), unit["id"]))
    db.commit()
    return inputs, expected


def _build(db, unit, kind, budget, inputs, expected):
    """Builds an exercise the comparison actually catches. -> (mutant, failing) or None"""
    raw = unit["source"]
    if kind == "write":
        options = [m for m in [mutate.blank(raw, unit["func"])] if m]
    else:
        seen = {(r["op"], r["skill"]) for r in db.execute(
            "SELECT op,skill FROM exercises WHERE unit_id=?", (unit["id"],))}
        options = mutate.mutants(raw, unit["func"])
        random.shuffle(options)
        options.sort(key=lambda m: (m.op, m.skill) in seen)  # unseen kinds first
    for m in options[:8]:
        if budget[0] <= 0:
            return None
        budget[0] -= 1
        try:
            got = oracle.run(m.source, unit["func"], inputs)
        except oracle.OracleError:
            continue  # e.g. the mutant hangs at import time
        diff = oracle.compare(unit["func"], inputs, expected, got)
        if diff:
            return m, "\n".join(diff)
    return None


def file_name(origin: str) -> str:
    name = Path(origin).name if origin.endswith(".py") else ""
    return name if re.fullmatch(r"[\w.-]+\.py", name) else "exercise.py"


def start(db, kind=None, hard=False, probe=False):
    if active(db):
        raise KalfaYoluError(t(
            "An exercise is already open. Use 'kalfayolu show', 'kalfayolu check' or 'kalfayolu giveup'.",
            "Zaten açık bir egzersiz var. 'kalfayolu show', 'kalfayolu check' ya da 'kalfayolu giveup'."))
    units = _candidates(db, probe)
    if not units:
        raise KalfaYoluError(
            t(f"Nothing is ready to measure yet (functions must be {PROBE_AFTER} days old).",
              f"Ölçüm için hazır konu yok (konular {PROBE_AFTER} gün eskimeli).") if probe
            else t("Nothing left for today. Add code your AI wrote with 'kalfayolu add', or try 'kalfayolu lab'.",
                   "Bugünlük konu yok. AI'ın yazdığı kodu 'kalfayolu add' ile ekle ya da 'kalfayolu lab' dene."))
    try:  # decide about the sandbox once, so a missing one doesn't mark every function as ungradable
        oracle.sandbox()
    except oracle.OracleError as e:
        raise KalfaYoluError(str(e)) from e
    budget, skipped = [MAX_RUNS], []
    for unit in units:
        if budget[0] <= 0:
            break
        try:
            budget[0] -= 1
            inputs, expected = _inputs(db, unit)
        except oracle.OracleError as e:
            db.execute("UPDATE units SET unchecked=? WHERE id=?", (str(e), unit["id"]))
            db.commit()
            skipped.append(f"{unit['origin']}::{unit['func']} ({e})")
            continue
        first = "fix" if probe else kind or ("write" if unit["step"] >= 2 and random.random() < .5 else "fix")
        kinds = [first] if kind or probe else [first, "write" if first == "fix" else "fix"]
        for k in kinds:
            built = _build(db, unit, k, budget, inputs, expected)
            if built:
                m, failing = built
                name = file_name(unit["origin"])
                cur = db.execute(
                    "INSERT INTO exercises(unit_id,kind,skill,op,line,original,file,failing,hard,probe,started_at)"
                    " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (unit["id"], k, m.skill, m.op, m.line, unit["source"], name, failing,
                     int(hard), int(probe), time.time()))
                work = store.home() / "work" / str(cur.lastrowid)
                shutil.rmtree(work, ignore_errors=True)
                work.mkdir(parents=True)
                (work / name).write_bytes(m.source)
                db.execute("UPDATE exercises SET workdir=? WHERE id=?", (str(work), cur.lastrowid))
                db.commit()
                return active(db), skipped
        if budget[0] > 0 and not kind and not probe:
            db.execute("UPDATE units SET unchecked=? WHERE id=?",
                       ("no bug the inputs reveal", unit["id"]))
            db.commit()
            skipped.append(f"{unit['origin']}::{unit['func']}")
    msg = t("Couldn't build an exercise this time.", "Bu turda egzersiz üretemedim.")
    if skipped:
        msg += t("\nFunctions I can't grade:\n  ", "\nPuanlayamadığım fonksiyonlar:\n  ") + "\n  ".join(skipped)
    raise KalfaYoluError(msg)


def check(db, ex):
    """Compares your function with the original on the stored inputs."""
    path = Path(ex["workdir"]) / ex["file"]
    if not path.exists():
        raise KalfaYoluError(t("The exercise file is gone. Close it with 'kalfayolu giveup'.",
                              "Çalışma dosyası silinmiş. 'kalfayolu giveup' ile kapat."))
    mine = path.read_bytes()
    db.execute("UPDATE exercises SET attempts=attempts+1 WHERE id=?", (ex["id"],))
    db.commit()
    if len(mine) > MAX_CODE:
        return False, t("The file is too large.", "Dosya çok büyük.")
    try:
        mutate.parse(mine)
    except (SyntaxError, ValueError, RecursionError, MemoryError) as e:
        return False, t("Syntax error: ", "Sözdizimi hatası: ") + str(e)
    if _body(mine, ex["func"]) == _body(ex["original"], ex["func"]):
        return True, ""
    unit = db.execute("SELECT * FROM units WHERE id=?", (ex["unit_id"],)).fetchone()
    inputs = json.loads(unit["inputs"])
    try:
        expected = oracle.run(ex["original"], ex["func"], inputs)
    except oracle.OracleError as e:
        raise KalfaYoluError(str(e)) from e
    try:
        got = oracle.run(mine, ex["func"], inputs)
    except oracle.OracleError as e:
        return False, t("Your code didn't run: ", "Kodun çalışmadı: ") + str(e)
    diff = oracle.compare(ex["func"], inputs, expected, got)
    return not diff, "\n".join(diff)


def finish(db, ex, passed, used_ai=False, why=None):
    """Closes the exercise; returns (result, next date, diff to the original)."""
    hints = db.execute("SELECT hints FROM exercises WHERE id=?", (ex["id"],)).fetchone()[0]
    result = "failed" if not passed else "helped" if hints or used_ai else "solo"
    step, due = store.next_step(ex["step"], result)
    mine = Path(ex["workdir"]) / ex["file"]
    diff = "".join(difflib.unified_diff(
        (mine.read_text("utf-8", "replace") if mine.exists() else "").splitlines(True),
        ex["original"].decode("utf-8", "replace").splitlines(True), t("yours", "senin"), t("original", "orijinal")))
    db.execute("UPDATE exercises SET result=?,used_ai=?,why=?,ended_at=? WHERE id=?",
               (result, int(used_ai), why, time.time(), ex["id"]))
    if not ex["probe"]:  # measuring doesn't affect the review schedule
        db.execute("UPDATE units SET step=?,due_at=? WHERE id=?", (step, due, ex["unit_id"]))
    db.commit()
    shutil.rmtree(ex["workdir"], ignore_errors=True)
    return result, due, diff


def hint(db, ex):
    if ex["probe"]:
        raise KalfaYoluError(t("No hints in a measurement exercise.", "Ölçüm egzersizinde ipucu yok."))
    n = ex["hints"] + 1
    db.execute("UPDATE exercises SET hints=? WHERE id=?", (n, ex["id"]))
    db.commit()
    if ex["kind"] == "write":
        src = ex["original"].decode("utf-8", "replace").splitlines()
        fn = mutate.functions(ex["original"])[ex["func"]]
        body = src[ex["line"] - 1:fn.end_lineno]
        return t("First lines of the original:\n", "Orijinalin ilk satırları:\n") + "\n".join(body[:min(n * 2, max(1, len(body) - 1))])
    tips = [t("Where: ", "Yer: ") + f"{ex['file']}::{ex['func']}",
            t("Kind: ", "Tür: ") + mutate.skill_name(ex["skill"]),
            t("Look at lines ", "Şu satırlara bak: ") + f"{max(1, ex['line'] - 2)}-{ex['line'] + 2}"]
    if not ex["hard"]:
        tips = tips[1:]
    return tips[min(n, len(tips)) - 1]


def report(db):
    rows = db.execute("SELECT * FROM exercises WHERE result IS NOT NULL").fetchall()
    skills = {}
    for r in rows:
        if r["probe"]:
            continue
        s = skills.setdefault(r["skill"], [0, 0])
        s[0] += r["result"] == "solo"
        s[1] += 1
    labs = db.execute("SELECT * FROM lab_runs").fetchall()
    if labs:
        skills["incident"] = [sum(bool(x["cause_ok"] and x["action_ok"]) for x in labs), len(labs)]
    runs = db.execute("SELECT * FROM setup_runs").fetchall()
    if runs:
        skills["setup"] = [sum(r["correct"] == r["total"] for r in runs), len(runs)]
    conf = [(r["confidence"], r["result"] == "solo") for r in rows if r["confidence"] is not None]
    conf += [(x["confidence"], bool(x["cause_ok"] and x["action_ok"])) for x in labs
             if x["confidence"] is not None]
    conf += [(r["confidence"], r["correct"] == r["total"]) for r in runs if r["confidence"] is not None]
    probe = {c: tuple(db.execute(
        "SELECT COUNT(*),COALESCE(SUM(e.result='solo'),0) FROM exercises e JOIN units u ON u.id=e.unit_id "
        "WHERE e.probe=1 AND e.result IS NOT NULL AND u.control=?", (c,)).fetchone()) for c in (0, 1)}
    units = db.execute("SELECT COUNT(*),COALESCE(SUM(control),0),COALESCE(SUM(due_at IS NOT NULL),0) FROM units").fetchone()
    return {"skills": {mutate.skill_name(k): {"solo": v[0], "total": v[1]} for k, v in skills.items()},
            "confidence": ({"expected": round(sum(c for c, _ in conf) / len(conf)),
                         "actual": round(100 * sum(o for _, o in conf) / len(conf)), "n": len(conf)} if conf else None),
            "probe": {"practiced": {"n": probe[0][0], "solved": probe[0][1]},
                      "control": {"n": probe[1][0], "solved": probe[1][1]}},
            "functions": {"total": units[0], "control": units[1], "started": units[2]},
            "sandbox": _sandbox_name(),
            "unchecked": [f"{r['origin']}::{r['func']} ({r['unchecked']})" for r in db.execute(
                "SELECT origin,func,unchecked FROM units WHERE unchecked IS NOT NULL ORDER BY origin")]}


def _sandbox_name():
    try:
        return oracle.sandbox()
    except oracle.OracleError:
        return None


def counts(db):
    now = time.time()
    def q(sql, *args):
        return db.execute(sql, args).fetchone()[0]

    return {"due": q("SELECT COUNT(*) FROM units WHERE control=0 AND unchecked IS NULL AND due_at<=?", now),
            "new": q("SELECT COUNT(*) FROM units WHERE control=0 AND unchecked IS NULL AND due_at IS NULL"),
            "setups": setups.due_count(db),
            "open": active(db) is not None}
