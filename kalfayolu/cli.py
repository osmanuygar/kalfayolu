from __future__ import annotations

import argparse
import json
import random
import re
import sys
import time
from pathlib import Path

from . import engine, install, labs, mcp, mutate, oracle, setups, store
from .engine import KalfaYoluError
from .i18n import t


class _Clean:
    """Removes terminal control sequences from everything printed.

    Stored text comes from AIs, pasted answers and command output; an escape sequence in it could rewrite
    what you see, set the window title or write to the clipboard (OSC 52).
    """
    BAD = re.compile(r"\x1b(\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(\x07|\x1b\\)?|[PX^_][^\x1b]*(\x1b\\)?|.)?"
                     r"|[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]")

    def __init__(self, stream):
        self.stream = stream

    def write(self, s):
        return self.stream.write(self.BAD.sub("", s))

    def __getattr__(self, name):
        return getattr(self.stream, name)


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
        print(t("  Task  : there is a bug in the code. Locate it from the failing cases and fix it.",
                "  Görev : Kodda bir hata var. Yerini yanlış sonuçlardan bul ve düzelt."))
    else:
        print(t(f"  Task  : there is a bug in {ex['func']}() in {ex['file']}. Find it and fix it.",
                f"  Görev : {ex['file']} içindeki {ex['func']}() fonksiyonunda bir hata var. Bul ve düzelt."))
    print(t("  Source: ", "  Kaynak: ") + f"{ex['origin']} ({when(ex['added_at'])})")
    print(t("  Wrong results:\n    ", "  Yanlış sonuçlar:\n    ") + ex["failing"].replace("\n", "\n    "))
    print(t(
        "\n  Don't open an agent in this folder. Done: kalfayolu check   Stuck: kalfayolu hint   Give up: kalfayolu giveup",
        "\n  Bu klasörde agent açma. Bitince: kalfayolu check   Takılınca: kalfayolu hint   Vazgeçince: kalfayolu giveup"))


def cmd_add(db, a):
    names, recorded = [], 0
    for src in a.paths or ["-"]:
        if src == "-":
            if sys.stdin.isatty():
                print(t("Paste the code (or the whole AI answer), then press Ctrl-D:",
                        "Kodu (ya da AI cevabının tamamını) yapıştır, sonra Ctrl-D:"))
            text, origin = sys.stdin.read(setups.MAX_TEXT + 1), a.name
            if len(text) > setups.MAX_TEXT:
                raise KalfaYoluError(t("Input is too large (max 1 MB).", "Girdi çok büyük (en fazla 1 MB)."))
        else:
            p = Path(src).expanduser()
            try:
                if p.stat().st_size > setups.MAX_TEXT:
                    raise KalfaYoluError(f"{src}: " + t("too large (max 1 MB)", "çok büyük (en fazla 1 MB)"))
                text = p.read_text("utf-8")
            except (OSError, UnicodeDecodeError) as e:
                raise KalfaYoluError(f"{src}: {e}") from e
            origin = a.name or str(p.resolve())
        names += engine.capture_text(db, text, origin)
        sid = setups.from_text(db, text, a.name)
        if sid:
            recorded += 1
            n = len(setups.steps(db, sid))
            print(t(f"Setup #{sid} recorded ({n} steps). To learn it: kalfayolu setup {sid}",
                    f"Kurulum #{sid} kaydedildi ({n} adım). Öğrenmek için: kalfayolu setup {sid}"))
    if names:
        print(t("Added: ", "Eklendi: ") + ", ".join(names))
    elif not recorded:
        print(t("No new functions (only top-level Python functions of 4+ lines are used).",
                "Yeni fonksiyon yok (yalnızca 4+ satırlık üst düzey Python fonksiyonları alınır)."))


def cmd_hook(db, a):
    """Claude Code PostToolUse hook. Never fails and never prints, so it can't disturb the agent."""
    try:
        data = sys.stdin.read(2_000_000)
        payload = json.loads(data or "{}")
        if isinstance(payload, dict):
            engine.hook(payload, db)
    except Exception:
        pass
    return 0


