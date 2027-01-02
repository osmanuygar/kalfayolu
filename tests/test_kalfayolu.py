import ast
import json
import os
import random
import subprocess
import sys
import time
from pathlib import Path

import pytest

from kalfayolu import engine, labs, mutate, setups, store

CODE = '''"""Fiyat."""


def total(items, limit=100):
    """Toplar."""
    if not items:
        return 0  # bos sepet
    s = 0
    for x in items:
        if x < 0:
            raise ValueError("negatif")
        s += x
    return s - 10 if s >= limit and len(items) > 1 else s


class Cart:
    def untested(self, a, b):
        c = a + b
        d = c * 2
        return d
'''


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("KALFAYOLU_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("KALFAYOLU_LANG", raising=False)
    monkeypatch.setattr(engine, "CONTROL_PERCENT", 0)
    db = store.connect()
    return db, tmp_path


def add_total(db):
    assert engine.capture(db, CODE, "price.py") == ["total"]  # Cart.untested is a method: skipped


def solve(ex):
    (Path(ex["workdir"]) / ex["file"]).write_bytes(ex["original"])


def test_mutants_are_single_valid_changes():
    ms = mutate.mutants(CODE.encode(), "total")
    assert {m.skill for m in ms} >= {"boundary", "logic", "arithmetic", "guard"}
    for m in ms:
        ast.parse(m.source)
        assert m.source != CODE.encode()
        assert m.op == "drop-guard" or m.source.count(b"\n") == CODE.count("\n")


def test_mutation_with_turkish_chars():
    raw = 'def f(a, b):\n    x = "ığüşöç"; ok = "ş" != a and b < 3\n    y = 1\n    return ok\n'.encode()
    ms = mutate.mutants(raw, "f")
    assert any(b'b <= 3' in m.source for m in ms)
    assert any('"ş" == a'.encode() in m.source for m in ms)


def test_capture_from_llm_answer(env):
    db = env[0]
    answer = "Sure:\n```python\n" + CODE + "\nif __name__ == '__main__':\n    total([1])\n```\nDone."
    blocks = engine.extract(answer)
    assert len(blocks) == 1 and "def total" in blocks[0]
    assert engine.capture(db, blocks[0]) == ["total"]
    assert engine.capture(db, blocks[0]) == []  # same code again: nothing new
    assert engine.capture(db, "not python at all {") == []


def test_capture_text_keeps_blocks_apart(env):
    db, _ = env
    answer = ("```python\n" + CODE + "```\nand\n```python\n"
              "def other(a):\n    b = a\n    c = b\n    return c\n```\n")
    assert engine.capture_text(db, answer, "chat") == ["total", "other"]
    assert {r["origin"] for r in db.execute("SELECT origin FROM units")} == {"chat#1", "chat#2"}


def test_add_handles_every_file(env, tmp_path, capsys):
    from kalfayolu import cli
    db, _ = env
    setup = tmp_path / "setup.md"
    setup.write_text("Install it:\n```bash\nsudo apt-get install -y nginx\nsudo systemctl reload nginx\n```\n")
    code = tmp_path / "price.py"
    code.write_text(CODE)
    assert cli.main(["add", str(setup), str(code)]) == 0  # a setup-only first file used to stop here
    out = capsys.readouterr().out
    assert "Setup #1" in out and "Added: total" in out


def test_harness_is_self_contained():
    from kalfayolu import _harness, oracle
    src = (Path(_harness.__file__)).read_text()
    assert "kalfayolu" not in src.replace('"kalfayolu_target"', "").split('"""', 2)[2]  # stdlib only
    assert oracle.HARNESS == src  # importing it above ran nothing; this is what gets copied


def test_version_has_one_source():
    import kalfayolu
    text = (Path(__file__).parent.parent / "pyproject.toml").read_text()
    assert 'dynamic = ["version"]' in text and "kalfayolu.__version__" in text
    assert "version = \"" not in text.split("[project]")[1].split("[")[0]
    from importlib.metadata import PackageNotFoundError, version
    try:
        installed = version("kalfayolu")
    except PackageNotFoundError:  # running from a checkout without installing
        return
    assert installed == kalfayolu.__version__


@pytest.mark.parametrize("kind", ["fix", "write"])
def test_full_cycle(env, kind):
    db, _ = env
    add_total(db)
    ex, _ = engine.start(db, kind)
    assert "total(" in ex["failing"] and "expected" in ex["failing"]
    assert not engine.check(db, ex)[0]
    solve(ex)
    assert engine.check(db, ex)[0]
    result, due, diff = engine.finish(db, engine.active(db), True)
    assert result == "solo" and diff == "" and 0.9 < (due - time.time()) / store.DAY < 1.1
    assert engine.active(db) is None and not Path(ex["workdir"]).exists()


def test_equivalent_solution_passes(env):
    db, _ = env
    add_total(db)
    ex, _ = engine.start(db, "write")
    mine = CODE.replace('    s = 0\n    for x in items:\n        if x < 0:\n            raise ValueError("negatif")\n'
                        '        s += x\n',
                        '    if any(x < 0 for x in items):\n        raise ValueError("x")\n    s = sum(items)\n')
    assert mine != CODE
    (Path(ex["workdir"]) / ex["file"]).write_text(mine)
    assert engine.check(db, ex)[0]


def test_wrong_and_broken_solutions_fail(env):
    db, _ = env
    add_total(db)
    ex, _ = engine.start(db, "write")
    f = Path(ex["workdir"]) / ex["file"]
    f.write_text(CODE.replace("s - 10", "s - 1"))
    ok, out = engine.check(db, ex)
    assert not ok and "expected" in out
    f.write_text("def total(items, limit=100):\n    while True:\n        pass\n")
    assert not engine.check(db, ex)[0]
    f.write_text("def total(:\n")
    assert not engine.check(db, ex)[0]


def test_risky_code_is_never_run(env, tmp_path):
    db, _ = env
    flag = tmp_path / "ran"
    code = f"import os\n\ndef wipe(n: int):\n    if n > 0:\n        os.remove({str(flag)!r})\n    return n + 1\n"
    engine.capture(db, code, "wipe.py")
    with pytest.raises(engine.KalfaYoluError, match="not run"):
        engine.start(db)
    assert "not run: import os" in engine.report(db)["unchecked"][0]


def test_module_level_calls_are_skipped(env, tmp_path):
    db, _ = env
    code = CODE + "\nraise SystemExit('module code ran')\ntotal([1])\n"
    engine.capture(db, code, "price.py")
    assert engine.start(db, "fix")[0] is not None


def test_ungradable_function_is_reported(env):
    db, _ = env
    engine.capture(db, "def ping(host: Socket):\n    a = host\n    b = a\n    return b\n", "net.py")
    with pytest.raises(engine.KalfaYoluError, match="grade"):
        engine.start(db)
    assert engine.report(db)["unchecked"] == ["net.py::ping (no inputs)"]
    assert engine.counts(db)["new"] == 0


def test_examples_are_used(env):
    db, _ = env
    code = "def area(shape):\n    w, h = shape['w'], shape['h']\n    if w < 0:\n        return 0\n    return w * h\n"
    engine.capture(db, code, "geo.py", {"area": ["{'w': 2, 'h': 3}", "{'w': -1, 'h': 5}", "{'w': 4, 'h': 4}"]})
    ex, _ = engine.start(db, "fix")
    assert "area({'w'" in ex["failing"]


def test_hook_captures_only_edited_functions(env, tmp_path):
    db, _ = env
    f = tmp_path / "price.py"
    f.write_text(CODE + "\n\ndef other(a):\n    b = a\n    c = b\n    return c\n")
    assert engine.hook({"tool_name": "Edit", "tool_input": {"file_path": str(f), "new_string": "        s += x"}}, db) == ["total"]
    assert engine.hook({"tool_name": "Write", "tool_input": {"file_path": str(f)}}, db) == ["other"]
    assert engine.hook({"tool_name": "Write", "tool_input": {"file_path": str(tmp_path / "test_x.py")}}, db) == []
    assert engine.hook({"tool_name": "Bash", "tool_input": {}}, db) == []


def test_cli_hook_is_silent(env, monkeypatch, capsys):
    import io

    from kalfayolu import cli
    monkeypatch.setattr("sys.stdin", io.StringIO("not json"))
    assert cli.main(["hook"]) == 0
    assert capsys.readouterr().out == ""


def test_hints_lower_result_and_failure_resets(env):
    db, _ = env
    add_total(db)
    ex, _ = engine.start(db, "fix")
    engine.hint(db, ex)
    solve(ex)
    assert engine.finish(db, engine.active(db), True)[0] == "helped"
    db.execute("UPDATE units SET step=3, due_at=0"); db.commit()
    engine.start(db, "fix")
    assert engine.finish(db, engine.active(db), False)[0] == "failed"
    assert db.execute("SELECT step FROM units").fetchone()[0] == 0


def test_probe_uses_old_units_and_keeps_schedule(env):
    db, _ = env
    add_total(db)
    db.execute("UPDATE units SET control=1"); db.commit()
    with pytest.raises(engine.KalfaYoluError):
        engine.start(db)
    with pytest.raises(engine.KalfaYoluError):
        engine.start(db, probe=True)
    db.execute("UPDATE units SET added_at=0"); db.commit()
    ex, _ = engine.start(db, probe=True)
    with pytest.raises(engine.KalfaYoluError):
        engine.hint(db, ex)
    engine.finish(db, ex, True)
    assert engine.report(db)["probe"]["control"] == {"n": 1, "solved": 1}
    assert db.execute("SELECT due_at FROM units").fetchone()[0] is None


def test_old_database_is_kept(tmp_path, monkeypatch):
    import sqlite3
    monkeypatch.setenv("KALFAYOLU_HOME", str(tmp_path))
    old = sqlite3.connect(tmp_path / "kalfayolu.db")
    old.execute("CREATE TABLE repos(id INTEGER)"); old.commit(); old.close()
    db = store.connect()
    assert db.execute("SELECT COUNT(*) FROM units").fetchone()[0] == 0
    assert (tmp_path / "kalfayolu-v1.db").exists()


def bash(db, cmd, session="s1"):
    engine.hook({"session_id": session, "tool_name": "Bash", "tool_input": {"command": cmd},
                 "tool_response": {"stdout": "ok", "stderr": ""}}, db)


NGINX = ["ls -la", "sudo apt-get install -y nginx", "git status",
         "sudo ln -s /etc/nginx/sites-available/app /etc/nginx/sites-enabled/", "sudo nginx -t",
         "sudo systemctl reload nginx", "sudo nginx -t"]


def test_hook_records_a_setup(env, tmp_path):
    db, _ = env
    for c in NGINX:
        bash(db, c)
    conf = tmp_path / "app.conf"
    conf.write_text("server {\n    listen 8080;\n    server_name app.local;\n}\n")
    env_file = tmp_path / ".env"
    env_file.write_text("DB_PASSWORD=hunter2\nPORT=8080\n")
    for f in (conf, env_file):
        engine.hook({"session_id": "s1", "tool_name": "Write", "tool_input": {"file_path": str(f)}}, db)
    [row] = setups.listing(db)
    st = setups.steps(db, row["id"])
    assert [x["text"] for x in st if x["kind"] == "cmd"] == NGINX[1:2] + NGINX[3:6]  # no trivia, no repeats
    assert "hunter2" not in st[-1]["text"] and "8080" in st[-2]["text"]
    assert engine.counts(db)["setups"] == 1
    assert engine.capture(db, CODE) == ["total"]  # code capture keeps working beside it


def test_coding_session_is_not_a_setup(env):
    db, _ = env
    for c in ["pytest -q", "git commit -m x", "python3 -m pip --version", "npm run build"]:
        bash(db, c, "s2")
    assert setups.listing(db) == []


def test_pasted_answer_becomes_a_setup(env):
    db, _ = env
    text = ("Create a volume so data survives restarts:\n```bash\n$ docker volume create pgdata\n"
            "$ docker run -d -e POSTGRES_PASSWORD=secret -p 5432:5432 \\\n  -v pgdata:/data postgres:16\n```\n"
            "Then the compose file `docker-compose.yml`:\n```yaml\nservices:\n  db:\n    image: postgres:16\n```\n")
    sid = setups.from_text(db, text, "pg")
    st = setups.steps(db, sid)
    assert [x["kind"] for x in st] == ["cmd", "cmd", "file"]
    assert "secret" not in st[1]["text"] and "-v pgdata:/data" in st[1]["text"]
    assert st[0]["why"].startswith("Create a volume") and st[2]["path"] == "docker-compose.yml"
    assert setups.from_text(db, "no code here") is None


STEPS = {"title": "Redis", "steps": [
    {"command": "brew install redis", "why": "Installs the server and redis-cli."},
    {"file": "/opt/homebrew/etc/redis.conf", "content": "port 6380\nmaxmemory 256mb\n",
     "why": "Moves Redis off the default port and caps memory.", "pitfall": "Forgetting to restart."},
    {"command": "brew services restart redis", "why": "Applies the new config and starts at login."},
    {"command": "redis-cli -p 6380 ping", "why": "Checks the server answers on the new port."},
]}


def test_agent_setup_questions_and_schedule(env):
    db, _ = env
    for c in NGINX:
        bash(db, c)
    sid = setups.save(db, json.loads(json.dumps(STEPS)))
    assert [r["id"] for r in setups.listing(db)] == [sid]  # the agent's version replaces the hook's
    st = setups.steps(db, sid)
    kinds = set()
    for seed in range(20):
        for q in setups.questions(st, random.Random(seed)):
            kinds.add(q["type"])
            assert setups.grade(q, q["answer"])
            assert not setups.grade(q, "zzz 9 9")
    assert kinds == {"cloze", "order", "why"}
    setups.finish_learn(db, sid)
    assert engine.counts(db)["setups"] == 0
    assert setups.record(db, sid, 4, 4, 70)[0] == "solo"
    assert setups.record(db, sid, 4, 1, None)[0] == "failed"
    assert engine.report(db)["skills"]["Setup and configuration"] == {"solo": 1, "total": 2}
    with pytest.raises(ValueError):
        setups.save(db, {"title": "x", "steps": [{"command": "a"}, {"command": "b", "why": "c"}]})


def test_cloze_answers_are_forgiving_about_quotes(env):
    q = {"type": "cloze", "answer": "app.local"}
    assert setups.grade(q, " 'app.local' ") and not setups.grade(q, "app") and not setups.grade(q, "App.local")


# ---------- security ----------

ESCAPES = [
    ("getattr", 'import math\ndef f(n: int):\n    g = getattr(math, "floor")\n    return g(n)\n'),
    ("dunder", 'def f(n: int):\n    return ().__class__.__base__.__subclasses__()[n]\n'),
    ("format", 'def f(n: int):\n    return "{0.__class__}".format(n)\n'),
    ("import", 'import subprocess\ndef f(n: int):\n    return n\n'),
    ("from os", 'from os import system\ndef f(n: int):\n    return n\n'),
    ("import os.path binds os", 'import os.path\ndef f(n: int):\n    return n\n'),
    ("relative", 'from . import x\ndef f(n: int):\n    return n\n'),
    ("builtins", 'def f(n: int):\n    return __builtins__\n'),
    ("attrgetter", 'import operator\ndef f(n: int):\n    return operator.attrgetter("x")(n)\n'),
    ("from operator import attrgetter", 'from operator import attrgetter\ndef f(n: int):\n    return n\n'),
    ("get_type_hints eval", 'import typing\ndef g(x: "1"):\n    pass\ndef f(n: int):\n    return typing.get_type_hints(g)\n'),
    ("dunder in a string", 'def f(n: int):\n    return "__globals__"\n'),
    ("module chain", 'import shlex\ndef f(n: int):\n    return shlex.sys.modules\n'),
    ("private module attr", 'import random\ndef f(n: int):\n    return random._os\n'),
    ("from x import sys", 'from shlex import sys\ndef f(n: int):\n    return n\n'),
    ("star import", 'from math import *\ndef f(n: int):\n    return n\n'),
]


@pytest.mark.parametrize("name,code", ESCAPES, ids=[e[0] for e in ESCAPES])
def test_static_check_refuses_escapes(name, code):
    from kalfayolu import oracle
    assert oracle.unusable(code.encode(), "f", ).startswith("not run")


def test_sandbox_blocks_side_effects_even_without_static_check(tmp_path, monkeypatch):
    from kalfayolu import oracle
    monkeypatch.setenv("KALFAYOLU_SECRET_PROBE", "leak")
    flag = tmp_path / "pwned"
    attacks = [
        f'import os\ndef f(n: int):\n    getattr(os, "sys" + "tem")("touch " + {str(flag)!r})\n    return n\n',
        f'def f(n: int):\n    open({str(flag)!r}, "w").write("x")\n    return n\n',
        f'import pathlib\ndef f(n: int):\n    pathlib.Path({str(flag)!r}).touch()\n    return n\n',
        'def f(n: int):\n    return open("/etc/hosts").read()\n',
        'import socket\ndef f(n: int):\n    socket.create_connection(("127.0.0.1", 9))\n    return n\n',
        'import subprocess\ndef f(n: int):\n    return subprocess.run(["true"]).returncode\n',
    ]
    blocked = {"PermissionError", "ModuleNotFoundError"}
    for code in attacks:
        try:  # blocked either when the call runs or already when the module loads
            r = oracle.run(code.encode(), "f", ["(1,)"])
            assert r[0][0] == "err" and r[0][1] in blocked, (code, r)
        except oracle.OracleError as e:
            assert str(e) in blocked, code
    assert not flag.exists()
    env = oracle.run(b'import os\ndef f(n: int):\n    return sorted(os.environ)\n', "f", ["(1,)"])
    assert "KALFAYOLU_SECRET_PROBE" not in env[0][1] and "HOME" not in env[0][1]


def test_private_c_modules_cannot_load_at_runtime():
    """Even with the static check bypassed, only known-pure "_" modules may be imported."""
    from kalfayolu import oracle
    for mod in ("_ctypes", "_posixsubprocess", "_socket", "_winapi"):
        code = ('import shlex\ndef f(n: int):\n'
                f'    return shlex.sys.modules["importlib"].import_module("{mod}").__name__\n').encode()
        r = oracle.run(code, "f", ["(1,)"])
        assert r[0][0] == "err", (mod, r)


def test_preloaded_dangerous_modules_are_out_of_reach(tmp_path):
    """On Windows, _winapi is loaded at startup; it must still be unusable (CreateProcess must not run)."""
    from kalfayolu import oracle
    look = (b'import shlex\ndef f(n: int):\n'
            b'    return [m for m in ("_winapi", "_posixsubprocess", "_socket") if shlex.sys.modules.get(m)]\n')
    assert oracle.run(look, "f", ["(1,)"]) == [["ok", "[]", "(1,)"]]
    flag = tmp_path / "pwned.txt"
    spawn = (
        'import shlex\ndef f(n: int):\n'
        '    w = shlex.sys.modules["importlib"].import_module("_winapi")\n'
        f'    cmd = "cmd.exe /c echo x > " + {str(flag)!r}\n'
        '    return w.CreateProcess(None, cmd, None, None, False, 0, None, None, None)\n').encode()
    r = oracle.run(spawn, "f", ["(1,)"])
    assert r[0][0] == "err", r
    assert not flag.exists()


def test_syntax_error_in_code_is_reported():
    from kalfayolu import oracle
    with pytest.raises(oracle.OracleError, match="SyntaxError"):
        oracle.run(b"def f(n: int):\n    return 'C:\\Users'\n", "f", ["(1,)"])


def test_sandbox_still_runs_ordinary_code():
    from kalfayolu import oracle
    code = (b'import datetime, re\nfrom decimal import Decimal\nfrom dataclasses import dataclass\n'
            b'from collections import Counter\nimport os.path as op\n@dataclass\nclass P:\n    x: int\n'
            b'def f(n: int):\n    d = datetime.datetime.strptime("2024-01-02", "%Y-%m-%d")\n'
            b'    return [d.day, str(Decimal(n) / 4), op.splitext("a.b")[1], P(n).x, Counter("aab")["a"]]\n')
    assert oracle.unusable(code, "f") is None
    assert oracle.run(code, "f", ["(1,)"])[0][:2] == ["ok", "[2, '0.25', '.b', 1, 2]"]
    more = (b'import hashlib, statistics, uuid, random, html, json, fractions, ipaddress, calendar, textwrap\n'
            b'from typing import NamedTuple, Optional\nfrom enum import Enum\nfrom collections import namedtuple\n'
            b'class C(Enum):\n    A = 1\nclass N(NamedTuple):\n    x: int\nT = namedtuple("T", "a b")\n'
            b'def f(n: int, o: Optional[int] = None):\n'
            b'    return [hashlib.sha256(b"x").hexdigest()[:4], statistics.mean([n, 3]), str(uuid.UUID(int=n))[-1],\n'
            b'            random.Random(n).randint(1, 9), html.escape("<"), json.dumps([n]), str(fractions.Fraction(n, 3)),\n'
            b'            ipaddress.ip_address("10.0.0.1").is_private, calendar.isleap(2024), textwrap.shorten("a b c d e f", 10),\n'
            b'            C.A.value, N(n).x, T(1, 2).b]\n')
    assert oracle.unusable(more, "f") is None
    r = oracle.run(more, "f", ["(1,)"])[0]
    assert r[0] == "ok", r


def test_os_sandbox_blocks_even_plain_python(tmp_path):
    """The kernel-level layer alone, with no audit hook or static check in front of it."""
    from kalfayolu import oracle
    kind = oracle.sandbox()
    if kind is None:
        pytest.skip("no OS sandbox on this machine")
    secret = tmp_path / "secret.txt"
    secret.write_text("secret")
    work = tmp_path / "work"
    work.mkdir()
    (work / "a.py").write_text(
        "import os, socket\nout = []\n"
        f"for f in (lambda: open({str(secret)!r}).read(), lambda: open({str(tmp_path / 'w')!r}, 'w').write('x'),\n"
        "          lambda: socket.create_connection(('1.1.1.1', 53), timeout=2)):\n"
        "    try:\n        f(); out.append('ALLOWED')\n    except OSError:\n        out.append('blocked')\n"
        "print(out)\n")
    argv = oracle._wrap([oracle.python(), "-s", "-B", str(work / "a.py")], work, kind)
    p = subprocess.run(argv, capture_output=True, text=True, env=oracle._env(), timeout=60)
    assert p.stdout.strip() == "['blocked', 'blocked', 'blocked']", p.stdout + p.stderr
    assert not (tmp_path / "w").exists()


def test_sandbox_profile_handles_non_ascii_paths(tmp_path):
    from kalfayolu import oracle
    if oracle.sandbox() != "sandbox-exec":
        pytest.skip("macOS only")
    assert oracle._sbpl("/Users/ümit") == '"/Users/ümit"'
    work = tmp_path / "çalışma-ü"
    work.mkdir()
    (work / "a.py").write_text("print('started')\n")
    p = subprocess.run(oracle._wrap([oracle.python(), "-s", "-B", str(work / "a.py")], work, "sandbox-exec"),
                       capture_output=True, text=True, env=oracle._env(), timeout=60)
    assert p.stdout.strip() == "started", p.stderr


def test_no_os_sandbox_platform_refuses_by_default(env, monkeypatch):
    from kalfayolu import oracle
    db, _ = env
    add_total(db)
    monkeypatch.setattr(oracle.sys, "platform", "win32")
    monkeypatch.setenv("KALFAYOLU_SANDBOX", "auto")
    with pytest.raises(engine.KalfaYoluError, match="KALFAYOLU_SANDBOX=off"):
        engine.start(db)
    assert engine.report(db)["unchecked"] == []  # nothing was marked ungradable
    monkeypatch.setenv("KALFAYOLU_SANDBOX", "off")
    assert engine.start(db, "fix")[0] is not None


def test_required_sandbox_missing_does_not_mark_functions(env, monkeypatch):
    from kalfayolu import oracle
    db, _ = env
    add_total(db)
    monkeypatch.setenv("KALFAYOLU_SANDBOX", "required")
    monkeypatch.setattr(oracle, "_probe", lambda kind, py: False)
    with pytest.raises(engine.KalfaYoluError, match="sandbox"):
        engine.start(db)
    assert engine.report(db)["unchecked"] == [] and engine.counts(db)["new"] == 1


def test_sandbox_modes(monkeypatch):
    from kalfayolu import oracle
    monkeypatch.setenv("KALFAYOLU_SANDBOX", "off")
    assert oracle.sandbox() is None
    monkeypatch.setenv("KALFAYOLU_SANDBOX", "required")
    monkeypatch.setattr(oracle, "_probe", lambda kind, py: False)
    with pytest.raises(oracle.OracleError, match="sandbox"):
        oracle.run(b"def f(n: int):\n    return n\n", "f", ["(1,)"])
    monkeypatch.setenv("KALFAYOLU_SANDBOX", "auto")
    monkeypatch.setattr(oracle.sys, "platform", "linux")  # auto falls back where Python-level limits exist
    assert oracle.sandbox() is None
    assert oracle.run(b"def f(n: int):\n    return n\n", "f", ["(1,)"]) == [["ok", "1", "(1,)"]]


def test_output_of_ai_code_cannot_fake_results():
    from kalfayolu import oracle
    code = b'def f(n: int):\n    print("@@KALFAYOLU@@[[\\"ok\\", \\"999\\", \\"x\\"]]")\n    return n\n'
    assert oracle.run(code, "f", ["(1,)"]) == [["ok", "1", "(1,)"]]


def test_redaction_is_fast_and_thorough():
    t0 = time.time()
    for s in ("a" * 300_000, "a@" * 150_000, "password" * 40_000, "-" * 300_000):
        labs.redact(s)
    assert time.time() - t0 < 3  # was quadratic: ~1.5 s for 20 KB
    leaks = {"curl -u admin:hunter2 x": "hunter2", "mysql -u root -phunter2 db": "hunter2",
             "docker login --password hunter2 r": "hunter2", "Authorization: Bearer hunter2xyz": "hunter2",
             "X_API_KEY=hunter2": "hunter2", "gh ghp_" + "h" * 36: "h" * 36, "k sk-ant-" + "h" * 30: "h" * 30,
             "-----BEGIN PRIVATE KEY-----\nhunter2\n-----END PRIVATE KEY-----": "hunter2",
             "postgres://u:hunter2@db/x": "hunter2"}
    for text, secret in leaks.items():
        assert secret not in labs.redact(text), text
    assert labs.redact("docker run -p 8080:80 nginx") == "docker run -p 8080:80 nginx"


def test_hook_never_records_secrets(env, tmp_path):
    db, _ = env
    for c in ("env", "printenv", "sudo env", "cat ~/.aws/credentials"):
        assert not setups.meaningful(c)
    for name in ("credentials.json", "service-account.json", "secrets.yaml", "id_rsa", "tls.key", ".npmrc",
                 ".kube/config", ".docker/config"):
        f = tmp_path / name
        f.parent.mkdir(exist_ok=True)
        f.write_text("a: 1\n")
        assert not setups.record_file(db, "s", str(f)), name
    setups.record_command(db, "s", "sudo apt-get install -y nginx", "line1 SECRET_TOKEN=abc\nDone.\n")
    assert setups.steps(db, 1)[0]["output"] == "Done."
    with pytest.raises(ValueError, match="credential"):
        setups.save(db, {"title": "x", "steps": [{"file": "/home/u/.aws/credentials", "content": "k=v", "why": "w"},
                                                 {"command": "ls x", "why": "w"}]})


def test_terminal_escapes_are_removed(capsys):
    from kalfayolu import cli
    out = cli._Clean(__import__("io").StringIO())
    out.write("ok \x1b]52;c;ZXZpbA==\x07\x1b[2J\x1b[31mred\x1b[0m \u202eevil\rX\n")
    assert out.stream.getvalue() == "ok red evilX\n"


def test_output_never_crashes_on_a_non_utf8_console(monkeypatch, capsys):
    import io

    from kalfayolu import cli
    raw = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(raw, encoding="cp1252"))
    monkeypatch.setenv("KALFAYOLU_LANG", "tr")
    assert cli.main(["status"]) == 0  # "ş"/"ı" can't be encoded in cp1252
    sys.stdout.flush()
    assert b"Kalfa Yolu" in raw.getvalue()


