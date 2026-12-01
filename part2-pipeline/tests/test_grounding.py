"""The answer checker: figures must come from tool results.

    python -m unittest tests.test_grounding
"""
import unittest

from pipeline.grounding import check, collect, numbers_in

RESULT = {"period": {"start": "2026-11-08", "end": "2026-11-14", "days": 7},
          "organic": {"share_pct": 24.5, "previous_share_pct": 27.9, "change_points": -3.4},
          "monthly_searches": 92000,
          "drivers": [{"evidence": "Brawn sponsored slots rose from 0.4 to 2.0 per store per day"}]}


class GroundingTest(unittest.TestCase):
    def verdict(self, text, *results):
        return check(text, results or [RESULT])

    def test_figures_copied_from_the_result_pass(self):
        out = self.verdict("Organic share was 24.5%, down 3.4 points from 27.9%. Protein bar gets 92,000 searches a month.")
        self.assertEqual(out["unverified"], [])
        self.assertEqual(out["checked"], 4)

    def test_a_figure_that_is_not_in_any_result_is_reported(self):
        out = self.verdict("Organic share was 24.5%, down 5.1 points.")
        self.assertEqual(out["unverified"], ["5.1 points"])

    def test_the_minus_sign_and_wording_do_not_matter(self):
        self.assertEqual(self.verdict("It fell 3.4 pts.")["unverified"], [])
        self.assertEqual(self.verdict("Change of -3.4 points.")["unverified"], [])

    def test_rounding_to_fewer_decimals_is_accepted_but_not_to_other_values(self):
        self.assertEqual(self.verdict("About 25% organic share; roughly 3 points lower.")["unverified"], [])
        self.assertEqual(self.verdict("About 26% organic share.")["unverified"], ["26%"])

    def test_half_rounds_up_like_a_person_would(self):
        self.assertEqual(check("It was 25%.", [{"share_pct": 24.5}])["unverified"], [])

    def test_numbers_inside_evidence_text_count_as_source(self):
        self.assertEqual(self.verdict("Brawn went from 0.4 to 2.0 sponsored slots a day.")["unverified"], [])

    def test_dates_ids_years_and_small_plain_numbers_are_ignored(self):
        text = "On 14 Nov 2026 (2026-11-14), store S04 and product P001: 7 days, top 8, positions 1-8, 3 stores."
        out = self.verdict(text)
        self.assertEqual((out["checked"], out["unverified"]), (0, []))

    def test_a_wrong_small_figure_with_a_unit_is_still_caught(self):
        self.assertEqual(self.verdict("Down 9 points.")["unverified"], ["9 points"])

    def test_large_whole_numbers_are_checked(self):
        self.assertEqual(self.verdict("About 71,000 searches.")["unverified"], ["71,000"])

    def test_an_answer_with_no_tool_results_has_nothing_to_stand_on(self):
        out = check("Share was 24.5%.", [])
        self.assertEqual(out["unverified"], ["24.5%"])

    def test_numbers_from_several_results_pool_together(self):
        out = check("24.5% and 12.3%.", [RESULT, {"x": {"y": 12.3}}])
        self.assertEqual(out["unverified"], [])

    def test_a_wrong_direction_is_caught_even_though_the_size_matches(self):
        self.assertEqual(self.verdict("Organic share is up 3.4 points.")["unverified"],
                         ["up 3.4 points (the data shows the opposite direction)"])
        self.assertEqual(self.verdict("Organic share fell 3.4 points.")["unverified"], [])
        self.assertEqual(self.verdict("It dropped by 3.4 pts, down from 27.9%.")["unverified"], [])
        self.assertEqual(self.verdict("A gain of 3.4 points.")["unverified"], [])  # no direction phrase to test

    def test_direction_is_only_judged_against_values_that_are_changes(self):
        self.assertEqual(self.verdict("It is down 24.5%.")["unverified"], [])      # 24.5 is a share, not a change

    def test_a_rise_is_accepted_when_the_change_is_positive(self):
        data = {"organic": {"change_points": 2.0}}
        self.assertEqual(check("Share rose 2.0 points.", [data])["unverified"], [])
        self.assertEqual(len(check("Share fell 2.0 points.", [data])["unverified"]), 1)

    def test_collect_ignores_booleans_and_none(self):
        self.assertEqual(collect({"a": True, "b": None, "c": 2.5}), {2.5})

    def test_numbers_in_reads_ranges_without_inventing_negatives(self):
        self.assertEqual([n[1] for n in numbers_in("positions 1-8 and 27–31%")], [1.0, 8.0, 27.0, 31.0])


if __name__ == "__main__":
    unittest.main()