def cmd_next(db, a):
    if not engine.active(db):
        print(t("Preparing an exercise...", "Egzersiz hazırlanıyor..."))
        try:
            kind = oracle.sandbox()
        except oracle.OracleError:
            kind = "?"  # start() explains
        if kind is None and oracle.sandbox_mode() != "off":
            print(t("Warning: no working OS sandbox, AI code runs with Python-level protection only. "
                    "On Linux install bubblewrap; details: kalfayolu report",
                    "Uyarı: çalışan bir işletim sistemi sandbox'ı yok, AI kodu yalnızca Python düzeyinde "
                    "korumayla çalışıyor. Linux'ta bubblewrap kur; ayrıntı: kalfayolu report"))
        ex, skipped = engine.start(db, a.kind, a.hard, a.probe)
        if skipped:
            print(t("Note: I can't grade these functions: ",
                    "Not: şu fonksiyonları puanlayamıyorum: ") + ", ".join(skipped))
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
        print(t("✘ Not yet:\n  ", "✘ Henüz değil:\n  ") + out.replace("\n", "\n  "))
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


def cmd_setup(db, a):
    if a.id is None:
        rows = setups.listing(db)
        if not rows:
            print(t("No setups recorded yet. Add the hook, the MCP server, or paste an answer with 'kalfayolu add'.",
                    "Henüz kurulum kaydı yok. Hook'u ya da MCP sunucusunu ekle veya 'kalfayolu add' ile bir cevap yapıştır."))
            return
        for r in rows:
            s = (t("learn", "öğren") if r["learned_at"] is None
                 else t("DUE", "TEKRAR ZAMANI") if (r["due_at"] or 0) <= time.time() else when(r["due_at"]))
            n = len(setups.steps(db, r["id"]))
            print(f"  #{r['id']:<4} {s:<14} {setups.title(db, r)}  ({n} " + t("steps", "adım") + ")")
        print(t("\nTo start one: kalfayolu setup <id>", "\nBaşlatmak için: kalfayolu setup <id>"))
        return
    row = db.execute("SELECT * FROM setups WHERE id=?", (a.id,)).fetchone()
    if not row or not setups.visible(db, row):
        raise KalfaYoluError(t("No such setup. To list them: kalfayolu setup", "Böyle bir kurulum yok. Liste için: kalfayolu setup"))
    st = setups.steps(db, a.id)
    if a.steps:
        for s in st:
            print(f"\n{s['idx'] + 1}. " + (s["text"] if s["kind"] == "cmd" else f"[{s['path']}]\n{s['text']}"))
            if s["why"]:
                print("   → " + s["why"])
        return
    if not sys.stdin.isatty():
        raise KalfaYoluError(t("This is interactive; run it in a terminal.", "Bu etkileşimli, terminalde çalıştır."))
    print(f"\n● {setups.title(db, row)}\n")
    if row["learned_at"] is None or a.learn:
        learn(db, row, st)
    else:
        review(db, row, st)


def learn(db, row, st):
    print(t("First, learn it. For each step, say what you think it does before you see the reason.\n"
            "Guessing wrong is fine: that's what makes the answer stick.",
            "Önce öğren. Her adımda, nedenini görmeden önce sence ne yaptığını yaz.\n"
            "Yanlış tahmin sorun değil, cevabı akılda tutan da bu."))
    for s in st:
        print(f"\n── {s['idx'] + 1}/{len(st)} " + "─" * 30)
        if s["kind"] == "cmd":
            print("  $ " + s["text"])
        else:
            lines = s["text"].splitlines()
            print(f"  [{s['path']}]\n    " + "\n    ".join(lines[:15]) + ("\n    ..." if len(lines) > 15 else ""))
        ask(t("\n  What does this do, and why is it needed? ", "\n  Bu ne yapıyor, neden gerekli? "))
        if s["why"]:
            print(t("  Reason: ", "  Nedeni: ") + s["why"])
        else:
            print(t("  (No reason was recorded. If you can't explain it, look it up now.)",
                    "  (Neden kaydedilmemiş. Açıklayamıyorsan şimdi araştır.)"))
        if s["pitfall"]:
            print(t("  Watch out: ", "  Dikkat: ") + s["pitfall"])
        if s["output"]:
            print(t("  Output was: ", "  Çıktı: ") + s["output"].strip().splitlines()[-1][:120])
    setups.finish_learn(db, row["id"])
    print(t("\nDone. First review: ", "\nBitti. İlk tekrar: ") + when(time.time() + store.DAY))


