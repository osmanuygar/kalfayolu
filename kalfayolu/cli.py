from __future__ import annotations

import argparse
import json
import random
import sys
import time
from pathlib import Path

from . import engine, labs, mcp, mutate, store
from .engine import KalfaYoluError
from .i18n import t


def ask(prompt, default=""):
    if not sys.stdin.isatty():
        return default
    return input(prompt).strip() or default


def ask_pct(prompt):
    while True:
        v = ask(prompt)
        if not v:
            return None
        if v.strip("%").isdigit() and 0 <= int(v.strip("%")) <= 100:
            return int(v.strip("%"))
        print(t("Enter a number from 0 to 100, or leave it empty.", "0-100 arası bir sayı yaz ya da boş geç."))


def when(ts):
    return time.strftime(t("%Y-%m-%d", "%d.%m.%Y"), time.localtime(ts))


def show(ex):
    print(t("\n● Exercise #", "\n● Egzersiz #") + str(ex["id"]) + (t("  [MEASUREMENT: no hints]", "  [ÖLÇÜM: ipucu yok]") if ex["probe"] else ""))
    print(t("  Folder: ", "  Klasör: ") + ex["workdir"])
    if ex["kind"] == "write":
        print(t(f"  Task  : write the body of {ex['func']}() in {ex['file']} from scratch.",
                f"  Görev : {ex['file']} içindeki {ex['func']}() gövdesini sıfırdan yaz."))
    elif ex["hard"]:
        print(t("  Task  : there is a bug in the code. Locate it from the tests and fix it.",
                "  Görev : Kodda bir hata var. Yerini testlerden bul ve düzelt."))
    else:
        print(t(f"  Task  : there is a bug in {ex['func']}() in {ex['file']}. Find it and fix it.",
                f"  Görev : {ex['file']} içindeki {ex['func']}() fonksiyonunda bir hata var. Bul ve düzelt."))
    print(t("  Source: ", "  Kaynak: ") + f"{ex['commit_sha'][:8]} {ex['commit_msg']}")
    print(t("  Failing tests:\n    ", "  Düşen testler:\n    ") + ex["failing"].replace("\n", "\n    "))
    print(t(
        "\n  Don't open an agent in this folder. Done: kalfayolu check   Stuck: kalfayolu hint   Give up: kalfayolu giveup",
        "\n  Bu klasörde agent açma. Bitince: kalfayolu check   Takılınca: kalfayolu hint   Vazgeçince: kalfayolu giveup"))


def cmd_init(db, a):
    r = engine.add_repo(db, a.repo, a.test_cmd, a.timeout)
    print(t("Added: ", "Eklendi: ") + r["path"] + t("\nTest command: ", "\nTest komutu: ") + r["test_cmd"])
    a.repo = None
    cmd_scan(db, a)


def cmd_scan(db, a):
    repos = db.execute("SELECT * FROM repos").fetchall()
    if not repos:
        raise KalfaYoluError(t("Add a repository first: kalfayolu init <repo>", "Önce bir depo ekle: kalfayolu init <repo>"))
    for r in repos:
        s = engine.scan(db, r, a.days, a.all)
        print(f"{Path(r['path']).name}: "
              + t(f"{s['commits']} commits, {s['agent']} scanned, {s['added']} new functions",
                  f"{s['commits']} commit, {s['agent']} tanesi tarandı, {s['added']} yeni konu"))
        if s["commits"] and not s["agent"]:
            print(t("  No commits with an agent trailer. To use all of them: kalfayolu scan --all",
                    "  Agent imzalı commit bulamadım. Hepsini kullanmak için: kalfayolu scan --all"))


def cmd_next(db, a):
    if not engine.active(db):
        print(t("Preparing an exercise (your tests will run a few times)...",
                "Egzersiz hazırlanıyor (testler birkaç kez koşacak)..."))
        ex, untested = engine.start(db, a.kind, a.hard, a.probe)
        if untested:
            print(t("Note: your tests don't protect these functions: ",
                    "Not: testler şu fonksiyonları korumuyor: ") + ", ".join(untested))
    ex = engine.active(db)
    show(ex)
    if ex["confidence"] is None:
        c = ask_pct(t("\n  How sure are you (in %) that you'll solve it without help? ",
                      "\n  Yardımsız çözeceğine yüzde kaç eminsin? "))
        if c is not None:
            db.execute("UPDATE exercises SET confidence=? WHERE id=?", (c, ex["id"]))
            db.commit()


def need(db):
    ex = engine.active(db)
    if not ex:
        raise KalfaYoluError(t("No open exercise. To start one: kalfayolu next",
                               "Açık egzersiz yok. Başlamak için: kalfayolu next"))
    return ex


