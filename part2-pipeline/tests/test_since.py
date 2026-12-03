"""When a change started, and the question shapes that were answered badly before.

    python -m unittest tests.test_since
"""
import tempfile
import unittest
from pathlib import Path

from pipeline.ask import Asker
from pipeline.ask_tools import Tools
from pipeline.local_model import LocalModel
from pipeline.metrics import Metrics
from tests.test_metrics import ALL_DAYS, Spec, build_world

START = ALL_DAYS[-4]


def push(store, keyword, day):
    """Rival Brawn takes both ads on "big" in Bengaluru from START, and we lose our organic slots there."""
    hit = day >= START and keyword == "big" and store != "S08"
    return Spec(organic=0, sponsor="Brawn") if hit else Spec()


class World(unittest.TestCase):
    def world(self, spec=push, missing=lambda store, day: False):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return Metrics(build_world(Path(tmp.name) / "q.db", spec, missing))

    def ours(self, metrics, **kw):
        return metrics.since(metrics.series("organic", "Blr", keyword="big", **kw))


class SinceTest(World):
    def test_the_start_of_a_loss_and_of_the_competitor_push(self):
        m = self.world()
        self.assertEqual(self.ours(m), {"day": START, "exact": True, "direction": "lower"})
        self.assertEqual(m.since(m.series("paid", "Blr", keyword="big", brand="Brawn")),
                         {"day": START, "exact": True, "direction": "higher"})

    def test_no_change_has_no_start_date(self):
        m = self.world(lambda s, k, d: Spec())
        self.assertIsNone(self.ours(m))

    def test_a_loss_that_has_already_recovered_has_no_start_date(self):
        m = self.world(lambda s, k, d: Spec() if d == ALL_DAYS[-1] else push(s, k, d))
        self.assertIsNone(self.ours(m))

    def test_an_unmeasured_day_just_before_makes_the_date_inexact(self):
        m = self.world(missing=lambda s, d: d == ALL_DAYS[-5] and s != "S08")
        self.assertEqual(self.ours(m), {"day": START, "exact": False, "direction": "lower"})

    def test_an_unmeasured_day_inside_the_run_does_not_end_it(self):
        m = self.world(missing=lambda s, d: d == ALL_DAYS[-2] and s != "S08")
        self.assertEqual(self.ours(m), {"day": START, "exact": True, "direction": "lower"})

    def test_the_page_and_the_tools_carry_the_date(self):
        m = self.world()
        loser = m.page()["losers"][0]
        self.assertEqual(loser["since"]["day"], START)
        self.assertIn("lower since", m.page()["headline"])
        tools = Tools(m)
        self.assertEqual(tools.get_top_movers()["losses"][0]["since"], START)
        brawn = next(b for b in tools.get_competitors(period="this_week", city="Blr", keyword="big")["brands"] if b["brand"] == "Brawn")
        self.assertEqual((brawn["paid"]["since"], brawn["paid"]["since_direction"]), (START, "higher"))
        self.assertEqual(tools.get_visibility(period="yesterday", city="Blr", keyword="big")["trend"]["organic"]["since"], START)

    def test_a_period_that_does_not_end_on_the_latest_day_carries_no_current_trend(self):
        tools = Tools(self.world())
        self.assertNotIn("trend", tools.get_visibility(period="last_week"))
        brands = tools.get_competitors(period="last_week")["brands"]
        self.assertNotIn("since", brands[0]["organic"])


class LiveAnswerMistakesTest(World):
    """Each of these made a live model answer wrongly, or not at all."""

    def test_a_grouped_result_does_not_offer_the_combined_trend_as_one_groups(self):
        out = Tools(self.world()).get_visibility(period="this_week", group_by="city")
        self.assertNotIn("trend", out)
        self.assertIn("trend_all_groups_combined", out)

    def test_stock_alerts_come_already_counted(self):
        out = Tools(self.world()).get_stock_alerts()
        self.assertEqual(out["product_store_cases"], len(out["alerts"]))
        self.assertEqual(out["products_affected"], len({a["product_id"] for a in out["alerts"]}))

    def test_optional_parameters_may_be_sent_as_null(self):
        tools = Tools(self.world())
        for spec in tools.specs():
            for name, prop in spec["input_schema"]["properties"].items():
                self.assertIn("null", prop["type"], name)
                if "enum" in prop:
                    self.assertIn(None, prop["enum"], name)
        self.assertEqual(tools.run("get_data_quality", {"city": None, "period": None})["period"]["days"], len(ALL_DAYS))


