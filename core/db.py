from pathlib import Path
import sqlite3
from datetime import datetime

ROOT = Path(__file__).resolve().parents[1]
DB_PATH = ROOT / "data" / "runs.sqlite3"

def connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with connect() as conn:
        conn.execute("""
        CREATE TABLE IF NOT EXISTS runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id TEXT NOT NULL,
            task_name TEXT NOT NULL,
            status TEXT NOT NULL,
            started_at TEXT NOT NULL,
            finished_at TEXT,
            duration_seconds REAL,
            stdout TEXT,
            stderr TEXT,
            error_message TEXT
        )
        """)
        conn.commit()

def add_run(task_id, task_name, status, started_at, finished_at=None,
            duration_seconds=None, stdout="", stderr="", error_message=""):
    with connect() as conn:
        cur = conn.execute("""
        INSERT INTO runs(task_id, task_name, status, started_at, finished_at,
        duration_seconds, stdout, stderr, error_message)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (task_id, task_name, status, started_at, finished_at,
              duration_seconds, stdout, stderr, error_message))
        conn.commit()
        return cur.lastrowid

def list_runs(limit=100):
    with connect() as conn:
        rows = conn.execute("SELECT * FROM runs ORDER BY id DESC LIMIT ?", (int(limit),)).fetchall()
    return [dict(r) for r in rows]

def get_run(run_id):
    with connect() as conn:
        row = conn.execute("SELECT * FROM runs WHERE id=?", (int(run_id),)).fetchone()
    return dict(row) if row else None
