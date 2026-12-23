"""Local SQLite. No data leaves the machine."""
from __future__ import annotations

import os
import sqlite3
import time
from pathlib import Path

DAY = 86400
LADDER = [1, 3, 7, 16, 35, 90]  # days


def home() -> Path:
    p = Path(os.environ.get("KALFAYOLU_HOME", Path.home() / ".kalfayolu"))
    p.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:  # it holds code, setups and results: private to the user
        if p.stat().st_mode & 0o077 and p.owner() == Path.home().owner():
            p.chmod(0o700)
    except (OSError, NotImplementedError, KeyError):
        pass
    return p


VERSION = 2
SCHEMA = """
CREATE TABLE IF NOT EXISTS units(
  id INTEGER PRIMARY KEY, origin TEXT, func TEXT, source BLOB, examples TEXT,
  inputs TEXT, added_at REAL, control INTEGER DEFAULT 0,
  step INTEGER DEFAULT 0, due_at REAL, unchecked TEXT,
  UNIQUE(origin, func));
CREATE TABLE IF NOT EXISTS exercises(
  id INTEGER PRIMARY KEY, unit_id INTEGER, kind TEXT, skill TEXT, op TEXT,
  line INTEGER, original BLOB, workdir TEXT, file TEXT, failing TEXT,
  hard INTEGER DEFAULT 0, probe INTEGER DEFAULT 0, confidence INTEGER,
  hints INTEGER DEFAULT 0, attempts INTEGER DEFAULT 0,
  used_ai INTEGER DEFAULT 0, why TEXT, result TEXT, started_at REAL, ended_at REAL);
CREATE TABLE IF NOT EXISTS lab_runs(
  id INTEGER PRIMARY KEY, lab TEXT, cause_ok INTEGER, action_ok INTEGER,
  checks INTEGER, confidence INTEGER, theory TEXT, at REAL);
CREATE TABLE IF NOT EXISTS lab_state(lab TEXT PRIMARY KEY, step INTEGER, due_at REAL);
CREATE TABLE IF NOT EXISTS setups(
  id INTEGER PRIMARY KEY, source TEXT, session TEXT, title TEXT, cwd TEXT,
  created_at REAL, updated_at REAL, hidden INTEGER DEFAULT 0,
  learned_at REAL, step INTEGER DEFAULT 0, due_at REAL);
CREATE TABLE IF NOT EXISTS setup_steps(
  id INTEGER PRIMARY KEY, setup_id INTEGER, idx INTEGER, kind TEXT, text TEXT,
  path TEXT, output TEXT, why TEXT, pitfall TEXT);
CREATE TABLE IF NOT EXISTS setup_runs(
  id INTEGER PRIMARY KEY, setup_id INTEGER, total INTEGER, correct INTEGER,
  confidence INTEGER, at REAL);
"""


def connect() -> sqlite3.Connection:
    path = home() / "kalfayolu.db"
    db = sqlite3.connect(path)
    if db.execute("PRAGMA user_version").fetchone()[0] < VERSION and db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='repos'").fetchone():
        # 0.1 stored git repositories; keep that file and start fresh.
        db.close()
        path.rename(path.with_name("kalfayolu-v1.db"))
        db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    db.execute(f"PRAGMA user_version={VERSION}")
    return db


def next_step(step: int, outcome: str) -> tuple[int, float]:
    """outcome: solo | helped | failed -> (new step, next date)."""
    if outcome == "solo":
        wait, new = LADDER[min(step, len(LADDER) - 1)], min(step + 1, len(LADDER))
    elif outcome == "helped":
        wait, new = LADDER[max(0, min(step, len(LADDER)) - 1)], step
    else:
        wait, new = LADDER[0], 0
    return new, time.time() + wait * DAY
