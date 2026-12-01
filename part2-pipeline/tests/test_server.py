"""The web server: serves the page, returns the numbers, and says clearly when it cannot.

    python -m unittest tests.test_server
"""
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

import server
from tests.test_metrics import ALL_DAYS, Spec, build_world


class ServerTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.original = server.DB
        self.addCleanup(setattr, server, "DB", self.original)
        server._cache.update(stamp=None, metrics=None)
        self.client = TestClient(server.app)

    def use(self, path):
        server.DB = Path(path)
        server._cache.update(stamp=None, metrics=None)

    def test_the_page_and_its_data_are_served(self):
        def push(store, keyword, day):
            late = day >= ALL_DAYS[-4] and keyword == "big" and store != "S08"
            return Spec(organic=0, sponsor="Brawn") if late else Spec()
        self.use(build_world(self.dir / "q.db", push))
        html = self.client.get("/")
        self.assertEqual(html.status_code, 200)
        self.assertIn("/api/page", html.text)
        data = self.client.get("/api/page").json()
        self.assertEqual(data["losers"][0]["primary"], "competitor_ads")
        self.assertIn("Brawn", data["headline"])
        self.assertEqual(self.client.get("/api/health").json(), {"ok": True, "latest_day": ALL_DAYS[-1]})

    def test_a_missing_database_gives_a_clear_503_not_a_crash(self):
        self.use(self.dir / "nothing.db")
        for url in ("/api/page", "/api/health"):
            reply = self.client.get(url)
            self.assertEqual(reply.status_code, 503)
            self.assertIn("crawl.py", reply.json()["error"])

    def test_a_database_without_verdicts_is_refused(self):
        path = self.dir / "q.db"
        build_world(path)
        import sqlite3
        con = sqlite3.connect(path)
        con.execute("DROP TABLE trust")
        con.commit()
        con.close()
        self.use(path)
        reply = self.client.get("/api/page")
        self.assertEqual(reply.status_code, 503)
        self.assertIn("check.py", reply.json()["error"])

    def test_new_data_is_picked_up_without_restarting(self):
        path = self.dir / "q.db"
        build_world(path)
        self.use(path)
        first = self.client.get("/api/page").json()["losers"]
        build_world(path, lambda s, k, d: Spec(organic=0, sponsor="Brawn") if d >= ALL_DAYS[-4] and k == "big" and s != "S08" else Spec())
        self.assertEqual(first, [])
        self.assertEqual(len(self.client.get("/api/page").json()["losers"]), 1)


if __name__ == "__main__":
    unittest.main()
