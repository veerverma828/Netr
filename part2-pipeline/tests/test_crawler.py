"""Crawler behaviour against a fake QuickShelf. No network, no real mock.

    python -m unittest discover -s tests -t .
"""
import tempfile
import unittest
from pathlib import Path

import httpx

from pipeline.crawler import Crawl, load_catalog, summarize
from pipeline.fetcher import Fetcher
from pipeline.ledger import FAILED, OK, UNAVAILABLE, Ledger
from pipeline.validate import check_search, pages_needed

STORES = [{"store_id": "S01"}, {"store_id": "S02"}]
KEYWORDS = [{"keyword": "big", "monthly_searches": 9000}, {"keyword": "small", "monthly_searches": 100}]
TOTALS = {"big": 20, "small": 6, "none": 0}


def serp(store, keyword, day, page, total):
    first = 8 * (page - 1)
    count = max(0, min(8, total - first))
    return {"store_id": store, "keyword": keyword, "day": day, "page": page, "total": total,
            "has_next": page * 8 < total,
            "results": [{"position": first + i + 1, "product_id": f"P{i}", "title": "t", "brand": "B",
                         "price": 50, "mrp": 60, "in_stock": True, "sponsored": i == 0 and page == 1}
                        for i in range(count)]}


class FakeServer:
    """Serves valid data. `script` maps (store, keyword, day, page) to a list of
    canned responses used first, one per call, before normal service resumes."""

    def __init__(self, script=None):
        self.script, self.calls = script or {}, []

    def __call__(self, request):
        path = request.url.path
        if path == "/v1/stores":
            return httpx.Response(200, json={"stores": STORES})
        if path == "/v1/keywords":
            return httpx.Response(200, json={"keywords": KEYWORDS})
        q = request.url.params
        key = (q["store"], q["keyword"], q["day"], int(q["page"]))
        self.calls.append(key)
        queue = self.script.get(key)
        if queue:
            return queue.pop(0)
        return httpx.Response(200, json=serp(*key[:3], key[3], TOTALS[key[1]]))


class Clock:
    def __init__(self):
        self.now, self.sleeps = 1000.0, []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


class CrawlerTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "q.db"
        self.clock = Clock()

    def crawl(self, server, days=("2026-11-01",), keywords=KEYWORDS, **options):
        ledger = Ledger(self.path)
        self.addCleanup(ledger.close)
        fetcher = Fetcher("http://x", rate=1000, transport=httpx.MockTransport(server),
                          clock=self.clock, sleep=self.clock.sleep)
        stores, kws = load_catalog(fetcher, ledger)
        kws = [k for k in kws if k["keyword"] in {x["keyword"] for x in keywords}]
        run = Crawl(ledger, fetcher, workers=1, log=lambda s: None, **options)
        run.run(ledger.start_run({}), stores, kws, list(days))
        return ledger

    def test_page_one_first_then_only_the_pages_the_total_calls_for(self):
        server = FakeServer()
        ledger = self.crawl(server, days=("2026-11-01", "2026-11-02"))
        self.assertEqual(len(server.calls), 16)  # (3 + 1) searches x 2 stores x 2 days
        self.assertEqual({c[3] for c in server.calls if c[1] == "small"}, {1})
        self.assertEqual({c[3] for c in server.calls if c[1] == "big"}, {1, 2, 3})
        self.assertEqual(set(ledger.states().values()), {OK})
        first_extra = next(i for i, c in enumerate(server.calls) if c[3] > 1)
        self.assertTrue(all(c[3] == 1 for c in server.calls[:first_extra]))
        self.assertEqual(server.calls[0][2], "2026-11-02")  # newest day first

    def test_rate_limit_pauses_and_recovers(self):
        key = ("S01", "big", "2026-11-01", 1)
        server = FakeServer({key: [httpx.Response(429, headers={"Retry-After": "3"})]})
        before = self.clock.now
        ledger = self.crawl(server, keywords=KEYWORDS[:1])
        self.assertEqual(ledger.states()[key], OK)
        self.assertGreaterEqual(self.clock.now - before, 3)
        outcomes = [o for (o,) in ledger.db.execute("SELECT outcome FROM attempts WHERE store_id='S01' AND page=1")]
        self.assertEqual(outcomes, ["rate_limited", "ok"])

    def test_transient_500_is_retried(self):
        key = ("S01", "big", "2026-11-01", 2)
        server = FakeServer({key: [httpx.Response(500), httpx.Response(500)]})
        ledger = self.crawl(server, keywords=KEYWORDS[:1])
        self.assertEqual(ledger.states()[key], OK)
        self.assertEqual(ledger.db.execute("SELECT attempts FROM fetches WHERE store_id='S01' AND page=2").fetchone(), (3,))

    def test_silent_empty_200_is_not_accepted_as_no_results(self):
        key = ("S01", "small", "2026-11-01", 1)
        empty = {"store_id": "S01", "keyword": "small", "day": "2026-11-01", "page": 1, "has_next": False, "results": []}
        ledger = self.crawl(FakeServer({key: [httpx.Response(200, json=empty)]}), keywords=KEYWORDS[1:])
        self.assertEqual(ledger.states()[key], OK)
        row = ledger.db.execute("SELECT total FROM fetches WHERE store_id='S01'").fetchone()
        self.assertEqual(row, (6,))

    def test_a_real_zero_is_kept_as_a_measured_zero(self):
        key = ("S01", "small", "2026-11-01", 1)
        zero = serp("S01", "small", "2026-11-01", 1, 0)
        server = FakeServer({key: [httpx.Response(200, json=zero)]})
        ledger = self.crawl(server, keywords=KEYWORDS[1:])
        self.assertEqual(ledger.db.execute("SELECT state, total FROM fetches WHERE store_id='S01'").fetchone(), (OK, 0))
        self.assertEqual(server.calls.count(key), 1)

    def test_persistent_silent_failure_is_failed_and_retried_on_resume(self):
        key = ("S01", "small", "2026-11-01", 1)
        empty = {"store_id": "S01", "keyword": "small", "day": "2026-11-01", "page": 1, "has_next": False, "results": []}
        ledger = self.crawl(FakeServer({key: [httpx.Response(200, json=empty)] * 4}), keywords=KEYWORDS[1:])
        self.assertEqual(ledger.states()[key], FAILED)
        server = FakeServer()
        ledger = self.crawl(server, keywords=KEYWORDS[1:])
        self.assertEqual(ledger.states()[key], OK)
        self.assertEqual(server.calls.count(key), 1)

    def test_502_is_unavailable_and_only_retried_when_asked(self):
        key = ("S02", "big", "2026-11-01", 2)
        bad = httpx.Response(502, json={"error": "upstream_unavailable"})
        ledger = self.crawl(FakeServer({key: [bad] * 6}), keywords=KEYWORDS[:1])
        self.assertEqual(ledger.states()[key], UNAVAILABLE)
        server = FakeServer()
        self.crawl(server, keywords=KEYWORDS[:1])
        self.assertNotIn(key, server.calls)
        server = FakeServer()
        ledger = self.crawl(server, keywords=KEYWORDS[:1], retry_unavailable=True)
        self.assertEqual(ledger.states()[key], OK)

    def test_response_for_a_different_store_is_rejected(self):
        key = ("S01", "small", "2026-11-01", 1)
        other = serp("S02", "small", "2026-11-01", 1, 6)
        ledger = self.crawl(FakeServer({key: [httpx.Response(200, json=other)]}), keywords=KEYWORDS[1:])
        outcomes = [o for (o,) in ledger.db.execute("SELECT outcome FROM attempts WHERE store_id='S01'")]
        self.assertEqual(outcomes, ["invalid", "ok"])

    def test_finished_crawl_makes_no_requests_when_run_again(self):
        self.crawl(FakeServer())
        server = FakeServer()
        self.crawl(server)
        self.assertEqual(server.calls, [])

    def test_summary_reports_what_is_missing(self):
        key = ("S01", "big", "2026-11-01", 3)
        bad = httpx.Response(502, json={})
        ledger = self.crawl(FakeServer({key: [bad] * 3}), keywords=KEYWORDS[:1])
        report = summarize(ledger, STORES, KEYWORDS[:1], {"2026-11-01"})
        self.assertEqual(report["unavailable_by_store_day"], {"S01 2026-11-01": 1})
        self.assertEqual(report["page1_searches_without_data"], 0)


class ValidateTest(unittest.TestCase):
    def good(self, **change):
        body = serp("S01", "big", "d", 2, 20)
        body.update(change)
        return body

    def test_valid_and_invalid_shapes(self):
        self.assertIsNone(check_search(self.good(), "S01", "big", "d", 2))
        for change in ({"total": None}, {"page": 1}, {"has_next": False}, {"results": []}):
            self.assertIsNotNone(check_search(self.good(**change), "S01", "big", "d", 2), change)
        self.assertIsNotNone(check_search(self.good(), "S02", "big", "d", 2))

    def test_pages_needed(self):
        self.assertEqual([pages_needed(t) for t in (0, 6, 8, 9, 20, 24, 40)], [1, 1, 1, 2, 3, 3, 3])


if __name__ == "__main__":
    unittest.main()