def test_oversized_input_is_ignored(env):
    db, _ = env
    assert engine.capture(db, "def f(a):\n" + "    a = a + 1\n" * 30_000 + "    return a\n") == []
    assert engine.capture(db, "(" * 100_000) == []
    big = {"title": "x" * 1000, "steps": [{"command": "a", "why": "b"}] * 2}
    with pytest.raises(ValueError):
        setups.save(db, big)


# ---------- install / uninstall / clean ----------

@pytest.fixture
def claude_home(tmp_path, monkeypatch):
    """A private Claude config dir and a fake `claude` command that records its calls."""
    from kalfayolu import install
    cfg = tmp_path / "claude-config"
    cfg.mkdir()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(cfg))
    calls, registered = [], {}

    def run(args):
        calls.append(args[1:])
        if args[1:3] == ["mcp", "get"]:
            ok = "kalfayolu" in registered
            return subprocess.CompletedProcess(args, 0 if ok else 1, registered.get("kalfayolu", ""), "")
        if args[1:3] == ["mcp", "add"]:
            registered["kalfayolu"] = f"Scope: User config\nCommand: {args[-2]}\n"
        if args[1:3] == ["mcp", "remove"]:
            registered.pop("kalfayolu", None)
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(install, "_run", run)
    monkeypatch.setattr(install, "_claude", lambda: "/usr/bin/claude")
    monkeypatch.setattr(install, "executable", lambda: "/opt/kalfa yolu/bin/kalfayolu")
    return cfg / "settings.json", calls, registered


