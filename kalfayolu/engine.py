"""Scanning, exercise generation and grading."""
from __future__ import annotations

import difflib
import hashlib
import io
import os
import random
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

from . import mutate, store
from .i18n import t

AGENT = re.compile(
    r"(co-authored-by:.*(claude|copilot|cursor|codex|devin|gemini|aider|jules|windsurf))"
    r"|(generated (with|by).*(claude|codex|cursor|copilot|gemini))", re.I)
MAX_RUNS = 12        # max test runs per "next"
PROBE_AFTER = 21     # days
CONTROL_PERCENT = 20


class KalfaYoluError(Exception):
    pass


def git(repo, *args, binary=False):
    p = subprocess.run(["git", "-C", str(repo), *args], capture_output=True)
    if p.returncode:
        raise KalfaYoluError(p.stderr.decode(errors="replace").strip() or "git error")
    return p.stdout if binary else p.stdout.decode(errors="replace")


def is_test(path: str) -> bool:
    p = Path(path)
    return (any(x in ("test", "tests") for x in p.parts[:-1])
            or p.name.startswith("test_") or p.name.endswith("_test.py")
            or p.name in ("conftest.py", "pytest.ini", "tox.ini", "setup.cfg",
                          "pyproject.toml", "sitecustomize.py"))


# ---------- repositories and scanning ----------

def add_repo(db, path, test_cmd=None, timeout=120):
    root = Path(git(path, "rev-parse", "--show-toplevel").strip())
    if not test_cmd:
        venv = next((root / v / "bin/python" for v in (".venv", "venv")
                     if (root / v / "bin/python").exists()), sys.executable)
        test_cmd = f"{shlex.quote(str(venv))} -m pytest -q -x -p no:cacheprovider"
    db.execute("INSERT INTO repos(path,test_cmd,timeout) VALUES(?,?,?) ON CONFLICT(path) "
               "DO UPDATE SET test_cmd=excluded.test_cmd, timeout=excluded.timeout, good_sha=NULL",
               (str(root), test_cmd, timeout))
    db.commit()
    return db.execute("SELECT * FROM repos WHERE path=?", (str(root),)).fetchone()


def _changed_lines(repo, sha):
    """file -> new line numbers touched by the commit."""
    out, cur = {}, None
    diff = git(repo, "-c", "core.quotepath=off", "show", "--format=", "--unified=0",
               "--no-ext-diff", "--no-color", "--src-prefix=a/", "--dst-prefix=b/", sha, "--", "*.py")
    for line in diff.splitlines():
        if line.startswith("+++ "):
            cur = line[6:].rstrip("\t") if line.startswith("+++ b/") else None
        elif line.startswith("@@") and cur:
            m = re.search(r"\+(\d+)(?:,(\d+))?", line)
            a, n = int(m[1]), int(m[2] or 1)
            out.setdefault(cur, set()).update(range(a, a + max(n, 1)))
    return out


