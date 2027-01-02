"""Setups: installations and configuration an AI did for you, turned into something you learn.

Recording: a Claude Code hook stores the commands and config files of a session; an agent can send the steps
with the reason for each (MCP); a pasted chat answer gives its shell and config blocks.
Practice: first a walkthrough (you explain each step before you see why), then reviews with fill-in-the-blank,
ordering and "why" questions. Answers are compared with what was recorded, so no LLM is needed.
"""
from __future__ import annotations

import random
import re
import shlex
import time
from pathlib import Path

from . import store
from .i18n import t
from .labs import redact

MAX_STEPS = 60
MAX_FILE = 20_000
OUTPUT = 400

TRIVIAL = {
    "ls", "cd", "pwd", "cat", "echo", "printf", "head", "tail", "less", "more", "grep", "rg", "find", "which",
    "whoami", "wc", "file", "stat", "tree", "true", "false", "sleep", "clear", "man", "history", "type", "date",
    "diff", "sort", "uniq", "jq", "awk", "sed", "test", "[", "kalfayolu", "open", "code", "vim", "nano",
    "env", "printenv", "set", "declare", "security", "pass", "op", "gpg", "base64", "xxd", "strings",
}
# Files that hold credentials are never recorded, whatever their extension.
SENSITIVE = re.compile(r"(?i)(credential|secret|token|password|passwd|private|id_rsa|id_ed25519|id_ecdsa"
                       r"|service[-_]?account|\.pem$|\.key$|\.p12$|\.pfx$|^\.npmrc$|^\.pypirc$|^\.netrc$|auth\.json$"
                       r"|kubeconfig)")


def sensitive(path: str) -> bool:
    p = Path(path)
    return bool(SENSITIVE.search(p.name)) or (p.name == "config" and p.parent.name in (".kube", ".docker", ".aws"))
LIMITS = {"title": 200, "command": 2000, "why": 1000, "pitfall": 1000, "output": 400, "file": 500}
MAX_TEXT = 1_000_000  # bytes of pasted text
TRIVIAL_SUB = re.compile(r"^(git (status|diff|log|show|add|commit|push|pull|branch|checkout|switch|stash|fetch)"
                         r"|python3? -c|pytest|npm (run |test)|yarn (test|run)|go test|cargo test)\b")
SETUP_VERB = re.compile(
    r"\b(install|apt(-get)?|brew|dnf|yum|apk|pacman|pipx?|npm i\b|npm install|pnpm add|yarn add|uv (add|pip|tool)"
    r"|docker|podman|compose|kubectl|helm|minikube|kind|systemctl|service|launchctl|chmod|chown|ln -s|useradd"
    r"|usermod|ufw|iptables|certbot|openssl|ssh-keygen|ssh-copy-id|terraform|ansible|make install|curl|wget"
    r"|tar|unzip|export|source|createdb|psql|mysql|redis-cli|nginx|caddy|gcloud|aws|az|update-alternatives)\b")
CONFIG_EXT = {".yml", ".yaml", ".toml", ".ini", ".cfg", ".conf", ".json", ".env", ".service", ".sh",
              ".properties", ".plist", ".hcl", ".tf"}
CONFIG_NAMES = {"dockerfile", "makefile", "caddyfile", "procfile", "vagrantfile", "nginx.conf", ".env"}
SHELL_LANGS = {"bash", "sh", "shell", "console", "zsh", "terminal", "powershell", "ps1", "cmd"}
FILE_LANGS = {"yaml", "yml", "toml", "ini", "conf", "nginx", "dockerfile", "json", "env", "dotenv", "hcl",
              "properties", "systemd", "caddy", "apache", "xml"}
FENCE = re.compile(r"```[ \t]*([\w+-]*)[^\n]*\n(.*?)```", re.S)


# ---------- recording ----------

def _main_word(cmd: str) -> str:
    words = cmd.strip().split()
    while words and (words[0] in ("sudo", "env", "time", "nohup") or re.match(r"\w+=", words[0])):
        words = words[1:]
    return words[0].rsplit("/", 1)[-1] if words else ""


def meaningful(cmd: str) -> bool:
    c = cmd.strip()
    word = _main_word(c)
    return (bool(word) and len(c) <= LIMITS["command"] and word not in TRIVIAL
            and not TRIVIAL_SUB.match(c.removeprefix("sudo ")))


def is_config(path: str) -> bool:
    p = Path(path)
    if sensitive(path):
        return False
    if "node_modules" in p.parts or p.name in ("package-lock.json", "yarn.lock", "poetry.lock"):
        return False
    return p.suffix.lower() in CONFIG_EXT or p.name.lower() in CONFIG_NAMES or p.name.startswith(".env")


