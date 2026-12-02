"""The web server: serves the page, returns the numbers, and says clearly when it cannot.

    python -m unittest tests.test_server
"""
import os
import tempfile
import unittest
from pathlib import Path

import openai
import httpx
from fastapi.testclient import TestClient

import server
from pipeline.ask import ModelFailure, ModelNotConfigured, RateLimiter, ScriptedModel, call, say
from pipeline.ask_tools import Tools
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


class AskEndpointTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        server.DB = build_world(Path(tmp.name) / "q.db")
        server._cache.update(stamp=None, metrics=None)
        self.addCleanup(setattr, server, "DB", server.DB)
        self.addCleanup(setattr, server, "make_model", server.make_model)
        self.addCleanup(setattr, server, "_limiter", server._limiter)
        old = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(old)))
        server._limiter = RateLimiter(limit=100)
        self.client = TestClient(server.app)

    def use(self, *replies):
        model = ScriptedModel(replies)
        server.make_model = lambda: model
        return model

    def failing(self, error):
        class Broken:
            model, engine = "broken", "test"

            def complete(self, *args):
                raise error
        server.make_model = lambda: Broken()

    def post(self, question="How are we doing?", history=None):
        return self.client.post("/api/ask", json={"question": question, "history": history or []})

    def test_an_answer_comes_back_with_its_evidence(self):
        self.use(call("get_stock_alerts"), say(f"No product is out of stock as of {ALL_DAYS[-1]}."))
        reply = self.post("Is anything out of stock?")
        body = reply.json()
        self.assertEqual(reply.status_code, 200)
        self.assertEqual([t["name"] for t in body["tool_trace"]], ["get_stock_alerts"])
        self.assertEqual(body["grounding"]["unverified"], [])
        self.assertEqual(body["engine"], "scripted")

    def test_history_is_passed_to_the_model(self):
        model = self.use(say("ok"))
        self.post("and in Pune?", history=[["How are we doing?", "Fine."]])
        self.assertEqual([m["content"] for m in model.seen[0]["messages"]], ["How are we doing?", "Fine.", "and in Pune?"])

    def test_bad_questions_are_a_400_and_never_reach_the_model(self):
        model = self.use()
        self.assertEqual(self.post("   ").status_code, 400)
        self.assertEqual(self.post("x" * 501).status_code, 400)
        self.assertEqual(model.seen, [])

    def test_without_a_key_the_local_fallback_answers_and_says_so(self):
        os.environ.pop("GROQ_API_KEY", None)
        os.environ.pop("OPENAI_API_KEY", None)
        status = self.client.get("/api/ask/status").json()
        self.assertEqual(status, {"engine": "local", "model": "local-rules", "key_in_environment": False})
        reply = self.post("How did we do on big this week?")
        body = reply.json()
        self.assertEqual(reply.status_code, 200, reply.text)
        self.assertEqual((body["engine"], body["grounding"]["unverified"]), ("local", []))
        self.assertEqual([t["name"] for t in body["tool_trace"]], ["get_visibility"])
        self.assertIn("%", body["text"])

    def test_with_a_key_the_status_names_groq_and_the_chosen_model(self):
        os.environ.pop("OPENAI_API_KEY", None)
        os.environ.update(GROQ_API_KEY="placeholder-not-a-real-key", GROQ_MODEL="openai/gpt-oss-120b")
        status = self.client.get("/api/ask/status").json()
        self.assertEqual(status, {"engine": "groq", "model": "openai/gpt-oss-120b", "key_in_environment": True})

    def test_a_key_that_is_set_but_refused_is_reported_not_silently_replaced_by_the_fallback(self):
        self.failing(ModelNotConfigured("the Groq key was refused; check GROQ_API_KEY"))
        reply = self.post()
        self.assertEqual(reply.status_code, 503)
        self.assertIn("not set up", reply.json()["error"])

    def test_too_many_questions_are_a_429(self):
        server._limiter = RateLimiter(limit=1)
        self.use(say("ok"), say("ok"))
        self.assertEqual(self.post().status_code, 200)
        self.assertEqual(self.post().status_code, 429)

    def test_a_model_service_outage_is_a_502_without_internal_details(self):
        self.failing(openai.APIConnectionError(request=httpx.Request("POST", "https://api.example.com/x")))
        reply = self.post()
        self.assertEqual(reply.status_code, 502)
        self.assertNotIn("Traceback", reply.text)

    def test_the_services_own_rate_limit_is_a_429(self):
        self.failing(openai.RateLimitError("slow down", response=httpx.Response(429, request=httpx.Request("POST", "https://x")), body=None))
        self.assertEqual(self.post().status_code, 429)

    def test_an_unusable_model_answer_is_a_502_with_advice(self):
        self.failing(ModelFailure("invalid tool call twice"))
        reply = self.post()
        self.assertEqual(reply.status_code, 502)
        self.assertIn("rephras", reply.json()["error"])

    def test_an_unexpected_failure_is_a_generic_500_that_does_not_leak(self):
        self.failing(KeyError("secret-internal-detail"))
        reply = self.post()
        self.assertEqual(reply.status_code, 500)
        self.assertNotIn("secret-internal-detail", reply.text)

    def test_a_missing_database_is_a_503(self):
        server.DB = Path(tempfile.gettempdir()) / "definitely-not-here.db"
        server._cache.update(stamp=None, metrics=None)
        self.assertEqual(self.post().status_code, 503)
        self.assertEqual(self.client.get("/api/ask/status").status_code, 503)


if __name__ == "__main__":
    unittest.main()