def test_install_merges_and_is_idempotent(env, claude_home, capsys):
    from kalfayolu import cli, install
    settings, calls, registered = claude_home
    mine = {"theme": "dark", "hooks": {"PostToolUse": [
        {"matcher": "Write|Edit", "hooks": [{"type": "command", "command": "prettier --write"}]},
        {"matcher": "Bash", "hooks": [{"type": "command", "command": "/old/path/kalfayolu hook 2>/dev/null || true"}]}]}}
    settings.write_text(json.dumps(mine))
    assert cli.main(["install"]) == 0
    data = json.loads(settings.read_text())
    groups = data["hooks"]["PostToolUse"]
    assert data["theme"] == "dark" and groups[0]["hooks"][0]["command"] == "prettier --write"
    assert len(groups) == 2 and groups[1]["matcher"] == install.MATCHER  # the old kalfayolu hook was replaced
    if os.name != "nt":
        assert groups[1]["hooks"][0]["command"] == "'/opt/kalfa yolu/bin/kalfayolu' hook 2>/dev/null || true"
    assert "kalfayolu" in registered and "updated in" in capsys.readouterr().out
    assert settings.with_name("settings.json.kalfayolu-backup").exists()
    # a second run changes nothing
    before = settings.read_text()
    assert cli.main(["install"]) == 0
    assert settings.read_text() == before and "already set" in capsys.readouterr().out
    assert sum(c[:2] == ["mcp", "add"] for c in calls) == 1


