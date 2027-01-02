"""Connecting Kalfa Yolu to Claude Code (hook + MCP server), removing it again, and cleaning up."""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

from . import store

MATCHER = "Write|Edit|MultiEdit|Bash"
OURS = re.compile(r"""(^|[\s/\\"'])kalfayolu(\.exe)?["']?\s+hook\b""")  # also finds a hook added by hand


class InstallError(Exception):
    pass


def executable() -> str:
    """Absolute path of the kalfayolu command, so hooks work without relying on PATH."""
    found = shutil.which("kalfayolu")
    if found:
        return os.path.abspath(found)
    me = Path(sys.argv[0])
    if me.name.startswith("kalfayolu") and me.exists():
        return str(me.resolve())
    raise InstallError("can't find the kalfayolu command; install it first (e.g. pipx install ./kalfayolu)")


def _quote(path: str) -> str:
    if os.name == "nt":
        return f'"{path}"' if " " in path else path
    return shlex.quote(path)


def hook_command(exe: str) -> str:
    if os.name == "nt":
        return f"{_quote(exe)} hook"
    # The hook itself never fails; this also keeps Claude Code quiet if kalfayolu is later uninstalled.
    return f"{_quote(exe)} hook 2>/dev/null || true"


def settings_path() -> Path:
    base = os.environ.get("CLAUDE_CONFIG_DIR") or str(Path.home() / ".claude")
    return Path(base) / "settings.json"


def _load(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text("utf-8") or "{}")
    except (ValueError, UnicodeDecodeError) as e:
        raise InstallError(f"{path} is not valid JSON ({e}); fix it first, nothing was changed") from e
    if not isinstance(data, dict):
        raise InstallError(f"{path} does not hold a JSON object; nothing was changed")
    return data


def _save(path: Path, data: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    backup = path.with_name(path.name + ".kalfayolu-backup")
    if path.exists() and not backup.exists():
        shutil.copy2(path, backup)  # the first time only: the state before Kalfa Yolu touched it
    tmp = path.with_name(path.name + ".kalfayolu-tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", "utf-8")
    os.replace(tmp, path)  # atomic: an interrupted write can't leave a broken settings file


def _without_ours(groups) -> list:
    out = []
    for g in groups if isinstance(groups, list) else []:
        if not isinstance(g, dict):
            out.append(g)
            continue
        hooks = [h for h in g.get("hooks") or [] if not (isinstance(h, dict) and OURS.search(str(h.get("command", ""))))]
        if hooks:
            out.append({**g, "hooks": hooks})
        elif not g.get("hooks"):
            out.append(g)  # not ours: leave an unusual entry alone
    return out


def set_hook(exe: str, dry_run=False) -> str:
    """Adds or updates the PostToolUse hook. -> "added", "updated" or "unchanged"."""
    path = settings_path()
    data = _load(path)
    hooks = data.get("hooks")
    if not isinstance(hooks, dict):
        hooks = {}
    before = hooks.get("PostToolUse")
    groups = _without_ours(before)
    had_ours = groups != (before if isinstance(before, list) else [])
    groups.append({"matcher": MATCHER, "hooks": [{"type": "command", "command": hook_command(exe), "timeout": 15}]})
    if groups == before:
        return "unchanged"
    if not dry_run:
        _save(path, {**data, "hooks": {**hooks, "PostToolUse": groups}})
    return "updated" if had_ours else "added"


def remove_hook(dry_run=False) -> bool:
    path = settings_path()
    data = _load(path)
    hooks = data.get("hooks")
    if not isinstance(hooks, dict) or not isinstance(hooks.get("PostToolUse"), list):
        return False
    groups = _without_ours(hooks["PostToolUse"])
    if groups == hooks["PostToolUse"]:
        return False
    if not dry_run:
        hooks = {**hooks, "PostToolUse": groups}
        if not groups:
            del hooks["PostToolUse"]
        data = {**data, "hooks": hooks}
        if not hooks:
            del data["hooks"]
        _save(path, data)
    return True


def _claude() -> str | None:
    return shutil.which("claude")


def _run(args) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)


def mcp_snippet(exe: str) -> str:
    return json.dumps({"mcpServers": {"kalfayolu": {"command": exe, "args": ["mcp"]}}}, indent=2)


def set_mcp(exe: str, dry_run=False) -> str:
    """Registers the MCP server with Claude Code. -> "added", "updated", "unchanged" or "no-claude"."""
    claude = _claude()
    if not claude:
        return "no-claude"
    current = _run([claude, "mcp", "get", "kalfayolu"])
    if current.returncode == 0 and exe in current.stdout and "Scope: User" in current.stdout:
        return "unchanged"
    if dry_run:
        return "updated" if current.returncode == 0 else "added"
    if current.returncode == 0:
        _run([claude, "mcp", "remove", "kalfayolu", "-s", "user"])
    p = _run([claude, "mcp", "add", "kalfayolu", "-s", "user", "--", exe, "mcp"])
    if p.returncode:
        raise InstallError("claude mcp add failed: " + (p.stderr or p.stdout).strip()[-300:])
    return "updated" if current.returncode == 0 else "added"


def remove_mcp(dry_run=False) -> bool:
    claude = _claude()
    if not claude or _run([claude, "mcp", "get", "kalfayolu"]).returncode:
        return False
    if not dry_run:
        _run([claude, "mcp", "remove", "kalfayolu", "-s", "user"])
    return True


# ---------- cleaning up ----------

def leftovers(db) -> list[Path]:
    """Files Kalfa Yolu no longer needs: folders of closed exercises and the 0.1 database backup."""
    work = store.home() / "work"
    open_dirs = {r[0] for r in db.execute("SELECT workdir FROM exercises WHERE result IS NULL AND workdir IS NOT NULL")}
    out = [d for d in sorted(work.iterdir()) if d.is_dir() and str(d) not in open_dirs] if work.exists() else []
    old = store.home() / "kalfayolu-v1.db"
    return out + ([old] if old.exists() else [])


def remove(paths):
    home = store.home().resolve()
    for p in paths:
        if home not in p.resolve().parents:  # never delete outside the data folder
            continue
        shutil.rmtree(p) if p.is_dir() and not p.is_symlink() else p.unlink()


def purge():
    """Deletes all Kalfa Yolu data (~/.kalfayolu or KALFAYOLU_HOME)."""
    home = store.home()
    if home.resolve() in (Path.home().resolve(), Path(home.anchor)):
        raise InstallError(f"refusing to delete {home}")
    try:
        shutil.rmtree(home)
    except OSError as e:  # e.g. Windows won't delete a file another process has open
        raise InstallError(f"couldn't delete everything in {home} ({e.strerror or e}). If Kalfa Yolu is still "
                           "running somewhere (an open MCP client, a terminal), close it and run this again.") from e