def close(db, ex, passed, ai, why):
    result, due, diff = engine.finish(db, ex, passed, ai, why)
    print({"solo": t("✔ Solved without help.", "✔ Yardımsız çözdün."), "helped": t("✔ Solved with help.", "✔ Çözdün, yardım aldın."),
           "failed": t("Not this time. Try again tomorrow.", "Bu sefer olmadı, yarın yeniden dene.")}[result])
    print(t("  Skill: ", "  Beceri: ") + mutate.skill_name(ex["skill"]))
    if diff:
        print(t("\n  Diff from yours to the original:\n", "\n  Seninkinden orijinale fark:\n") + diff)
    else:
        print(t("  Your solution is identical to the original.", "  Çözümün orijinalle birebir aynı."))
    if not ex["probe"]:
        print(t("  Next question on this function: ", "  Bu konudan yeni bir soru: ") + when(due))


def cmd_check(db, a):
    ex = need(db)
    passed, out = engine.check(db, ex)
    if not passed:
        print(t("✘ Tests still fail:\n", "✘ Testler hâlâ düşüyor:\n") + "\n".join(out.strip().splitlines()[-10:]))
        return 1
    why = a.why or ask(t("What was wrong, or why did you solve it this way? (one sentence) ",
                       "Hata neydi / neden böyle çözdün? (bir cümle) "))
    ai = a.ai or ask(t("Did you use AI help? [y/N] ", "AI yardımı aldın mı? [e/H] ")).lower().startswith(("y", "e"))
    close(db, ex, True, ai, why)


def cmd_lab(db, a):
    all_labs = labs.load()
    if a.id is None:
        state = {r["lab"]: r["due_at"] for r in db.execute("SELECT * FROM lab_state")}
        for k, d in all_labs.items():
            s = t("new", "yeni") if k not in state else t("DUE", "TEKRAR ZAMANI") if state[k] <= time.time() else when(state[k])
            print(f"  {k:<34} {s:<14} {d['title']}" + (t("  (your own)", "  (kendi olayın)") if d["custom"] else ""))
        print(t("\nTo start one: kalfayolu lab <id>", "\nBaşlatmak için: kalfayolu lab <id>"))
        return
    if a.id not in all_labs:
        raise KalfaYoluError(t("No such lab. To list them: kalfayolu lab", "Böyle bir lab yok. Liste için: kalfayolu lab"))
    if not sys.stdin.isatty():
        raise KalfaYoluError(t("Labs are interactive; run this in a terminal.", "Lab etkileşimlidir, terminalde çalıştır."))
    d = all_labs[a.id]
    print(f"\n● {d['title']}\n\n{d['briefing']}\n")
    ev, seen = d["evidence"], []
    while len(seen) < len(ev):
        for i, e in enumerate(ev, 1):
            print(f"  {'✓' if i - 1 in seen else ' '} {i}. {e['check']}")
        c = ask(t("\nWhat do you check? (number, or empty to diagnose) ",
                  "\nNeye bakarsın? (numara, teşhis için boş) "))
        if not c:
            if seen:
                break
            print(t("Check at least one piece of evidence first.\n", "Önce en az bir kanıta bak.\n"))
            continue
        if c.isdigit() and 1 <= int(c) <= len(ev):
            if int(c) - 1 not in seen:
                seen.append(int(c) - 1)
            print("\n" + ev[int(c) - 1]["output"] + "\n")
    theory = ask(t("\nBefore you see the options: what do you think the root cause is? ",
                   "\nSeçenekleri görmeden yaz: sence kök neden ne? "))
    conf = ask_pct(t("How sure are you (in %)? ", "Yüzde kaç eminsin? "))

    def choose(title, options):
        opts = random.sample(options, len(options))
        print("\n" + title)
        for i, o in enumerate(opts, 1):
            print(f"  {i}. {o['text']}")
        while True:
            c = ask(t("Your choice: ", "Seçimin: "))
            if c.isdigit() and 1 <= int(c) <= len(opts):
                return opts[int(c) - 1]

    cause = choose(t("Root cause?", "Kök neden?"), d["causes"])
    action = choose(t("Your first action?", "İlk müdahalen?"), d["actions"])
    c_ok, a_ok = cause.get("correct") is True, action.get("correct") is True
    due = labs.record(db, a.id, c_ok, a_ok, len(seen), conf, theory)
    for label, pick, good, opts in ((t("Root cause", "Kök neden"), cause, c_ok, d["causes"]), (t("Action", "Müdahale"), action, a_ok, d["actions"])):
        print(f"\n{'✔' if good else '✘'} {label}: {pick['text']}\n  {pick['why']}")
        if not good:
            right = next(o for o in opts if o.get("correct"))
            print(t("  Correct: ", "  Doğrusu: ") + f"{right['text']}\n  {right['why']}")
    missed = [e["check"] for i, e in enumerate(ev) if e.get("key") and i not in seen]
    if missed:
        print(t("\nKey evidence you didn't check: ", "\nBakmadığın kilit kanıtlar: ") + ", ".join(missed))
    if theory:
        print(t("\nYour first theory: ", "\nSenin ilk teorin: ") + theory)
    print(f"\n{d['explanation']}\n\n" + t("Next review: ", "Tekrar: ") + when(due))