def test_install_dry_run_and_broken_settings(env, claude_home, capsys):
    from kalfayolu import cli
    settings, calls, registered = claude_home
    assert cli.main(["install", "--dry-run"]) == 0
    assert not settings.exists() and not registered
    settings.write_text("{ not json")
    assert cli.main(["install"]) == 1
    assert settings.read_text() == "{ not json"  # never overwrite what we can't read
    assert "not valid JSON" in capsys.readouterr().err


def test_install_without_claude_prints_a_snippet(env, claude_home, monkeypatch, capsys):
    from kalfayolu import cli, install
    monkeypatch.setattr(install, "_claude", lambda: None)
    assert cli.main(["install", "--no-hook"]) == 0
    out = capsys.readouterr().out
    assert '"mcpServers"' in out and '"mcp"' in out


def test_uninstall_removes_only_ours(env, claude_home, capsys):
    from kalfayolu import cli
    settings, calls, registered = claude_home
    settings.write_text(json.dumps({"hooks": {"PostToolUse": [
        {"matcher": "Write", "hooks": [{"type": "command", "command": "prettier --write"}]}]}}))
    cli.main(["install"])
    assert cli.main(["uninstall"]) == 0
    data = json.loads(settings.read_text())
    assert data["hooks"]["PostToolUse"] == [{"matcher": "Write", "hooks": [{"type": "command", "command": "prettier --write"}]}]
    assert "kalfayolu" not in registered
    assert cli.main(["uninstall"]) == 0 and "not found" in capsys.readouterr().out


