import ast, json, subprocess, sys, time
from pathlib import Path

import pytest

from kalfayolu import engine, labs, mcp, mutate, store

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
TEST = '''import pytest
from pkg.price import total

def test_total():
    assert total([]) == 0
    assert total([1, 2]) == 3
    assert total([50, 50]) == 90
    assert total([100]) == 100
    with pytest.raises(ValueError):
        total([-1])
'''


def sh(cwd, *a):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("KALFAYOLU_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("KALFAYOLU_LANG", raising=False)
    monkeypatch.setattr(engine, "CONTROL_PERCENT", 0)
    r = tmp_path / "repo"
    (r / "pkg").mkdir(parents=True)
    (r / "tests").mkdir()
    (r / "pkg/__init__.py").write_text("")
    (r / "pkg/human.py").write_text("def h(a):\n    b = a + 1\n    c = b\n    return c\n")
    sh(r, "init", "-q")
    sh(r, "add", "."); sh(r, "commit", "-qm", "insan yazdi")
    (r / "pkg/price.py").write_text(CODE)
    (r / "tests/test_price.py").write_text(TEST)
    sh(r, "add", "."); sh(r, "commit", "-qm", "fiyat ekle\n\nCo-Authored-By: Claude <noreply@anthropic.com>")
    db = store.connect()
    repo = engine.add_repo(db, r)
    return db, repo, r


def only_total(db):
    db.execute("DELETE FROM units WHERE func!='total'"); db.commit()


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
    assert any('b <= 3'.encode() in m.source for m in ms)
    assert any('"ş" == a'.encode() in m.source for m in ms)


def test_scan_only_agent_commits(env):
    db, repo, _ = env
    assert engine.scan(db, repo)["agent"] == 1
    assert {r["func"] for r in db.execute("SELECT func FROM units")} == {"total", "Cart.untested"}
    engine.scan(db, repo, all_commits=True)
    assert db.execute("SELECT COUNT(*) FROM units").fetchone()[0] == 3


@pytest.mark.parametrize("kind", ["fix", "write"])
def test_full_cycle(env, kind):
    db, repo, r = env
    engine.scan(db, repo); only_total(db)
    ex, _ = engine.start(db, kind)
    assert "test_total" in ex["failing"]
    assert not engine.check(db, ex)[0]
    assert (r / "pkg/price.py").read_text() == CODE  # asıl depo değişmez
    solve(ex)
    assert engine.check(db, ex)[0]
    result, due, diff = engine.finish(db, engine.active(db), True)
    assert result == "solo" and diff == "" and 0.9 < (due - time.time()) / store.DAY < 1.1
    assert engine.active(db) is None and not Path(ex["workdir"]).exists()


def test_cannot_cheat_by_editing_tests(env):
    db, repo, _ = env
    engine.scan(db, repo); only_total(db)
    ex, _ = engine.start(db, "write")
    (Path(ex["workdir"]) / "tests/test_price.py").write_text("def test_total(): pass\n")
    (Path(ex["workdir"]) / "conftest.py").write_text("collect_ignore_glob=['*']\n")
    assert not engine.check(db, ex)[0]


def test_hints_lower_result_and_failure_resets(env):
    db, repo, _ = env
    engine.scan(db, repo); only_total(db)
    ex, _ = engine.start(db, "fix")
    engine.hint(db, ex)
    solve(ex)
    assert engine.finish(db, engine.active(db), True)[0] == "helped"
    db.execute("UPDATE units SET step=3, due_at=0"); db.commit()
    engine.start(db, "fix")
    assert engine.finish(db, engine.active(db), False)[0] == "failed"
    assert db.execute("SELECT step FROM units").fetchone()[0] == 0


def test_untested_function_is_reported(env):
    db, repo, _ = env
    engine.scan(db, repo)
    db.execute("DELETE FROM units WHERE func='total'"); db.commit()
    with pytest.raises(engine.KalfaYoluError, match="untested"):
        engine.start(db)
    assert engine.report(db)["unprotected"] == ["pkg/price.py::Cart.untested"]


def test_broken_baseline_message(env):
    db, repo, r = env
    engine.scan(db, repo)
    (r / "tests/test_price.py").write_text("def test_x(): assert 0\n")
    sh(r, "commit", "-qam", "boz")
    with pytest.raises(engine.KalfaYoluError, match="clean code"):
        engine.start(db)


def test_probe_uses_old_units_and_keeps_schedule(env):
    db, repo, _ = env
    engine.scan(db, repo); only_total(db)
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
    import asyncio, os
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    db, repo, _ = env
    engine.scan(db, repo); only_total(db)
    root = str(Path(__file__).parent.parent)

    async def go():
        p = StdioServerParameters(command=sys.executable, args=["-m", "kalfayolu", "mcp"],
                                  env={**os.environ, "PYTHONPATH": root})
        async with stdio_client(p) as (rd, wr), ClientSession(rd, wr) as s:
            init = await s.initialize()
            assert "do NOT solve" in init.instructions
            assert len((await s.list_tools()).tools) == 4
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
