"""The build step: tables, coverage, and the S07-into-S03 merge, on a small synthetic ledger.

    python -m unittest discover -s tests -t .
"""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from pipeline.build import build
from pipeline.crawler import ALL_DAYS
from pipeline.ledger import OK, UNAVAILABLE, Ledger

STORES = [
    {"store_id": "S01", "name": "One", "city": "Blr", "lat": 1, "lng": 2},
    {"store_id": "S03", "name": "Three", "city": "Blr", "lat": 1, "lng": 2},
    {"store_id": "S07", "name": "Seven", "city": "Blr", "lat": 1, "lng": 2},
    {"store_id": "S08", "name": "Eight", "city": "Pune", "lat": 3, "lng": 4}]
KEYWORDS = [{"keyword": "big", "monthly_searches": 9000}, {"keyword": "small", "monthly_searches": 100}]
ALIASES = {"S07": {"duplicate_of": "S03", "reason": "test"}}


def serp(seed, keyword, day, page, total, store):
    first = 8 * (page - 1)
    count = max(0, min(8, total - first))
    return {"store_id": store, "keyword": keyword, "day": day, "page": page, "total": total, "has_next": page * 8 < total,
            "results": [{"position": first + i + 1, "product_id": f"{seed}{keyword[:1]}{i}", "title": f"T{seed}{i}",
                         "brand": "Peakfuel" if i == 0 else "Other", "price": 50, "mrp": 60,
                         "in_stock": i != 3, "sponsored": first + i + 1 in (1, 5)} for i in range(count)]}


class BuildTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.db_path = self.dir / "q.db"
        self.aliases = self.dir / "aliases.json"
        self.aliases.write_text(json.dumps(ALIASES))
        self.ledger = Ledger(self.db_path)
        self.addCleanup(self.ledger.close)
        self.ledger.save_catalog("stores", json.dumps({"stores": STORES}))
        self.ledger.save_catalog("keywords", json.dumps({"keywords": KEYWORDS}))

    def put(self, store, keyword, day, page, total, seed=None, state=OK):
        body = json.dumps(serp(seed or store, keyword, day, page, total, store)) if state == OK else None
        self.ledger.save_fetch(1, (store, keyword, day, page), state, total if state == OK else None, body, 1, state, [])

    def fill_twins(self, days=ALL_DAYS):
        """S03 and S07 see the same thing; S01 sees something else."""
        for d in days:
            for page in (1, 2, 3):
                self.put("S03", "big", d, page, 20, seed="shared")
                self.put("S07", "big", d, page, 20, seed="shared")
                self.put("S01", "big", d, page, 20)

    def rows(self, sql):
        con = sqlite3.connect(self.db_path)
        try:
            return con.execute(sql).fetchall()
        finally:
            con.close()

    def test_coverage_says_what_was_and_was_not_measured(self):
        d1, d2 = ALL_DAYS[:2]
        self.put("S01", "big", d1, 1, 20)
        self.put("S01", "big", d1, 2, 20)
        self.put("S01", "big", d1, 3, None, state=UNAVAILABLE)
        self.put("S01", "small", d1, 1, 6)
        self.put("S01", "small", d2, 1, 0)
        build(self.db_path, self.aliases)
        cov = {(k, d): r for s, k, d, *r in self.rows("SELECT * FROM serp_coverage WHERE store_id='S01'")}
        # status, total, expected, ok, unavailable, failed, not_tried, items, through, truncated
        self.assertEqual(cov[("big", d1)], ["partial", 20, 3, 2, 1, 0, 0, 16, 16, 0])
        self.assertEqual(cov[("small", d1)], ["complete", 6, 1, 1, 0, 0, 0, 6, 6, 0])
        self.assertEqual(cov[("small", d2)], ["empty", 0, 0, 1, 0, 0, 0, 0, 0, 0])
        self.assertEqual(cov[("big", d2)][0], "not_measured")
        self.assertIsNone(cov[("big", d2)][1])  # unknown, not zero

    def test_duplicate_store_is_kept_raw_but_merged_in_the_views(self):
        self.fill_twins()
        report = build(self.db_path, self.aliases)
        self.assertEqual(report["merged_stores"], {"S07": "S03"})
        self.assertEqual(report["warnings"], [])
        raw = dict(self.rows("SELECT store_id, COUNT(*) FROM serp_items GROUP BY 1"))
        view = dict(self.rows("SELECT store_id, COUNT(*) FROM v_serp_items GROUP BY 1"))
        self.assertEqual(raw["S07"], raw["S03"])
        self.assertNotIn("S07", view)
        self.assertEqual(view["S03"], raw["S03"])
        self.assertNotIn("S07", {r[0] for r in self.rows("SELECT store_id FROM v_serp_coverage")})
        self.assertEqual(self.rows("SELECT merge_status, merged_into FROM stores WHERE store_id='S07'"), [("merged", "S03")])
        self.assertEqual(self.rows("SELECT COUNT(*) FROM v_stores"), [(3,)])

    def test_alias_that_the_data_contradicts_is_not_merged(self):
        self.fill_twins()
        self.put("S07", "big", ALL_DAYS[3], 2, 20, seed="different")
        report = build(self.db_path, self.aliases)
        self.assertEqual(report["merged_stores"], {})
        self.assertTrue(any("NOT merged" in w for w in report["warnings"]), report["warnings"])
        self.assertIn("S07", {r[0] for r in self.rows("SELECT store_id FROM v_serp_items")})
        self.assertEqual(self.rows("SELECT merge_status FROM stores WHERE store_id='S07'"), [("alias_mismatch",)])

    def test_alias_with_too_little_evidence_is_not_merged(self):
        for d in ALL_DAYS[:2]:
            self.put("S03", "big", d, 1, 20, seed="shared")
            self.put("S07", "big", d, 1, 20, seed="shared")
        report = build(self.db_path, self.aliases)
        self.assertEqual(report["merged_stores"], {})
        self.assertEqual(self.rows("SELECT merge_status FROM stores WHERE store_id='S07'"), [("alias_unverified",)])

    def test_undeclared_identical_stores_are_reported(self):
        self.fill_twins()
        self.aliases.write_text("{}")
        report = build(self.db_path, self.aliases)
        self.assertTrue(any("no alias is declared" in w for w in report["warnings"]), report["warnings"])
        self.assertEqual(report["merged_stores"], {})

    def test_stores_in_different_cities_are_never_compared(self):
        for d in ALL_DAYS:
            for page in (1, 2, 3):
                self.put("S03", "big", d, page, 20, seed="shared")
                self.put("S08", "big", d, page, 20, seed="shared")
        self.aliases.write_text("{}")
        self.assertEqual(build(self.db_path, self.aliases)["warnings"], [])

    def test_rebuild_is_repeatable_and_never_touches_the_raw_ledger(self):
        self.fill_twins(ALL_DAYS[:4])
        before = self.rows("SELECT * FROM fetches ORDER BY 1,2,3,4")
        build(self.db_path, self.aliases)
        first = self.rows("SELECT * FROM serp_items ORDER BY 1,2,3,4")
        build(self.db_path, self.aliases)
        self.assertEqual(self.rows("SELECT * FROM serp_items ORDER BY 1,2,3,4"), first)
        self.assertEqual(self.rows("SELECT * FROM fetches ORDER BY 1,2,3,4"), before)

    def test_flags_and_prices_are_stored_as_measured(self):
        self.put("S01", "small", ALL_DAYS[0], 1, 6)
        build(self.db_path, self.aliases)
        rows = self.rows("SELECT position, in_stock, sponsored FROM serp_items WHERE store_id='S01' ORDER BY position")
        self.assertEqual(rows, [(1, 1, 1), (2, 1, 0), (3, 1, 0), (4, 0, 0), (5, 1, 1), (6, 1, 0)])


if __name__ == "__main__":
    unittest.main()
