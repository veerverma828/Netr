"""The numbers behind the page, on a small world where each story is planted on purpose.

World: Bengaluru stores S01 and S02, Pune store S08, keywords "big" (9,000 searches) and
"small" (100), 14 days. Every search has exactly 8 results, so the first screen is the whole page.

    python -m unittest tests.test_metrics
"""
import json
import tempfile
import unittest
from pathlib import Path

from pipeline.build import build
from pipeline.checks import run_checks
from pipeline.crawler import ALL_DAYS
from pipeline.ledger import OK, Ledger
from pipeline.metrics import Metrics

STORES = [{"store_id": "S01", "name": "One", "city": "Blr", "lat": 0, "lng": 0},
          {"store_id": "S02", "name": "Two", "city": "Blr", "lat": 0, "lng": 0},
          {"store_id": "S08", "name": "Eight", "city": "Pune", "lat": 0, "lng": 0}]
KEYWORDS = [{"keyword": "big", "monthly_searches": 9000}, {"keyword": "small", "monthly_searches": 100}]
LAST = ALL_DAYS[-1]


class Spec(dict):
    """What one search looks like. Defaults: Peakfuel holds 2 organic slots, Rival owns both ads."""
    def __missing__(self, key):
        return {"organic": 2, "sponsor": "Rival", "pf_paid": False, "oos": ()}[key]


def serp(store, keyword, day, spec):
    organic = [("Peakfuel", f"PF{i}") for i in range(spec["organic"])]
    # Other brands rotate through 40 names, so no single competitor stands out when we lose slots.
    organic += [(f"Other{(i * 7 + int(day[-2:]) * 3 + len(store) + len(keyword)) % 40}", f"OT-{store}-{keyword}-{day}-{i}")
                for i in range(len(organic), 6)]
    results, rest = [], iter(organic)
    for position in range(1, 9):
        if position in (1, 5):
            brand = "Peakfuel" if spec["pf_paid"] and position == 1 else spec["sponsor"]
            product, sponsored = f"AD-{brand}-{position}", True
        else:
            brand, product = next(rest)
            sponsored = False
        results.append({"position": position, "product_id": product, "title": f"title {product}", "brand": brand,
                        "price": 50, "mrp": 60, "in_stock": product not in spec["oos"], "sponsored": sponsored})
    return {"store_id": store, "keyword": keyword, "day": day, "page": 1, "total": 8, "has_next": False, "results": results}


def build_world(db_path, spec=lambda store, kw, day: Spec(), missing=lambda store, day: False):
    """Write the synthetic world into a ledger, then build and check it. Returns the database path."""
    ledger = Ledger(db_path)
    try:
        ledger.save_catalog("stores", json.dumps({"stores": STORES}))
        ledger.save_catalog("keywords", json.dumps({"keywords": KEYWORDS}))
        for s in STORES:
            for day in ALL_DAYS:
                if missing(s["store_id"], day):
                    continue
                for k in KEYWORDS:
                    body = serp(s["store_id"], k["keyword"], day, spec(s["store_id"], k["keyword"], day))
                    ledger.save_fetch(1, (s["store_id"], k["keyword"], day, 1), OK, 8, json.dumps(body), 1, OK, [])
    finally:
        ledger.close()
    aliases = Path(db_path).with_name("aliases.json")
    aliases.write_text("{}")
    build(db_path, aliases)
    run_checks(db_path)
    return db_path


class MetricsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.db_path = self.dir / "q.db"

    def world(self, spec=lambda store, kw, day: Spec(), missing=lambda store, day: False):
        build_world(self.db_path, spec, missing)
        return Metrics(self.db_path)

    # ----------------------------------------------------------- formulas
    def test_share_is_slots_over_slots_split_into_organic_and_paid(self):
        m = self.world(lambda s, k, d: Spec(organic=3, pf_paid=True))
        self.assertAlmostEqual(m.share(LAST, "organic"), 3 / 8)
        self.assertAlmostEqual(m.share(LAST, "paid"), 1 / 8)

    def test_keywords_are_weighted_by_search_volume(self):
        m = self.world(lambda s, k, d: Spec(organic=4 if k == "big" else 0))
        self.assertAlmostEqual(m.share(LAST, "organic", "Blr"), 9000 * (4 / 8) / 9100)
        self.assertAlmostEqual(m.share(LAST, "organic", "Blr", keyword="small"), 0.0)

    def test_windows_are_three_days_and_seven_days_with_one_day_between(self):
        recent, baseline = self.world().window_days()
        self.assertEqual(recent, ALL_DAYS[-3:])
        self.assertEqual(baseline, ALL_DAYS[-11:-4])
        self.assertNotIn(ALL_DAYS[-4], baseline)

    # ------------------------------------------------------- trust gating
    def test_an_untrusted_day_is_a_gap_not_a_zero(self):
        m = self.world(missing=lambda s, d: d == ALL_DAYS[5] and s in ("S01", "S02"))
        self.assertIsNone(m.share(ALL_DAYS[5], "organic", "Blr"))
        self.assertIsNotNone(m.share(ALL_DAYS[5], "organic", "Pune"))
        self.assertIsNone(m.share(ALL_DAYS[5], "organic"))            # all stores needs every city
        series = {p["day"]: p["value"] for p in m.series("organic", "Blr")}
        self.assertIsNone(series[ALL_DAYS[5]])
        self.assertEqual(sum(v is None for v in series.values()), 1)

    def test_too_few_trusted_days_gives_no_change_rather_than_a_guess(self):
        m = self.world(missing=lambda s, d: d in ALL_DAYS[-3:])
        self.assertEqual(m.change(m.series("organic", "Blr"))[2], None)

    # ------------------------------------------------------- the stories
    def push(self, spec_before=2, spec_after=0):
        """Rival ads take over in Bengaluru 'big' for the last 4 days and our organic slots fall."""
        def spec(s, k, d):
            if k == "big" and s in ("S01", "S02") and d >= ALL_DAYS[-4]:
                return Spec(organic=spec_after, sponsor="Brawn")
            return Spec(organic=spec_before)
        return self.world(spec)

    def test_a_competitor_ad_push_is_found_and_named(self):
        page = self.push().page()
        self.assertEqual([(l["city"], l["keyword"]) for l in page["losers"]], [("Blr", "big")])
        loss = page["losers"][0]
        self.assertEqual(loss["primary"], "competitor_ads")
        self.assertIn("Brawn", loss["causes"][0]["evidence"])
        self.assertAlmostEqual(loss["delta"], -2 / 8)
        self.assertIn("Brawn", page["headline"])
        self.assertIn("big in Blr", page["headline"])

    def test_the_contribution_is_scaled_to_the_whole_brand(self):
        loss = self.push().page()["losers"][0]
        total = 3 * (9000 + 100)
        self.assertAlmostEqual(loss["contribution"], (-2 / 8) * (2 * 9000) / total)

    def test_a_change_inside_normal_variation_is_not_reported(self):
        def wobble(s, k, d):
            return Spec(organic=3 if int(d[-2:]) % 2 else 2)     # moves every day
        page = self.world(wobble).page()
        self.assertEqual(page["losers"], [])
        self.assertEqual(page["gainers"], [])

    def test_our_own_ad_cut_is_named_as_the_cause(self):
        def spec(s, k, d):
            return Spec(organic=2, pf_paid=not (k == "big" and s != "S08" and d >= ALL_DAYS[-4]))
        loss = self.world(spec).page()["losers"]
        self.assertEqual(loss, [])           # organic did not move, so there is no organic loss to explain

    def test_unexplained_loss_says_so(self):
        def spec(s, k, d):
            return Spec(organic=0 if k == "big" and s != "S08" and d >= ALL_DAYS[-4] else 2)  # same sponsors, fewer slots
        loss = self.world(spec).page()["losers"][0]
        self.assertEqual(loss["primary"], "unclear")
        self.assertIn("no clear driver", self.world(spec).page()["headline"])

    # ----------------------------------------------------------- stock
    def stock_world(self, oos_days, stores=("S01",), listings=1):
        def spec(s, k, d):
            out = ("PF0",) if s in stores and d in oos_days and (k == "big" or listings == 1) else ()
            return Spec(oos=out)
        return self.world(spec)

    def test_three_days_out_of_stock_is_an_alert_with_its_start_date(self):
        alerts = self.stock_world(ALL_DAYS[-3:]).stock_alerts()
        self.assertEqual([(a["store_id"], a["product_id"], a["days"], a["since"], a["severity"]) for a in alerts],
                         [("S01", "PF0", 3, ALL_DAYS[-3], "act")])

    def test_two_days_is_only_a_watch_and_one_day_is_ignored(self):
        self.assertEqual(self.stock_world(ALL_DAYS[-2:]).stock_alerts()[0]["severity"], "watch")
        self.assertEqual(self.stock_world(ALL_DAYS[-1:]).stock_alerts(), [])

    def test_a_run_that_ended_before_the_latest_day_is_not_current(self):
        self.assertEqual(self.stock_world(ALL_DAYS[-6:-2]).stock_alerts(), [])

    def test_one_in_stock_listing_means_the_product_is_not_out_of_stock(self):
        # PF0 is listed in two searches; only one is out of stock.
        self.assertEqual(self.stock_world(ALL_DAYS[-4:], listings=2).stock_alerts(), [])

    def test_stock_trouble_in_stores_that_lost_more_is_called_material(self):
        def spec(s, k, d):
            late = d >= ALL_DAYS[-4]
            if s == "S01" and late:
                return Spec(organic=1 if k == "big" else 2, oos=("PF0",))   # out of stock everywhere; one slot lost on "big"
            if k == "big" and s == "S02" and late:
                return Spec(organic=2)
            return Spec()
        loss = self.world(spec).page()["losers"][0]
        stock = next(c for c in loss["causes"] if c["kind"] == "stock")
        self.assertTrue(stock["material"])
        self.assertEqual(loss["primary"], "stock")

    def test_a_page_has_every_section_and_json_safe_numbers(self):
        page = self.push().page()
        json.dumps(page)                      # must serialise as is
        for key in ("headline", "visibility", "losers", "gainers", "stock", "trust", "notes"):
            self.assertIn(key, page)
        self.assertEqual(set(page["visibility"]), {"All stores", "Blr", "Pune"})
        self.assertEqual(page["trust"]["status"], "trusted")


if __name__ == "__main__":
    unittest.main()