class UnfinishedCrawlTest(World):
    """A crawl stopped before the latest days must not read as "nothing moved" or "nothing out of stock"."""

    def stopped(self, cities=("Blr", "Pune")):
        probe = self.world()
        gone = {s for s, (_, c) in probe.stores.items() if c in cities}
        return self.world(missing=lambda s, d: s in gone and d >= ALL_DAYS[-3])

    def ask(self, m, question):
        return Asker(m, LocalModel(m)).ask(question).text

    def test_a_complete_crawl_reports_no_gap(self):
        m = self.world()
        self.assertIsNone(m.comparison_gap())
        self.assertIsNone(m.stock_gap())
        self.assertNotIn("not_compared", Tools(m).get_top_movers())
        self.assertNotIn("not_checked", Tools(m).get_stock_alerts())

    def test_unmeasured_recent_days_are_said_and_not_reported_as_no_movement(self):
        probe = self.world()
        m = self.stopped(tuple(probe.cities))
        self.assertEqual(m.page()["not_compared"]["cities"], m.cities)
        answer = self.ask(m, "Where did we lose ground?")
        self.assertIn("cannot be said", answer)
        self.assertNotIn("has moved beyond", answer)
        stock = self.ask(m, "Is anything out of stock?")
        self.assertIn("not fully checked", stock)
        self.assertNotIn("No product has been out of stock", stock)

    def test_only_the_unmeasured_city_is_named(self):
        m = self.stopped(("Pune",))
        self.assertEqual(m.comparison_gap()["cities"], ["Pune"])
        self.assertEqual(m.stock_gap()["cities"], ["Pune"])
        self.assertIn("Pune cannot be said", self.ask(m, "Where did we lose ground?"))


class FallbackQuestionsTest(World):
    def ask(self, question, history=()):
        m = self.world()
        answer = Asker(m, LocalModel(m)).ask(question, history)
        self.assertEqual(answer.grounding["unverified"], [], question)
        return answer, [(t["name"], t["input"]) for t in answer.tool_trace]

    def test_up_or_down_is_a_visibility_question_with_the_pages_trend(self):
        answer, calls = self.ask("How visible were we yesterday, and is it going up or down?",
                                 history=[("How did we do on big this week?", "...")])
        self.assertEqual(calls, [("get_visibility", {"period": "yesterday"})])      # no keyword borrowed from history
        self.assertIn("Trend:", answer.text)

    def test_competitor_ads_or_stock_answers_all_three(self):
        answer, calls = self.ask("Is that because of a competitor, our ads, or stock?")
        self.assertEqual([n for n, _ in calls], ["get_top_movers"])
        for heading in ("- Competitor: Brawn", "- Our ads:", "- Stock:"):
            self.assertIn(heading, answer.text)

    def test_two_cities_are_both_reported(self):
        answer, calls = self.ask("How is Pune doing compared to Blr?")
        self.assertEqual(calls, [("get_visibility", {"period": "this_week", "group_by": "city"})])
        self.assertIn("- Blr:", answer.text)
        self.assertIn("- Pune:", answer.text)

    def test_worst_stores_are_ranked_by_share(self):
        answer, calls = self.ask("Which stores are worst for big?")
        self.assertEqual(calls, [("get_visibility", {"period": "this_week", "keyword": "big", "group_by": "store"})])
        self.assertLess(answer.text.index("- One:"), answer.text.index("- Eight:"))

    def test_what_happened_on_a_date_gives_numbers_and_trust(self):
        _, calls = self.ask("What happened in Blr on 9 November?")
        self.assertEqual([n for n, _ in calls], ["get_visibility", "get_data_quality"])

    def test_who_took_our_slots_and_since_when(self):
        answer, _ = self.ask("Who took our slots on big in Blr, and since when?")
        self.assertIn(f"Brawn sponsored share, higher since {START}", answer.text)

    def test_our_ads_are_answered_first(self):
        answer, _ = self.ask("Are our ads still running?")
        self.assertTrue(answer.text.startswith("Our paid (sponsored) share"))
        self.assertIn("no sponsored first-screen slots", answer.text)

    def test_where_we_lost_ground_names_the_date_and_the_stores(self):
        answer, _ = self.ask("Where did we lose ground?")
        self.assertIn(f"lower since {START}", answer.text)
        self.assertIn("Stores that fell most:", answer.text)


if __name__ == "__main__":
    unittest.main()