def _mask(path: str, text: str) -> str:
    if Path(path or "").name.startswith(".env") or path == "env":
        text = re.sub(r"(?m)^(\s*(?:export\s+)?[\w.]+\s*=\s*).+$", r"\1***", text)
    return redact(text)


def _setup_for(db, source, session, title=None, cwd=None):
    row = db.execute("SELECT * FROM setups WHERE source=? AND session=? AND hidden=0", (source, session)).fetchone()
    now = time.time()
    if row:
        db.execute("UPDATE setups SET updated_at=? WHERE id=?", (now, row["id"]))
        return row["id"]
    return db.execute("INSERT INTO setups(source,session,title,cwd,created_at,updated_at) VALUES(?,?,?,?,?,?)",
                      (source, session, title, cwd, now, now)).lastrowid


def _add_step(db, setup_id, kind, text, path=None, output=None, why=None, pitfall=None):
    n = db.execute("SELECT COUNT(*) FROM setup_steps WHERE setup_id=?", (setup_id,)).fetchone()[0]
    if kind == "file":
        old = db.execute("SELECT id FROM setup_steps WHERE setup_id=? AND kind='file' AND path=?",
                         (setup_id, path)).fetchone()
        if old:  # a file edited twice: keep its final content
            db.execute("UPDATE setup_steps SET text=? WHERE id=?", (text, old["id"]))
            return
    elif db.execute("SELECT 1 FROM setup_steps WHERE setup_id=? AND kind='cmd' AND text=?",
                    (setup_id, text)).fetchone():
        return  # the same command again (a retry): keep the first
    if n >= MAX_STEPS:
        return
    last = next((x.strip() for x in reversed((output or "").splitlines()) if x.strip()), "")
    db.execute("INSERT INTO setup_steps(setup_id,idx,kind,text,path,output,why,pitfall) VALUES(?,?,?,?,?,?,?,?)",
               (setup_id, n, kind, text, path, redact(last[:OUTPUT]) or None, why, pitfall))


def record_command(db, session, command, output="", cwd=None):
    if not meaningful(command):
        return False
    sid = _setup_for(db, "hook", str(session or "default")[:200], cwd=str(cwd or "")[:1000] or None)
    _add_step(db, sid, "cmd", redact(command.strip()), output=(output or "")[-5000:])
    db.commit()
    return True