def cmd_report(db, a):
    r = engine.report(db)
    if a.json:
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return
    k = r["functions"]
    print(t(f"Functions: {k['total']} total, {k['started']} practiced, {k['control']} in the control group\n",
            f"Konular: {k['total']} toplam, {k['started']} çalışılan, {k['control']} kontrol grubu\n"))
    if not r["skills"]:
        print(t("No finished exercises yet.", "Henüz bitmiş egzersiz yok."))
    for name, s in r["skills"].items():
        bar = round(10 * s["solo"] / s["total"])
        print(f"  {name:<28} {'█' * bar}{'░' * (10 - bar)} {s['solo']}/{s['total']} "
              + t("without help", "yardımsız"))
    if r["confidence"]:
        o = r["confidence"]
        print(t(f"\nYou expected {o['expected']}%, you achieved {o['actual']}% ({o['n']} attempt(s))",
                f"\nTahminin %{o['expected']}, gerçek başarın %{o['actual']} ({o['n']} deneme)"))
    p, c = r["probe"]["practiced"], r["probe"]["control"]
    print(t("\nMeasurement: practiced ", "\nÖlçüm: pratik ") + f"{p['solved']}/{p['n']}, "
          + t("control ", "kontrol ") + f"{c['solved']}/{c['n']}"
          + ("" if min(p["n"], c["n"]) >= 10 else t("  (needs at least 10 in each group to mean anything)",
                                                        "  (yorum için iki grupta da en az 10 gerekli)")))
    if r["unprotected"]:
        print(t("\nFunctions your tests don't protect:\n  ", "\nTestlerin korumadığı fonksiyonlar:\n  ") + "\n  ".join(r["unprotected"]))


def cmd_status(db, a):
    c = engine.counts(db)
    if a.quiet and not (c["due"] or c["open"]):
        return
    print("Kalfa Yolu: " + t(f"{c['due']} due, {c['new']} new", f"{c['due']} tekrar, {c['new']} yeni konu")
          + (t(", one exercise open", ", açık egzersiz var") if c["open"] else ""))


def parser():
    p = argparse.ArgumentParser(prog="kalfayolu", description="AI-free practice from the code your agents wrote.")
    s = p.add_subparsers(dest="cmd", required=True)

    def add(name, fn, help):
        q = s.add_parser(name, help=help)
        q.set_defaults(fn=fn)
        return q

    q = add("init", cmd_init, "add a repository and scan it")
    q.add_argument("repo", nargs="?", default=".")
    q.add_argument("--test-cmd")
    q.add_argument("--timeout", type=int, default=120)
    q2 = add("scan", cmd_scan, "scan new commits")
    for x in (q, q2):
        x.add_argument("--days", type=int, default=90)
        x.add_argument("--all", action="store_true", help="also use commits without an agent trailer")
    q = add("next", cmd_next, "next exercise")
    q.add_argument("--kind", choices=["fix", "write"])
    q.add_argument("--hard", action="store_true", help="don't reveal where the bug is")
    q.add_argument("--probe", action="store_true", help="measurement: compare practiced and control functions")
    add("show", lambda db, a: show(need(db)), "show the open exercise")
    q = add("check", cmd_check, "test your solution")
    q.add_argument("--why")
    q.add_argument("--ai", action="store_true", help="I used AI help")
    add("hint", lambda db, a: print(engine.hint(db, need(db))), "gradual hint")
    add("giveup", lambda db, a: close(db, need(db), False, False, None), "show the solution, ask again tomorrow")
    q = add("lab", cmd_lab, "incident analysis")
    q.add_argument("id", nargs="?")
    q = add("report", cmd_report, "skill map")
    q.add_argument("--json", action="store_true")
    q = add("status", cmd_status, "what is due")
    q.add_argument("--quiet", action="store_true")
    add("mcp", None, "MCP server (stdio)")
    return p


def main(argv=None):
    a = parser().parse_args(argv)
    if a.cmd == "mcp":
        mcp.serve()
        return 0
    db = store.connect()
    try:
        return a.fn(db, a) or 0
    except KalfaYoluError as e:
        print(e, file=sys.stderr)
        return 1
    except (KeyboardInterrupt, EOFError):
        print(t("\nStopped.", "\nBırakıldı."))
        return 130
    finally:
        db.close()