def test_uninstall_purge_needs_confirmation(env, claude_home, monkeypatch, capsys):
    from kalfayolu import cli, install
    env[0].close()  # Windows can't delete a database that is still open
    home = store.home()
    assert "claude-config" in os.environ["CLAUDE_CONFIG_DIR"] and "home" in str(home)  # only test folders
    assert cli.main(["uninstall", "--purge"]) == 1 and home.exists()  # no terminal and no --yes
    with monkeypatch.context() as m:  # undoes only this patch, never the fixtures' isolation
        m.setattr(install.shutil, "rmtree", lambda p: (_ for _ in ()).throw(PermissionError(32, "in use")))
        assert cli.main(["uninstall", "--purge", "--yes"]) == 1  # a clear message, not a traceback
    assert "close it and run this again" in capsys.readouterr().err
    assert cli.main(["uninstall", "--purge", "--yes"]) == 0 and not home.exists()


def test_clean_removes_only_leftovers(env, capsys):
    from kalfayolu import cli
    db, _ = env
    add_total(db)
    ex, _ = engine.start(db, "fix")  # an open exercise: must be kept
    stale = store.home() / "work" / "999"
    stale.mkdir(parents=True)
    (store.home() / "kalfayolu-v1.db").write_text("old")
    assert cli.main(["clean", "--dry-run"]) == 0 and stale.exists()
    assert cli.main(["clean", "--yes"]) == 0
    assert not stale.exists() and not (store.home() / "kalfayolu-v1.db").exists()
    assert Path(ex["workdir"]).exists()


