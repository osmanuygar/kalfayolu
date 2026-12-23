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
    return p


SCHEMA = """
CREATE TABLE IF NOT EXISTS repos(
  id INTEGER PRIMARY KEY, path TEXT UNIQUE, test_cmd TEXT, timeout INTEGER,
  good_sha TEXT);
CREATE TABLE IF NOT EXISTS units(
  id INTEGER PRIMARY KEY, repo_id INTEGER, file TEXT, func TEXT,
  commit_sha TEXT, commit_msg TEXT, added_at REAL, control INTEGER DEFAULT 0,
  step INTEGER DEFAULT 0, due_at REAL, untested_sha TEXT,
  UNIQUE(repo_id, file, func));
CREATE TABLE IF NOT EXISTS exercises(
  id INTEGER PRIMARY KEY, unit_id INTEGER, kind TEXT, skill TEXT, op TEXT,
  line INTEGER, head_sha TEXT, original BLOB, workdir TEXT, failing TEXT,
  hard INTEGER DEFAULT 0, probe INTEGER DEFAULT 0, confidence INTEGER,
  hints INTEGER DEFAULT 0, attempts INTEGER DEFAULT 0,
  used_ai INTEGER DEFAULT 0, why TEXT, result TEXT, started_at REAL, ended_at REAL);
CREATE TABLE IF NOT EXISTS lab_runs(
  id INTEGER PRIMARY KEY, lab TEXT, cause_ok INTEGER, action_ok INTEGER,
  checks INTEGER, confidence INTEGER, theory TEXT, at REAL);
CREATE TABLE IF NOT EXISTS lab_state(lab TEXT PRIMARY KEY, step INTEGER, due_at REAL);
"""


def connect() -> sqlite3.Connection:
    db = sqlite3.connect(home() / "kalfayolu.db")
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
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
