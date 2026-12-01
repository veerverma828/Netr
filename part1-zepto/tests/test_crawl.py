"""Offline tests with a fake Zepto. No network, no real session data.

    python -m unittest discover -s tests -t .
"""
import contextlib
import csv
import io
import tempfile
import unittest
from pathlib import Path

import httpx

import crawl
from zepto import client as zc
from zepto import parse

STORE, SECOND = "store-aaa", "store-bbb"


def card(name, store=STORE):
    return {"productResponse": {"storeId": store, "discountedSellingPrice": 5500, "outOfStock": False,
                                "availableQuantity": 4, "meta": {"is_fly_wheel_ad": False},
                                "productVariant": {"formattedPacksize": "1 pc"},
                                "product": {"name": name, "brand": "Amul"}}}


def results(page, names, end=False):
    return {"currentPage": page, "hasReachedEnd": end, "userSessionId": "private",
            "layout": [{"widgetName": "SEARCHED_PRODUCTS_0",
                        "data": {"items": [card(n) for n in names]}}]}


class FakeZepto:
    """Answers like Zepto. `fail` maps a request number to a canned response."""

    def __init__(self, fail=None):
        self.calls, self.fail = [], fail or {}

    def __call__(self, request):
        self.calls.append(request)
        if len(self.calls) in self.fail:
            outcome = self.fail[len(self.calls)]
            if isinstance(outcome, BaseException):
                raise outcome
            return outcome
        path, q = request.url.path, request.url.params
        if path == zc.SUGGEST_PATH:
            return httpx.Response(200, json={"predictions": [
                {"description": "Koramangala 5th Block, Bengaluru", "place_id": "pl1"}]})
        if path == zc.DETAILS_PATH:
            return httpx.Response(200, json={"result": {"geometry": {"location": {"lat": 12.93, "lng": 77.62}}}})
        if path == zc.PAGE_PATH:
            return httpx.Response(200, json={"storeServiceableResponse": {
                "serviceable": True, "storeId": STORE, "secondaryStoreIds": [SECOND]}})
        page = int(q["pageNumber"])
        return httpx.Response(200, json=results(page, [f"{q['query']} {page}a", f"{q['query']} {page}b"]))


class CrawlTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        captures = self.root / "captures"
        captures.mkdir()
        base = "https://zepto.test"
        curl = "curl '{}' -H 'store_id: old' -H 'store_etas: x' -b 'a=1'"
        paths = [f"{zc.SEARCH_PATH}?query=x&mode=AUTOSUGGEST&pageNumber=0", f"{zc.SUGGEST_PATH}?place_name=x",
                 f"{zc.DETAILS_PATH}?place_id=x", f"{zc.PAGE_PATH}?latitude=1"]
        self.session = captures / "session.curl.txt"
        self.session.write_text((" ;" + chr(10)).join(curl.format(base + path) for path in paths))

    def run_crawl(self, fake):
        client = zc.Client(transport=httpx.MockTransport(fake), sleep=lambda s: None, log=lambda s: None)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = crawl.main(["--localities", "koramangala", "--run", "t",
                               "--captures", str(self.root / "captures"), "--out", str(self.root / "out")], client)
        return code, out.getvalue()

    def rows(self):
        with open(self.root / "out" / "t" / "results.csv", encoding="utf-8-sig", newline="") as fh:
            return list(csv.DictReader(fh))

    def test_full_run(self):
        fake = FakeZepto()
        code, _ = self.run_crawl(fake)
        self.assertEqual((code, len(fake.calls), len(self.rows())), (0, 23, 40))
        first = self.rows()[:4]
        self.assertEqual([r["position"] for r in first], ["1", "2", "3", "4"])  # runs across pages
        self.assertEqual((first[0]["price"], first[0]["in_stock"], first[0]["sponsored"]),
                         ("55.00", "yes", "no"))
        search = fake.calls[3]
        self.assertEqual(search.headers["store_id"], STORE)
        self.assertEqual(search.headers["store_ids"], f"{STORE},{SECOND}")
        self.assertNotIn("store_etas", search.headers)
        saved = (self.root / "out" / "t" / "raw" / "koramangala" / "chips__p0.json").read_text()
        self.assertNotIn("private", saved)

    def test_killed_run_resumes_without_refetching(self):
        code, _ = self.run_crawl(FakeZepto(fail={9: KeyboardInterrupt()}))
        self.assertEqual(code, 2)
        self.assertEqual(len(self.rows()), 10)  # 5 pages were saved before the stop
        second = FakeZepto()
        code, _ = self.run_crawl(second)
        self.assertEqual((code, len(second.calls), len(self.rows())), (0, 15, 40))

    def test_refusal_stops_immediately(self):
        fake = FakeZepto(fail={5: httpx.Response(403, json={})})
        code, out = self.run_crawl(fake)
        self.assertEqual((code, len(fake.calls)), (2, 5))
        self.assertIn("refused", out)

    def test_rate_limit_and_server_error_are_retried(self):
        fake = FakeZepto(fail={4: httpx.Response(429, headers={"Retry-After": "1"}),
                               5: httpx.Response(502)})
        code, _ = self.run_crawl(fake)
        self.assertEqual((code, len(fake.calls), len(self.rows())), (0, 25, 40))

    def test_empty_200_is_not_saved_and_is_reported_missing(self):
        empty = httpx.Response(200, json={"currentPage": 0, "layout": [], "totalProductCount": 0})
        code, out = self.run_crawl(FakeZepto(fail={4: empty, 5: empty}))
        self.assertEqual(code, 1)
        self.assertIn("9/10 searches complete", out)
        self.assertNotIn("protein bar", {r["keyword"] for r in self.rows()})

    def test_incomplete_capture_sends_nothing_despite_older_files(self):
        full = self.session.read_text().split(" ;" + chr(10))
        (self.session.parent / "location-suggest.curl.txt").write_text(full[1])  # stale, must be ignored
        self.session.write_text(full[0])
        fake = FakeZepto()
        code, out = self.run_crawl(fake)
        self.assertEqual((code, len(fake.calls)), (2, 0))
        self.assertIn("suggest, details, store", out)

    def test_out_of_stock_block_is_kept_in_screen_order(self):
        body = results(0, ["a"])
        gone = card("b")
        gone["productResponse"]["outOfStock"] = True
        body["layout"].append({"widgetName": "ORGANIC_OOS_SEARCH_WIDGET", "data": {"items": [gone]}})
        cards, others = parse.search_page(body, 0)
        rows = [parse.row(c, i, "l", "k", "t") for i, c in enumerate(cards, 1)]
        self.assertEqual(([r["in_stock"] for r in rows], others), (["yes", "no"], []))

    def test_overlap_between_pages_is_dropped(self):
        run = self.root / "out" / "t"
        for page, names in enumerate((["a", "b"], ["b", "c"])):
            body = results(page, names)
            for c in body["layout"][0]["data"]["items"]:
                c["productResponse"]["productVariant"]["id"] = c["productResponse"]["product"]["name"]
            crawl.save_json(crawl.page_file(run, "koramangala", "chips", page),
                            {"crawled_at": "t", "other_product_widgets": [], "response": body})
        rows, coverage = crawl.export(run)
        self.assertEqual([(r["position"], r["product"][0]) for r in rows], [(1, "a"), (2, "b"), (3, "c")])
        self.assertEqual(sum(c["repeats_dropped"] for c in coverage), 1)

    def test_sponsored_values(self):
        for flag, expected in ((True, "yes"), (False, "no"), (None, "unknown")):
            item = card("a")
            item["productResponse"]["meta"] = {} if flag is None else {"is_fly_wheel_ad": flag}
            self.assertEqual(parse.row(item, 1, "l", "k", "t")["sponsored"], expected)

    def test_related_products_are_left_out(self):
        body = results(0, ["a"])
        body["layout"] += [{"widgetName": "RELATED_PRODUCT_WIDGET"},
                           {"widgetName": "SEARCHED_PRODUCTS_9", "data": {"items": [card("b")]}}]
        cards, others = parse.search_page(body, 0)
        self.assertEqual([c["productResponse"]["product"]["name"] for c in cards], ["a"])
        self.assertEqual(others, [f"{parse.RELATED_NOTE} (1)"])

    def test_wrong_page_is_rejected(self):
        with self.assertRaises(parse.BadResponse):
            parse.search_page(results(0, ["a"]), 1)


if __name__ == "__main__":
    unittest.main()