def review(db, row, st):
    qs = setups.questions(st)
    if not qs:
        raise KalfaYoluError(t("Not enough recorded detail for questions. See the steps: kalfayolu setup <id> --steps",
                               "Soru üretecek kadar kayıt yok. Adımlara bak: kalfayolu setup <id> --steps"))
    conf = ask_pct(t("How sure are you (in %) that you'll get them all right? ",
                     "Hepsini doğru bileceğine yüzde kaç eminsin? "))
    right = 0
    for i, q in enumerate(qs, 1):
        print(f"\n{i}/{len(qs)}. {q['prompt']}")
        for j, o in enumerate(q.get("options") or [], 1):
            print(f"    {j}. {o}")
        ok = setups.grade(q, ask(t("  Answer: ", "  Cevap: ")))
        right += ok
        print("  ✔" if ok else "  ✘ " + t("Correct: ", "Doğrusu: ") + q["answer"])
        if not ok and q.get("step") is not None and st[q["step"]]["why"] and q["type"] != "why":
            print(t("  Reason: ", "  Nedeni: ") + st[q["step"]]["why"])
    outcome, due = setups.record(db, row["id"], len(qs), right, conf)
    print(f"\n{right}/{len(qs)} " + t("correct. Next review: ", "doğru. Sonraki tekrar: ") + when(due))


def _confirm(question, yes):
    if yes:
        return True
    if not sys.stdin.isatty():
        raise KalfaYoluError(t("Not a terminal: add --yes to confirm.", "Terminal değil: onaylamak için --yes ekle."))
    return ask(question + t(" [y/N] ", " [e/H] ")).lower().startswith(("y", "e"))


def cmd_install(db, a):
    dry = a.dry_run
    if dry:
        print(t("Dry run: nothing will be changed.", "Deneme: hiçbir şey değiştirilmeyecek."))
    try:
        exe = install.executable()
        if not a.no_hook:
            r = install.set_hook(exe, dry)
            print(t("Hook       ", "Hook       ") + {
                "added": t("added to ", "eklendi: "), "updated": t("updated in ", "güncellendi: "),
                "unchanged": t("already set in ", "zaten ayarlı: ")}[r] + str(install.settings_path()))
        if not a.no_mcp:
            r = install.set_mcp(exe, dry)
            if r == "no-claude":
                print(t("MCP server skipped: the claude command isn't installed. For other clients (Cursor, "
                        "Claude Desktop...) add this to their MCP settings:\n",
                        "MCP sunucusu atlandı: claude komutu kurulu değil. Diğer istemciler (Cursor, Claude "
                        "Desktop...) için bunu MCP ayarlarına ekle:\n") + install.mcp_snippet(exe))
            else:
                print(t("MCP server ", "MCP sunucusu ") + {
                    "added": t("registered (user scope)", "kaydedildi (kullanıcı düzeyi)"),
                    "updated": t("updated (user scope)", "güncellendi (kullanıcı düzeyi)"),
                    "unchanged": t("already registered", "zaten kayıtlı")}[r])
    except install.InstallError as e:
        raise KalfaYoluError(str(e)) from e
    if not dry:
        print(t("\nStart a new Claude Code session (or open /hooks once) for it to take effect.",
                "\nEtkinleşmesi için yeni bir Claude Code oturumu başlat (ya da /hooks menüsünü bir kez aç)."))


def cmd_uninstall(db, a):
    try:
        hook = install.remove_hook(a.dry_run)
        server = install.remove_mcp(a.dry_run)
    except install.InstallError as e:
        raise KalfaYoluError(str(e)) from e
    print(t("Hook: ", "Hook: ") + (t("removed", "kaldırıldı") if hook else t("not found", "bulunamadı")))
    print(t("MCP server: ", "MCP sunucusu: ") + (t("removed", "kaldırıldı") if server else t("not found", "bulunamadı")))
    if a.purge and not a.dry_run:
        home = store.home()
        if _confirm(t(f"Delete all Kalfa Yolu data in {home}?", f"{home} içindeki bütün Kalfa Yolu verileri silinsin mi?"),
                    a.yes):
            db.close()
            try:
                install.purge()
            except install.InstallError as e:
                raise KalfaYoluError(str(e)) from e
            print(t("Data deleted.", "Veriler silindi."))