def scan(db, repo, days=90, all_commits=False):
    root = repo["path"]
    log = git(root, "log", f"--since={days} days ago", "--no-merges",
              "--format=%H%x1f%s%x1f%B%x1e")
    commits = [c.strip("\n").split("\x1f") for c in log.split("\x1e") if c.strip()]
    picked = [c for c in commits if all_commits or AGENT.search(c[2])]
    head, added = {}, 0
    for sha, subject, _ in picked:
        for file, lines in _changed_lines(root, sha).items():
            if is_test(file):
                continue
            try:
                if file not in head:
                    head[file] = mutate.functions(git(root, "show", f"HEAD:{file}", binary=True))
                then = mutate.functions(git(root, "show", f"{sha}:{file}", binary=True))
            except (KalfaYoluError, SyntaxError, ValueError):
                continue
            for name, fn in then.items():
                now = head[file].get(name)
                if (now is None or now.end_lineno - now.lineno < 3
                        or not lines & set(range(fn.lineno, fn.end_lineno + 1))):
                    continue
                key = hashlib.sha256(f"{root}:{file}:{name}".encode()).digest()
                control = int(key[0] * 100 // 256 < CONTROL_PERCENT)
                added += db.execute(
                    "INSERT OR IGNORE INTO units(repo_id,file,func,commit_sha,commit_msg,added_at,control)"
                    " VALUES(?,?,?,?,?,?,?)",
                    (repo["id"], file, name, sha, subject, time.time(), control)).rowcount
    db.commit()
    return {"commits": len(commits), "agent": len(picked), "added": added}


# ---------- running tests ----------

def checkout(repo_path, sha, dest: Path):
    dest.mkdir(parents=True, exist_ok=True)
    data = git(repo_path, "archive", "--format=tar", sha, binary=True)
    with tarfile.open(fileobj=io.BytesIO(data)) as t:
        if hasattr(tarfile, "tar_filter"):
            t.extractall(dest, filter="tar")
        else:
            t.extractall(dest)


def run_tests(repo, cwd: Path):
    """-> (state, output); state: pass | fail | error | timeout"""
    path = os.pathsep.join([str(cwd), str(cwd / "src"), os.environ.get("PYTHONPATH", "")])
    env = dict(os.environ, PYTHONPATH=path.rstrip(os.pathsep), PYTHONDONTWRITEBYTECODE="1",
               PY_COLORS="0", NO_COLOR="1")
    try:
        p = subprocess.run(shlex.split(repo["test_cmd"]), cwd=cwd, env=env, text=True,
                           errors="replace", timeout=repo["timeout"], stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    except subprocess.TimeoutExpired:
        return "timeout", t(f"did not finish within {repo['timeout']} s", f"{repo['timeout']} saniyede bitmedi")
    except OSError as e:
        return "error", str(e)
    if p.returncode == 0:
        return "pass", p.stdout
    # pytest: 1 = tests failed; anything else is a collection/usage error
    bad = "pytest" in repo["test_cmd"] and p.returncode != 1
    return ("error" if bad else "fail"), p.stdout


def _failing(output):
    output = re.sub(r"\x1b\[[0-9;]*m", "", output)
    names = re.findall(r"^FAILED (\S+)", output, re.M)
    return "\n".join(names) or "\n".join(output.strip().splitlines()[-5:])


def _ensure_baseline(db, repo, sha):
    if repo["good_sha"] == sha:
        return
    with tempfile.TemporaryDirectory(prefix="kalfayolu-") as tmp:
        checkout(repo["path"], sha, Path(tmp))
        state, out = run_tests(repo, Path(tmp))
    if state != "pass":
        raise KalfaYoluError(
            t(f"Tests don't pass on the clean code ({state}), so I can't generate an exercise.\n",
              f"Testler temiz kodda geçmiyor ({state}), egzersiz üretemem.\n")
            + t("Command: ", "Komut: ") + repo["test_cmd"] + t("\n--- last lines ---\n", "\n--- son satırlar ---\n")
            + "\n".join(out.strip().splitlines()[-12:])
            + t("\nSet the right command with 'kalfayolu init <repo> --test-cmd \"...\"' (use absolute paths).",
                "\nDoğru komutu 'kalfayolu init <repo> --test-cmd \"...\"' ile ver (yollar mutlak olsun)."))
    db.execute("UPDATE repos SET good_sha=? WHERE id=?", (sha, repo["id"]))
    db.commit()


# ---------- exercises ----------

def active(db):
    return db.execute("SELECT e.*,u.file,u.func,u.step,u.repo_id,u.commit_sha,u.commit_msg "
                      "FROM exercises e JOIN units u ON u.id=e.unit_id "
                      "WHERE e.result IS NULL ORDER BY e.id DESC LIMIT 1").fetchone()


def _candidates(db, probe):
    now = time.time()
    if probe:
        old = now - PROBE_AFTER * store.DAY
        base = ("SELECT * FROM units u WHERE added_at<=? AND control=? {} AND NOT EXISTS("
                "SELECT 1 FROM exercises e WHERE e.unit_id=u.id AND e.probe=1) ORDER BY RANDOM()")
        ctrl = db.execute(base.format(""), (old, 1)).fetchall()
        prac = db.execute(base.format("AND EXISTS(SELECT 1 FROM exercises e WHERE e.unit_id=u.id "
                                      "AND e.result IS NOT NULL)"), (old, 0)).fetchall()
        done = {r[0]: r[1] for r in db.execute(
            "SELECT u.control,COUNT(*) FROM exercises e JOIN units u ON u.id=e.unit_id "
            "WHERE e.probe=1 GROUP BY 1")}
        return ctrl + prac if done.get(1, 0) <= done.get(0, 0) else prac + ctrl
    due = db.execute("SELECT * FROM units WHERE control=0 AND due_at<=? ORDER BY due_at", (now,)).fetchall()
    new = db.execute("SELECT * FROM units WHERE control=0 AND due_at IS NULL ORDER BY RANDOM()").fetchall()
    return due + new


def _build(db, repo, unit, sha, kind, budget):
    """Builds an exercise the tests actually catch. budget: [runs left]"""
    try:
        raw = git(repo["path"], "show", f"{sha}:{unit['file']}", binary=True)
        if kind == "write":
            options = [m for m in [mutate.blank(raw, unit["func"])] if m]
        else:
            seen = {(r["op"], r["skill"]) for r in db.execute(
                "SELECT op,skill FROM exercises WHERE unit_id=?", (unit["id"],))}
            options = mutate.mutants(raw, unit["func"])
            random.shuffle(options)
            options.sort(key=lambda m: (m.op, m.skill) in seen)  # unseen kinds first
    except (KalfaYoluError, SyntaxError, ValueError):
        return None, True
    if not options:
        return None, True
    with tempfile.TemporaryDirectory(prefix="kalfayolu-") as tmp:
        checkout(repo["path"], sha, Path(tmp))
        target = Path(tmp) / unit["file"]
        for m in options[:6]:
            if budget[0] <= 0:
                return None, False
            budget[0] -= 1
            target.write_bytes(m.source)
            state, out = run_tests(repo, Path(tmp))
            if state == "fail":
                return (m, raw, _failing(out)), True
    return None, True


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
            else t("Nothing left for today. Use 'kalfayolu scan' for new code or 'kalfayolu lab' for incidents.",
                   "Bugünlük konu yok. Yeni kod için 'kalfayolu scan', olay analizi için 'kalfayolu lab'."))
    budget, untested, failed_repos = [MAX_RUNS], [], {}
    for unit in units:
        if budget[0] <= 0:
            break
        repo = db.execute("SELECT * FROM repos WHERE id=?", (unit["repo_id"],)).fetchone()
        if repo["id"] in failed_repos:
            continue
        try:
            sha = git(repo["path"], "rev-parse", "HEAD").strip()
            if unit["untested_sha"] == sha:
                continue
            _ensure_baseline(db, repo, sha)
        except KalfaYoluError as e:
            failed_repos[repo["id"]] = f"{repo['path']}: {e}"
            continue
        first = "fix" if probe else kind or ("write" if unit["step"] >= 2 and random.random() < .5 else "fix")
        kinds = [first] if kind or probe else [first, "write" if first == "fix" else "fix"]
        complete = True
        for k in kinds:
            built, finished = _build(db, repo, unit, sha, k, budget)
            complete &= finished
            if built:
                m, raw, failing = built
                cur = db.execute(
                    "INSERT INTO exercises(unit_id,kind,skill,op,line,head_sha,original,failing,hard,probe,started_at)"
                    " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (unit["id"], k, m.skill, m.op, m.line, sha, raw, failing, int(hard), int(probe), time.time()))
                work = store.home() / "work" / str(cur.lastrowid)
                shutil.rmtree(work, ignore_errors=True)
                checkout(repo["path"], sha, work)
                (work / unit["file"]).write_bytes(m.source)
                db.execute("UPDATE exercises SET workdir=? WHERE id=?", (str(work), cur.lastrowid))
                db.commit()
                return active(db), untested
        if complete and not kind and not probe:
            db.execute("UPDATE units SET untested_sha=? WHERE id=?", (sha, unit["id"]))
            db.commit()
            untested.append(f"{unit['file']}::{unit['func']}")
    if failed_repos:
        raise KalfaYoluError("\n\n".join(failed_repos.values()))
    msg = t("Couldn't build an exercise that the tests catch this time.",
            "Bu turda testlerin yakaladığı bir egzersiz üretemedim.")
    if untested:
        msg += t("\nFunctions your tests don't protect:\n  ", "\nTestlerin korumadığı fonksiyonlar:\n  ") + "\n  ".join(untested)
    raise KalfaYoluError(msg)


def check(db, ex):
    """Tries the solution on a clean copy; changes to test files are ignored."""
    repo = db.execute("SELECT * FROM repos WHERE id=?", (ex["repo_id"],)).fetchone()
    work = Path(ex["workdir"])
    if not work.exists():
        raise KalfaYoluError(t("The exercise folder is gone. Close it with 'kalfayolu giveup'.",
                              "Çalışma klasörü silinmiş. 'kalfayolu giveup' ile kapat."))
    with tempfile.TemporaryDirectory(prefix="kalfayolu-") as tmp:
        checkout(repo["path"], ex["head_sha"], Path(tmp))
        for f in work.rglob("*.py"):
            rel = f.relative_to(work)
            if f.is_symlink() or is_test(str(rel)) or "__pycache__" in rel.parts:
                continue
            dst = Path(tmp) / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(f.read_bytes())
        state, out = run_tests(repo, Path(tmp))
    db.execute("UPDATE exercises SET attempts=attempts+1 WHERE id=?", (ex["id"],))
    db.commit()
    return state == "pass", out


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
        skills["incident"] = [sum(bool(l["cause_ok"] and l["action_ok"]) for l in labs), len(labs)]
    conf = [(r["confidence"], r["result"] == "solo") for r in rows if r["confidence"] is not None]
    conf += [(l["confidence"], bool(l["cause_ok"] and l["action_ok"])) for l in labs
             if l["confidence"] is not None]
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
            "unprotected": [f"{r['file']}::{r['func']}" for r in db.execute(
                "SELECT file,func FROM units WHERE untested_sha IS NOT NULL ORDER BY file")]}


def counts(db):
    now = time.time()
    q = lambda s, *a: db.execute(s, a).fetchone()[0]
    return {"due": q("SELECT COUNT(*) FROM units WHERE control=0 AND due_at<=?", now),
            "new": q("SELECT COUNT(*) FROM units WHERE control=0 AND due_at IS NULL"),
            "open": active(db) is not None}
