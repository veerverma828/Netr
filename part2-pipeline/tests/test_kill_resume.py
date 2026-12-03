"""Kill the real crawler partway through, restart it, and compare with an uninterrupted crawl.

Starts its own QuickShelf mock on a free port. Takes about 20 seconds.
    python -m unittest tests.test_kill_resume
"""
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
SUBSET = ["--stores", "S01", "S02", "--keywords", "protein bar", "oats",
          "--days", "2026-11-13", "2026-11-14", "--rate", "4"]


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def rows(db):
    con = sqlite3.connect(db)
    try:
        return {(s, k, d, p): (st, body, run) for s, k, d, p, st, body, run in con.execute(
            "SELECT store_id, keyword, day, page, state, body, run_id FROM fetches")}
    finally:
        con.close()


def settled_rows(db, timeout=20.0):
    """Rows after a kill, read once the killed crawler has really gone.

    In a Windows virtual environment `python.exe` is a launcher with the real interpreter as its child, so
    waiting on the process can return while the child is still shutting down. Reading then can fail
    ("disk I/O error") or see rows still being written. Wait until two reads in a row succeed and agree.
    """
    deadline, previous = time.time() + timeout, None
    while True:
        try:
            current = rows(db)
        except sqlite3.OperationalError:
            if time.time() > deadline:
                raise
            current = None
        if current is not None and current == previous:
            return current
        if current is not None and time.time() > deadline:
            raise AssertionError("the killed crawler was still writing after the timeout")
        previous = current
        time.sleep(0.5)


class KillResumeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.port = free_port()
        cls.mock = subprocess.Popen([sys.executable, str(ROOT / "quickshelf_mock.py"), "--port", str(cls.port)],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=ROOT)
        cls.base = f"http://127.0.0.1:{cls.port}"
        for _ in range(50):
            try:
                if httpx.get(cls.base + "/health", timeout=1).status_code == 200:
                    return
            except httpx.HTTPError:
                time.sleep(0.1)
        raise RuntimeError("mock did not start")

    @classmethod
    def tearDownClass(cls):
        cls.mock.kill()
        cls.mock.wait()

    def crawl_args(self, db):
        return [sys.executable, str(ROOT / "crawl.py"), "--base-url", self.base, "--db", str(db), *SUBSET]

    def finish(self, db):
        """Run to completion (a few tries, because the mock fails at random)."""
        for _ in range(4):
            done = subprocess.run(self.crawl_args(db), cwd=ROOT, capture_output=True, text=True, timeout=120)
            if done.returncode == 0:
                return done
        self.fail(f"crawl never completed:\n{done.stdout[-800:]}{done.stderr[-800:]}")

    def test_killed_crawl_resumes_and_matches_an_uninterrupted_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            clean, killed = Path(tmp) / "clean.db", Path(tmp) / "killed.db"
            self.finish(clean)
            expected = rows(clean)

            proc = subprocess.Popen(self.crawl_args(killed), cwd=ROOT, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL)
            deadline = time.time() + 60
            while time.time() < deadline:
                try:
                    if len(rows(killed)) >= 6:
                        break
                except sqlite3.Error:
                    pass
                time.sleep(0.1)
            proc.kill()  # no chance to clean up
            proc.wait()
            partial = settled_rows(killed)
            self.assertGreaterEqual(len(partial), 6, "crawler saved nothing before the kill")
            self.assertLess(len(partial), len(expected), "crawler finished before it was killed")

            self.finish(killed)
            resumed = rows(killed)

            self.assertEqual(set(resumed), set(expected))
            self.assertEqual({k: v[0] for k, v in resumed.items()}, {k: v[0] for k, v in expected.items()})
            self.assertTrue(all(resumed[k][1] == expected[k][1] for k in expected if expected[k][0] == "ok"),
                            "a saved response differs from the uninterrupted crawl")
            run_ids = {k: v[2] for k, v in resumed.items()}
            before_kill = {k for k, v in partial.items() if v[0] == "ok"}  # failed rows are retried on purpose
            self.assertTrue(all(run_ids[k] == partial[k][2] for k in before_kill),
                            "rows saved before the kill were fetched again")
            self.assertGreater(len(set(run_ids.values())), 1)


if __name__ == "__main__":
    unittest.main()
