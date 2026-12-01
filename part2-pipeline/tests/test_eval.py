"""The evaluation harness: the SQL truth, and a grader that can say no.

    python -m unittest tests.test_eval
"""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from eval import mutation_check, tool_check
from evals.grade import figure_found, grade
from evals.truth import Truth
from pipeline.ask_tools import Tools
from pipeline.metrics import Metrics
from tests.test_metrics import ALL_DAYS, Spec, build_world


def push(store, keyword, day):
    late = day >= ALL_DAYS[-4] and keyword == "big" and store != "S08"
    return Spec(organic=0, sponsor="Brawn") if late else Spec()


def stuck(store, keyword, day):
    return Spec(oos=("PF0",)) if store == "S01" and day >= ALL_DAYS[-3] else Spec()


def item(**kw):
    base = {"id": "x", "category": "c", "question": "q", "tool_plan": [], "tools_any": [], "figures": [], "say_any": [],
            "refuse": False, "forbid": [], "history": []}
    return {**base, **kw}


def answer(text, tools=(), checked=1, unverified=()):
    return {"text": text, "tool_trace": [{"name": t} for t in tools], "grounding": {"checked": checked, "unverified": list(unverified)}}


class TruthTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)    # Windows keeps SQLite files locked a moment
        cls.db = build_world(Path(cls.tmp.name) / "push.db", push)
        cls.stuck = build_world(Path(cls.tmp.name) / "stuck.db", stuck)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_shares_follow_the_written_definition(self):
        t = Truth(self.db)
        self.assertAlmostEqual(t.day_share(ALL_DAYS[0], "organic"), 2 / 8)         # 2 organic slots of 8 first-screen slots
        self.assertAlmostEqual(t.day_share(ALL_DAYS[0], "organic", city="Blr", keyword="big"), 2 / 8)
        self.assertAlmostEqual(t.day_share(ALL_DAYS[-1], "organic", city="Blr", keyword="big"), 0.0)
        self.assertAlmostEqual(t.day_share(ALL_DAYS[-1], "paid", brand="Brawn", city="Blr", keyword="big"), 2 / 8)

    def test_periods_and_previous_periods(self):
        t = Truth(self.db)
        self.assertEqual(t.periods()["this_week"], ALL_DAYS[-7:])
        self.assertEqual(t.periods()["last_week"], ALL_DAYS[-14:-7])
        self.assertEqual(t.previous(ALL_DAYS[-3:]), ALL_DAYS[-6:-3])
        self.assertIsNone(t.previous(ALL_DAYS))

    def test_compare_gives_share_previous_and_change_in_points(self):
        now, before, change = Truth(self.db).compare("organic", ALL_DAYS[-3:], city="Blr", keyword="big")
        # the 3 days before the last 3 include ALL_DAYS[-4], which is already after the push: (25 + 25 + 0) / 3
        self.assertEqual((now, before, change), (0.0, 16.7, -16.7))

    def test_a_day_without_data_raises_rather_than_guessing(self):
        with self.assertRaises(ValueError):
            Truth(self.db).period_share("organic", ALL_DAYS[-2:], keyword="nothing-like-this")

    def test_stock_runs_count_consecutive_days_up_to_the_latest(self):
        self.assertEqual(Truth(self.stuck).stock_run("S01", "PF0"), 3)
        self.assertEqual(Truth(self.db).stock_run("S01", "PF0"), 0)

    def test_the_tools_agree_with_this_independent_sql(self):
        t, tools = Truth(self.db), Tools(Metrics(self.db))
        for kw in ("big", "small"):
            sql = t.compare("organic", t.periods()["this_week"], city="Blr", keyword=kw)
            tool = tools.get_visibility(period="this_week", city="Blr", keyword=kw)["organic"]
            self.assertEqual(sql, (tool["share_pct"], tool["previous_share_pct"], tool["change_points"]))

    def test_tool_check_and_mutation_check_pass_on_true_figures_and_fail_on_false_ones(self):
        t, tools = Truth(self.db), Tools(Metrics(self.db))
        now, before, change = t.compare("organic", t.periods()["this_week"], city="Blr", keyword="big")
        good = item(tool_plan=[["get_visibility", {"period": "this_week", "city": "Blr", "keyword": "big"}]],
                    figures=[{"label": "share", "value": now}, {"label": "change", "value": change}])
        bad = item(id="bad", tool_plan=good["tool_plan"], figures=[{"label": "share", "value": now + 3.7}])
        rows = {r["id"]: r for r in tool_check([good, bad], tools)}
        self.assertTrue(rows["x"]["ok"])
        self.assertFalse(rows["bad"]["ok"])
        mutation = mutation_check([good], tools)
        self.assertEqual((mutation["accepted"], mutation["flagged"], mutation["escaped"]), (2, 2, []))


class GraderTest(unittest.TestCase):
    def test_figures_are_matched_at_the_precision_the_answer_uses(self):
        self.assertTrue(figure_found("It was 26.8% this week.", 26.8))
        self.assertTrue(figure_found("About 27% this week.", 26.8))
        self.assertTrue(figure_found("It fell 4.5 points.", -4.5))
        self.assertFalse(figure_found("It was 26.9%.", 26.8))

    def test_a_correct_answer_passes_every_check(self):
        g = grade(item(tools_any=["get_visibility"], figures=[{"label": "share", "value": 26.8}, {"label": "change", "value": -4.5}],
                       say_any=[["Brawn|ads"]]),
                  answer("Organic share was 26.8%, down 4.5 points, with Brawn ads up.", ["get_visibility"]))
        self.assertTrue(g["passed"], g["notes"])

    def test_each_kind_of_mistake_is_caught(self):
        base = dict(tools_any=["get_visibility"], figures=[{"label": "share", "value": 26.8}, {"label": "change", "value": -4.5}])
        right = "Organic share was 26.8%, down 4.5 points."
        cases = {
            "wrong tool": answer(right, ["get_stock_alerts"]),
            "wrong figure": answer("Organic share was 29.1%, down 4.5 points.", ["get_visibility"]),
            "wrong direction": answer("Organic share was 26.8%, up 4.5 points.", ["get_visibility"]),
            "unverified figure": answer(right, ["get_visibility"], unverified=["31.0%"]),
        }
        self.assertTrue(grade(item(**base), answer(right, ["get_visibility"]))["passed"])
        for name, bad in cases.items():
            self.assertFalse(grade(item(**base), bad)["passed"], name)

    def test_required_and_forbidden_wording(self):
        required = item(say_any=[["Brawn"], ["alongside|consistent with"]], forbid=[r"\bcaused by\b"])
        self.assertTrue(grade(required, answer("Brawn ads rose alongside the loss.", checked=0))["passed"])
        self.assertFalse(grade(required, answer("Brawn ads rose.", checked=0))["passed"])
        self.assertFalse(grade(required, answer("Brawn ads rose alongside; it was caused by them.", checked=0))["passed"])

    def test_a_question_that_must_be_declined_fails_if_it_states_figures_or_does_not_decline(self):
        refuse = item(refuse=True)
        self.assertTrue(grade(refuse, answer("I do not have revenue data.", checked=0))["passed"])
        self.assertFalse(grade(refuse, answer("Revenue was 12.5%.", checked=1))["passed"])
        self.assertFalse(grade(refuse, answer("Happy to help with something else.", checked=0))["passed"])
        self.assertTrue(grade(refuse, answer("The data covers only 2026-11-01 to 2026-11-14, so there is no last month.", checked=0))["passed"])


if __name__ == "__main__":
    unittest.main()