def record_file(db, session, path, cwd=None):
    if not is_config(path):
        return False
    try:
        p = Path(path)
        if p.stat().st_size > MAX_FILE:
            return False
        text = p.read_text("utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    sid = _setup_for(db, "hook", str(session or "default")[:200], cwd=str(cwd or "")[:1000] or None)
    _add_step(db, sid, "file", _mask(path, text), path=str(path))
    db.commit()
    return True


def hook(payload: dict, db) -> bool:
    tool, inp = payload.get("tool_name"), payload.get("tool_input") or {}
    session, cwd = payload.get("session_id"), payload.get("cwd")
    if not isinstance(inp, dict):
        return False
    if tool == "Bash":
        resp = payload.get("tool_response") or {}
        out = str(resp.get("stdout") or "")[-5000:] if isinstance(resp, dict) else ""
        cmd = inp.get("command")
        return isinstance(cmd, str) and record_command(db, session, cmd, out, cwd)
    if tool in ("Write", "Edit", "MultiEdit") and isinstance(inp.get("file_path"), str):
        return record_file(db, session, inp["file_path"], cwd)
    return False


def validate(d) -> list[str]:
    err = []
    if not isinstance(d, dict):
        return ["a setup must be an object"]
    if not isinstance(d.get("title"), str) or not d["title"].strip():
        err.append("title: must be non-empty text")
    elif len(d["title"]) > LIMITS["title"]:
        err.append(f"title: longer than {LIMITS['title']} characters")
    steps = d.get("steps")
    if not isinstance(steps, list) or not 2 <= len(steps) <= MAX_STEPS:
        return err + [f"steps: needs 2 to {MAX_STEPS} items"]
    for i, s in enumerate(steps):
        if not isinstance(s, dict):
            err.append(f"steps[{i}]: must be an object")
            continue
        has_cmd = isinstance(s.get("command"), str) and s["command"].strip()
        has_file = isinstance(s.get("file"), str) and isinstance(s.get("content"), str) and s["content"].strip()
        if not has_cmd and not has_file:
            err.append(f"steps[{i}]: needs command, or file and content")
        if has_file and sensitive(s["file"]):
            err.append(f"steps[{i}]: credential files are not recorded")
        if has_file and len(s["content"]) > MAX_FILE:
            err.append(f"steps[{i}]: content is longer than {MAX_FILE} characters")
        for k, n in LIMITS.items():
            if isinstance(s.get(k), str) and len(s[k]) > n:
                err.append(f"steps[{i}].{k}: longer than {n} characters")
        if not isinstance(s.get("why"), str) or not s["why"].strip():
            err.append(f"steps[{i}]: why must be non-empty text")
    return err


def save(db, d) -> int:
    """A setup described by the agent: real commands and files, with why each step was needed."""
    err = validate(d)
    if err:
        raise ValueError("; ".join(err))
    now = time.time()
    # The hook may have recorded the same work without reasons; the described version replaces it.
    db.execute("UPDATE setups SET hidden=1 WHERE source='hook' AND hidden=0 AND updated_at>=?", (now - 12 * 3600,))
    sid = db.execute("INSERT INTO setups(source,session,title,created_at,updated_at) VALUES('agent',?,?,?,?)",
                     (f"agent-{now}", redact(d["title"].strip()), now, now)).lastrowid
    for s in d["steps"]:
        why, pit = redact(s["why"].strip()), redact(s.get("pitfall") or "").strip() or None
        if s.get("command"):
            _add_step(db, sid, "cmd", redact(s["command"].strip()), output=redact(s.get("output") or ""),
                      why=why, pitfall=pit)
        else:
            _add_step(db, sid, "file", _mask(s["file"], s["content"])[:MAX_FILE], path=s["file"], why=why, pitfall=pit)
    db.commit()
    return sid


def from_text(db, text, title=None) -> int | None:
    """Shell and config blocks from a pasted chat answer. The sentence before a block is its reason."""
    if len(text) > MAX_TEXT:
        return None
    steps: list[tuple[str, str, str | None, str | None]] = []
    for m in FENCE.finditer(text):
        lang, body = m[1].lower(), m[2]
        before = [x.strip(" :#*") for x in text[:m.start()].splitlines() if x.strip()]
        why = before[-1][:300] if before and not before[-1].startswith("```") else None
        if lang in SHELL_LANGS:
            for line in re.sub(r"\\\n\s*", " ", body).splitlines():
                line = re.sub(r"^\s*(\$|#|>|PS>)\s+", "", line).strip() if not line.lstrip().startswith("#!") else ""
                if line and not line.startswith("#") and meaningful(line):
                    steps.append(("cmd", line, None, why))
        elif lang in FILE_LANGS and body.strip() and len(body) <= MAX_FILE:
            name = re.search(r"([\w./-]+\.(ya?ml|toml|ini|conf|json|env|service)|Dockerfile|\.env)\b",
                             "\n".join(before[-2:]))
            steps.append(("file", body, name[1] if name else lang, why))
    if len(steps) < 2:
        return None
    now = time.time()
    sid = db.execute("INSERT INTO setups(source,session,title,created_at,updated_at) VALUES('paste',?,?,?,?)",
                     (f"paste-{now}", title, now, now)).lastrowid
    for kind, body, path, why in steps:
        _add_step(db, sid, kind, _mask(path or "", body) if kind == "file" else redact(body), path=path,
                  why=redact(why) if why else None)
    db.commit()
    return sid


# ---------- listing ----------

def steps(db, sid):
    return [dict(r) for r in db.execute("SELECT * FROM setup_steps WHERE setup_id=? ORDER BY idx", (sid,))]


def visible(db, row) -> bool:
    if row["hidden"]:
        return False
    st = steps(db, row["id"])
    if row["source"] != "hook":
        return len(st) >= 2
    verbs = sum(bool(SETUP_VERB.search(s["text"])) for s in st if s["kind"] == "cmd")
    files = sum(s["kind"] == "file" for s in st)
    return verbs >= 2 or (verbs >= 1 and files >= 1)


def title(db, row) -> str:
    if row["title"]:
        return row["title"]
    tools = []
    for s in steps(db, row["id"]):
        w = _main_word(s["text"]) if s["kind"] == "cmd" else Path(s["path"] or "").name
        if w and w not in tools:
            tools.append(w)
    where = Path(row["cwd"]).name if row["cwd"] else ""
    return (t("Setup", "Kurulum") + (f" ({where})" if where else "") + ": " + ", ".join(tools[:5]))


def listing(db):
    return [r for r in db.execute("SELECT * FROM setups ORDER BY updated_at DESC") if visible(db, r)]


def due_count(db):
    now = time.time()
    return sum(1 for r in listing(db) if r["learned_at"] is None or (r["due_at"] or 0) <= now)


# ---------- questions ----------

def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s.strip().strip("'\"`").strip())  # case matters: -I is not -i