def cmd_clean(db, a):
    items = install.leftovers(db)
    if not items:
        print(t("Nothing to clean.", "Temizlenecek bir şey yok."))
        return
    for p in items:
        print("  " + str(p))
    if a.dry_run:
        return
    if _confirm(t(f"Delete these {len(items)} item(s)?", f"Bu {len(items)} öğe silinsin mi?"), a.yes):
        install.remove(items)
        print(t("Cleaned.", "Temizlendi."))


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
    print(t("\nOS sandbox for AI code: ", "\nAI kodu için işletim sistemi sandbox'ı: ")
          + (r["sandbox"] or t("none (see README: Security)", "yok (README: Security)")))
    if r["unchecked"]:
        print(t("\nFunctions I can't grade:\n  ", "\nPuanlayamadığım fonksiyonlar:\n  ") + "\n  ".join(r["unchecked"]))


def cmd_status(db, a):
    c = engine.counts(db)
    if a.quiet and not (c["due"] or c["open"] or c["setups"]):
        return
    print("Kalfa Yolu: " + t(f"{c['due']} due, {c['new']} new", f"{c['due']} tekrar, {c['new']} yeni konu")
          + (t(f", {c['setups']} setup(s) to learn or review", f", {c['setups']} kurulum tekrarı") if c["setups"] else "")
          + (t(", one exercise open", ", açık egzersiz var") if c["open"] else ""))


def parser():
    p = argparse.ArgumentParser(prog="kalfayolu", description="AI-free practice from the code your AI wrote.")
    s = p.add_subparsers(dest="cmd", required=True)

    def add(name, fn, help):
        q = s.add_parser(name, help=help)
        q.set_defaults(fn=fn)
        return q

    q = add("add", cmd_add, "add code an AI wrote (files, or '-' / nothing to paste)")
    q.add_argument("paths", nargs="*")
    q.add_argument("--name", help="a label for pasted code; the same label updates it later")
    add("hook", cmd_hook, "Claude Code PostToolUse hook (reads JSON from stdin)")
    q = add("next", cmd_next, "next exercise")
    q.add_argument("--kind", choices=["fix", "write"])
    q.add_argument("--hard", action="store_true", help="don't reveal where the bug is")
    q.add_argument("--probe", action="store_true", help="measurement: compare practiced and control functions")
    add("show", lambda db, a: show(need(db)), "show the open exercise")
    q = add("check", cmd_check, "check your solution")
    q.add_argument("--why")
    q.add_argument("--ai", action="store_true", help="I used AI help")
    add("hint", lambda db, a: print(engine.hint(db, need(db))), "gradual hint")
    add("giveup", lambda db, a: close(db, need(db), False, False, None), "show the solution, ask again tomorrow")
    q = add("lab", cmd_lab, "incident analysis")
    q.add_argument("id", nargs="?")
    q = add("setup", cmd_setup, "learn and review setups an AI did for you")
    q.add_argument("id", nargs="?", type=int)
    q.add_argument("--learn", action="store_true", help="go through the walkthrough again")
    q.add_argument("--steps", action="store_true", help="just list the recorded steps")
    q = add("report", cmd_report, "skill map")
    q.add_argument("--json", action="store_true")
    q = add("status", cmd_status, "what is due")
    q.add_argument("--quiet", action="store_true")
    add("mcp", None, "MCP server (stdio)")
    q = add("install", cmd_install, "connect to Claude Code: hook and MCP server")
    q.add_argument("--no-hook", action="store_true")
    q.add_argument("--no-mcp", action="store_true")
    q.add_argument("--dry-run", action="store_true", help="show what would change")
    q = add("uninstall", cmd_uninstall, "remove the hook and MCP server")
    q.add_argument("--purge", action="store_true", help="also delete all data")
    q.add_argument("--yes", action="store_true")
    q.add_argument("--dry-run", action="store_true")
    q = add("clean", cmd_clean, "delete leftover exercise folders and old backups")
    q.add_argument("--yes", action="store_true")
    q.add_argument("--dry-run", action="store_true")
    return p


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):  # a Windows console may not be UTF-8: never crash on "✔" or "ş"
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    if not isinstance(sys.stdout, _Clean):
        sys.stdout = _Clean(sys.stdout)
        sys.stderr = _Clean(sys.stderr)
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