def test_labs(env):
    db = env[0]
    all_labs = labs.load()
    assert len(all_labs) == 3
    d = {k: v for k, v in next(iter(all_labs.values())).items() if k != "custom"}
    d = json.loads(json.dumps(d)); d["id"] = "benim-olayim"
    d["evidence"][0]["output"] = "password=hunter2 host 10.1.2.3 https://u:p@x/y"
    text = labs.save(d).read_text()
    assert "hunter2" not in text and "10.1.2.3" not in text and "u:p@" not in text
    with pytest.raises(ValueError):
        labs.save(d)
    d["id"] = "../kotu"
    with pytest.raises(ValueError):
        labs.save(d)
    assert labs.record(db, "benim-olayim", True, True, 3, 80, "x") > time.time()


def test_mcp_with_official_client(env):
    pytest.importorskip("mcp")
    import asyncio
    import os

    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    db, _ = env
    root = str(Path(__file__).parent.parent)

    async def go():
        p = StdioServerParameters(command=sys.executable, args=["-m", "kalfayolu", "mcp"],
                                  env={**os.environ, "PYTHONPATH": root})
        async with stdio_client(p) as (rd, wr), ClientSession(rd, wr) as s:
            init = await s.initialize()
            assert "do NOT solve" in init.instructions
            assert len((await s.list_tools()).tools) == 6
            r = (await s.call_tool("kalfayolu_capture", {"code": "```python\n" + CODE + "```"})).content[0].text
            assert json.loads(r) == {"stored": ["total"]}
            t = (await s.call_tool("kalfayolu_start", {})).content[0].text
            assert "price.py" not in t and "Exercise ready" in t
            assert (await s.call_tool("kalfayolu_add_lab", {"id": "x"})).model_dump(by_alias=True)["isError"]
            return json.loads((await s.call_tool("kalfayolu_status", {})).content[0].text)
    assert asyncio.run(go())["open"] is True


def test_languages(env, monkeypatch, capsys):
    from kalfayolu import cli
    en = labs.load()
    cli.main(["status"])
    assert "0 due" in capsys.readouterr().out
    monkeypatch.setenv("KALFAYOLU_LANG", "tr")
    tr = labs.load()
    cli.main(["status"])
    assert "0 tekrar" in capsys.readouterr().out
    assert set(en) == set(tr) and all(en[k]["title"] != tr[k]["title"] for k in en)
    for k in en:  # both languages must have the same answer key
        for part, flag in (("evidence", "key"), ("causes", "correct"), ("actions", "correct")):
            assert [x[flag] for x in en[k][part]] == [x[flag] for x in tr[k][part]]
