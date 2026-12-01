"""SQLite ledger: every request's raw outcome, so a crawl can stop and resume.

`fetches` holds one row per (store, keyword, day, page) with the response exactly as
returned. `attempts` logs every try, including failures, for the checks step.
A row is written the moment its request settles, so killing the process loses
at most the requests that were in flight.
"""
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

OK, FAILED, UNAVAILABLE = "ok", "failed", "unavailable"

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL, finished_at TEXT, args TEXT, summary TEXT);
CREATE TABLE IF NOT EXISTS catalog (
    name TEXT PRIMARY KEY, fetched_at TEXT NOT NULL, body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS fetches (
    store_id TEXT NOT NULL, keyword TEXT NOT NULL, day TEXT NOT NULL, page INTEGER NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('ok', 'failed', 'unavailable')),
    total INTEGER, body TEXT,
    attempts INTEGER NOT NULL DEFAULT 0, last_outcome TEXT,
    fetched_at TEXT NOT NULL, run_id INTEGER,
    PRIMARY KEY (store_id, keyword, day, page));
CREATE TABLE IF NOT EXISTS attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT, run_id INTEGER,
    store_id TEXT, keyword TEXT, day TEXT, page INTEGER,
    at TEXT NOT NULL, outcome TEXT NOT NULL, http_status INTEGER, seconds REAL, detail TEXT);
CREATE INDEX IF NOT EXISTS attempts_by_outcome ON attempts (outcome);
"""


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Ledger:
    def __init__(self, path):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path))
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.executescript(SCHEMA)

    def start_run(self, args):
        with self.db:
            cur = self.db.execute("INSERT INTO runs (started_at, args) VALUES (?, ?)",
                                  (now(), json.dumps(args, default=str)))
        return cur.lastrowid

    def finish_run(self, run_id, summary):
        with self.db:
            self.db.execute("UPDATE runs SET finished_at=?, summary=? WHERE run_id=?",
                            (now(), json.dumps(summary), run_id))

    def save_catalog(self, name, body_text):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO catalog VALUES (?, ?, ?)", (name, now(), body_text))

    def load_catalog(self, name):
        row = self.db.execute("SELECT body FROM catalog WHERE name=?", (name,)).fetchone()
        return json.loads(row[0]) if row else None

    def save_fetch(self, run_id, key, state, total, body, attempts, last_outcome, attempt_log):
        """One transaction: the result and every attempt that led to it."""
        store, keyword, day, page = key
        with self.db:
            self.db.execute(
                """INSERT INTO fetches (store_id, keyword, day, page, state, total, body, attempts,
                                        last_outcome, fetched_at, run_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT (store_id, keyword, day, page) DO UPDATE SET
                     state=excluded.state, total=excluded.total, body=excluded.body,
                     attempts=fetches.attempts + excluded.attempts,
                     last_outcome=excluded.last_outcome, fetched_at=excluded.fetched_at,
                     run_id=excluded.run_id""",
                (store, keyword, day, page, state, total, body, attempts, last_outcome, now(), run_id))
            self.db.executemany(
                """INSERT INTO attempts (run_id, store_id, keyword, day, page, at, outcome,
                                         http_status, seconds, detail)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                [(run_id, store, keyword, day, page, a["at"], a["outcome"], a["http"], a["seconds"], a["detail"])
                 for a in attempt_log])

    def states(self):
        """{(store, keyword, day, page): state} for everything already settled."""
        return {(s, k, d, p): st for s, k, d, p, st in
                self.db.execute("SELECT store_id, keyword, day, page, state FROM fetches")}

    def page_one_totals(self):
        return {(s, k, d): t for s, k, d, t in self.db.execute(
            "SELECT store_id, keyword, day, total FROM fetches WHERE page=1 AND state='ok'")}

    def close(self):
        self.db.close()
