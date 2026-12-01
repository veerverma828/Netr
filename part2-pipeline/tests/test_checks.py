"""The checks: what each one catches, and that weighting and the two families work.

Builds a small clean world (3 canonical stores plus S07, a twin of S03, over 14 days),
breaks one thing at a time, and reads the verdicts back.

    python -m unittest tests.test_checks
"""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from pipeline.build import build
from pipeline.checks import run_checks
from pipeline.crawler import ALL_DAYS
from pipeline.ledger import OK, UNAVAILABLE, Ledger
from tests.test_build import ALIASES, KEYWORDS, STORES, serp

DAY = ALL_DAYS[8]            # the day we break things on
KEYWORD_TOTALS = {"big": 20, "small": 6}


class ChecksTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.db_path = self.dir / "q.db"
        self.aliases = self.dir / "aliases.json"
        self.aliases.write_text(json.dumps(ALIASES))

    def world(self, seed=lambda store, day: f"{store}{day}", skip=None, edit=None, zero=lambda store, keyword: False):
        """Fill the ledger. `skip` returns a state (or None for 'never fetched'); `edit` mutates a body."""
        ledger = Ledger(self.db_path)
        self.addCleanup(ledger.close)
        ledger.save_catalog("stores", json.dumps({"stores": STORES}))
        ledger.save_catalog("keywords", json.dumps({"keywords": KEYWORDS}))
        for store in ("S01", "S03", "S07", "S08"):
            twin = "S03" if store == "S07" else store
            for day in ALL_DAYS:
                for keyword, total in KEYWORD_TOTALS.items():
                    total = 0 if zero(store, keyword) else total
                    for page in range(1, (3 if total == 20 else 1) + 1):
                        state = skip(store, day, keyword, page) if skip else OK
                        if state is None:
                            continue
                        body = serp(seed(twin, day), keyword, day, page, total, store)
                        for r in body["results"]:  # the helper reuses ids across pages; real products are unique
                            r["product_id"] += f"-p{page}"
                        if edit:
                            edit(store, day, keyword, page, body)
                        ledger.save_fetch(1, (store, keyword, day, page), state, total if state == OK else None,
                                          json.dumps(body) if state == OK else None, 1, state, [])
        build(self.db_path, self.aliases)
        return run_checks(self.db_path)

    def trust(self):
        con = sqlite3.connect(self.db_path)
        try:
            return {(d, c, f): (v, s) for d, c, f, v, s in con.execute(
                "SELECT day, city, family, verdict, measured_share FROM trust")}
        finally:
            con.close()

    def query(self, sql):
        con = sqlite3.connect(self.db_path)
        try:
            return con.execute(sql).fetchall()
        finally:
            con.close()

    def verdicts_on(self, day, city="Blr"):
        t = self.trust()
        return t[(day, city, "first_screen")][0], t[(day, city, "depth")][0]

    def test_clean_data_is_trusted_everywhere(self):
        report = self.world()
        self.assertEqual(report["verdicts"], {"trusted": 4 * len(ALL_DAYS)})
        self.assertEqual(report["checks_failed"] + report["checks_warned"], [])

    def test_a_day_with_no_page_one_is_not_trusted_but_other_days_are(self):
        self.world(skip=lambda s, d, k, p: None if d == DAY and s in ("S01", "S03", "S07") else OK)
        self.assertEqual(self.verdicts_on(DAY), ("not_trusted", "not_trusted"))
        self.assertEqual(self.verdicts_on(DAY, "Pune"), ("trusted", "trusted"))
        self.assertEqual(self.verdicts_on(ALL_DAYS[7]), ("trusted", "trusted"))

    def test_missing_deeper_pages_spoil_depth_but_not_the_first_screen(self):
        self.world(skip=lambda s, d, k, p: UNAVAILABLE if (s, d, p > 1) == ("S01", DAY, True) and k == "big" else OK)
        self.assertEqual(self.verdicts_on(DAY), ("trusted", "not_trusted"))
        notes = [t for (t,) in self.query("SELECT text FROM measurement_notes WHERE kind='not_measured'")]
        self.assertEqual(len(notes), 1)
        self.assertIn("One", notes[0])                # the store's name
        self.assertIn("positions 1-8", notes[0])
        self.assertIn("not measured there, not absent", notes[0])

    def test_coverage_is_weighted_by_search_volume(self):
        # Losing the 100-search keyword in one store barely matters...
        self.world(skip=lambda s, d, k, p: None if (s, d, k) == ("S01", DAY, "small") else OK)
        verdict, share = self.trust()[(DAY, "Blr", "first_screen")]
        self.assertEqual(verdict, "trusted")
        self.assertAlmostEqual(share, 18100 / 18200)
        self.assertIn("3 of 4 searches", self.query(
            "SELECT detail FROM check_results WHERE check_name='page1_coverage' AND day='%s' AND city='Blr'" % DAY)[0][0])

    def test_losing_the_big_keyword_matters_a_lot(self):
        self.world(skip=lambda s, d, k, p: None if (s, d, k) == ("S01", DAY, "big") else OK)
        verdict, share = self.trust()[(DAY, "Blr", "first_screen")]
        self.assertEqual(verdict, "not_trusted")
        self.assertAlmostEqual(share, 9200 / 18200)

    def test_an_unusual_stock_day_is_a_caveat(self):
        def spike(store, day, keyword, page, body):
            if day == DAY and store in ("S01", "S03", "S07"):
                for i, r in enumerate(body["results"]):
                    r["in_stock"] = i % 2 == 1
        self.world(edit=spike)
        self.assertEqual(self.verdicts_on(DAY)[0], "caveat")
        self.assertEqual(self.verdicts_on(DAY, "Pune")[0], "trusted")
        self.assertIn("stock_rate_band", {r[0] for r in self.query("SELECT check_name FROM check_results")})

    def test_a_day_that_repeats_the_previous_day_is_not_trusted(self):
        self.world(seed=lambda store, day: f"{store}{ALL_DAYS[7] if day == DAY else day}")
        self.assertEqual(self.verdicts_on(DAY)[0], "not_trusted")
        self.assertIn("stale_day", {r[0] for r in self.query("SELECT check_name FROM check_results WHERE status='fail'")})

    def test_a_product_appearing_twice_in_one_search_fails_integrity(self):
        def clash(store, day, keyword, page, body):
            if (store, day, keyword, page) == ("S01", DAY, "small", 1):
                body["results"][1]["product_id"] = body["results"][0]["product_id"]
        self.world(edit=clash)
        self.assertEqual(self.verdicts_on(DAY), ("not_trusted", "not_trusted"))

    def test_a_hole_in_the_positions_fails_integrity(self):
        def hole(store, day, keyword, page, body):
            if (store, day, keyword, page) == ("S01", DAY, "small", 1):
                del body["results"][2]
        self.world(edit=hole)
        self.assertIn("position_gap", {r[0] for r in self.query("SELECT check_name FROM check_results WHERE status='fail'")})

    def test_a_broken_sponsored_pattern_is_a_caveat(self):
        def organic_first(store, day, keyword, page, body):
            if (store, day, keyword, page) == ("S01", DAY, "small", 1):
                body["results"][0]["sponsored"] = False
        self.world(edit=organic_first)
        self.assertEqual(self.verdicts_on(DAY)[0], "caveat")

    def test_a_contradicted_store_merge_is_a_caveat_everywhere(self):
        self.world(edit=lambda s, d, k, p, body: body["results"][0].update(price=40)
                   if (s, d, k, p) == ("S07", DAY, "big", 2) else None)
        self.assertEqual(self.verdicts_on(ALL_DAYS[0])[0], "caveat")
        self.assertIn("NOT merged", self.query("SELECT detail FROM check_results WHERE check_name='build_warning'")[0][0])

    def test_a_real_zero_is_explained_as_a_zero_and_counts_as_measured(self):
        report = self.world(zero=lambda store, keyword: store == "S08" and keyword == "small")
        self.assertEqual(report["verdicts"], {"trusted": 4 * len(ALL_DAYS)})
        notes = self.query("SELECT city, text FROM measurement_notes WHERE kind='legit_zero'")
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes[0][0], "Pune")
        self.assertIn("real zero, not a gap", notes[0][1])
        self.assertEqual(self.query("SELECT DISTINCT status FROM v_serp_coverage WHERE store_id='S08' AND keyword='small'"),
                         [("empty",)])

    def test_clean_data_has_no_zero_or_gap_notes(self):
        self.world()
        self.assertEqual(self.query("SELECT COUNT(*) FROM measurement_notes WHERE kind IN ('legit_zero', 'not_measured')"),
                         [(0,)])

    def test_rebuilding_removes_verdicts_that_describe_older_data(self):
        self.world()
        self.assertGreater(self.query("SELECT COUNT(*) FROM trust")[0][0], 0)
        build(self.db_path, self.aliases)
        left = self.query("SELECT name FROM sqlite_master WHERE name IN ('trust', 'check_results', 'measurement_notes')")
        self.assertEqual(left, [])

    def test_limits_are_computed_from_the_data(self):
        self.world()
        text = " ".join(t for (t,) in self.query("SELECT text FROM measurement_notes WHERE kind='limit'"))
        self.assertIn("positions 1, 5", text)
        self.assertIn("at most 3 pages", text)


if __name__ == "__main__":
    unittest.main()