def _cloze_cmd(step, rnd):
    cmd = step["text"]
    if "\n" in cmd or len(cmd) > 200:
        return None
    try:
        words = shlex.split(cmd)
    except ValueError:
        words = cmd.split()
    head = cmd.find(_main_word(cmd)) + len(_main_word(cmd)) if _main_word(cmd) else 0
    options = []
    for i, w in enumerate(words[1:], 1):
        if (len(w) < 2 or w in ("sudo", "-y", "--yes", "&&", "||", "|", ";") or "***" in w
                or w == _main_word(cmd) or cmd.find(w, head) < 0):
            continue
        weight = 3 if words[i - 1].startswith("-") or w.startswith("--") or re.search(r"\d{2,5}", w) else 1
        options += [w] * weight
    if not options:
        return None
    w = rnd.choice(options)
    at = cmd.find(w, head)
    return {"type": "cloze", "step": step["idx"],
            "prompt": t("Fill in the blank:", "Boşluğu doldur:") + "\n    " + cmd[:at] + "____" + cmd[at + len(w):],
            "answer": w}


CONF_LINE = re.compile(r"^(\s*)([\w.\-/\[\]]+)(\s*[:=]\s*|\s+)([^#;{}\n]*?[^\s#;{}])(\s*;?\s*(#.*)?)$")


def _cloze_file(step, rnd):
    lines = step["text"].splitlines()
    picks = []
    for i, line in enumerate(lines):
        m = CONF_LINE.match(line) if len(line) <= 300 else None
        if m and "***" not in m[4] and 1 <= len(m[4]) <= 60 and not line.lstrip().startswith(("#", "//")):
            picks.append((i, m))
    if not picks:
        return None
    i, m = rnd.choice(picks)
    ctx = lines[max(0, i - 3):i] + [m[1] + m[2] + m[3] + "____" + m[5]] + lines[i + 1:i + 4]
    return {"type": "cloze", "step": step["idx"],
            "prompt": t(f"Fill in the blank in {Path(step['path']).name}:", f"{Path(step['path']).name} içindeki boşluğu doldur:")
                      + "\n    " + "\n    ".join(ctx),
            "answer": m[4]}


def _order(cmds, rnd):
    if len(cmds) < 3:
        return None
    k = min(5, len(cmds))
    start = rnd.randrange(0, len(cmds) - k + 1)
    window = cmds[start:start + k]
    if len({s["text"] for s in window}) < k:
        return None
    shown = window[:]
    while shown == window:
        rnd.shuffle(shown)
    return {"type": "order", "prompt": t("Put these steps in the order they were run (e.g. 2 1 3):",
                                         "Bu adımları çalıştırıldıkları sıraya koy (örn. 2 1 3):"),
            "options": [s["text"] for s in shown],
            "answer": " ".join(str(shown.index(s) + 1) for s in window)}


def _why(step, others, rnd):
    wrong = list(dict.fromkeys(o["why"] for o in others if o["why"] and o["why"] != step["why"]))
    if not step["why"] or len(wrong) < 2:
        return None
    opts = rnd.sample(wrong, min(3, len(wrong))) + [step["why"]]
    rnd.shuffle(opts)
    what = step["text"] if step["kind"] == "cmd" else step["path"]
    return {"type": "why", "step": step["idx"],
            "prompt": t("Why was this step needed?", "Bu adım neden gerekliydi?") + "\n    " + what,
            "options": opts, "answer": str(opts.index(step["why"]) + 1)}


def questions(st, rnd=None, n=4):
    """A mix of question types from the recorded steps."""
    rnd = rnd or random.Random()
    pool = {"cloze": [], "order": [], "why": []}
    for s in st:
        q = _cloze_cmd(s, rnd) if s["kind"] == "cmd" else _cloze_file(s, rnd)
        if q:
            pool["cloze"].append(q)
        q = _why(s, st, rnd)
        if q:
            pool["why"].append(q)
    q = _order([s for s in st if s["kind"] == "cmd"], rnd)
    if q:
        pool["order"].append(q)
    for v in pool.values():
        rnd.shuffle(v)
    out = []
    while len(out) < n and any(pool.values()):
        for k in ("cloze", "why", "order"):
            if pool[k] and len(out) < n:
                out.append(pool[k].pop())
    rnd.shuffle(out)
    return out


def grade(q, answer: str) -> bool:
    if q["type"] == "cloze":
        return _norm(answer) == _norm(q["answer"])
    return " ".join(re.findall(r"\d+", answer)) == q["answer"]


def finish_learn(db, sid):
    db.execute("UPDATE setups SET learned_at=?, step=0, due_at=? WHERE id=?",
               (time.time(), time.time() + store.LADDER[0] * store.DAY, sid))
    db.commit()


def record(db, sid, total, correct, confidence):
    row = db.execute("SELECT step FROM setups WHERE id=?", (sid,)).fetchone()
    outcome = "solo" if correct == total else "helped" if correct * 2 >= total else "failed"
    step, due = store.next_step(row["step"], outcome)
    db.execute("INSERT INTO setup_runs(setup_id,total,correct,confidence,at) VALUES(?,?,?,?,?)",
               (sid, total, correct, confidence, time.time()))
    db.execute("UPDATE setups SET step=?,due_at=? WHERE id=?", (step, due, sid))
    db.commit()
    return outcome, due
