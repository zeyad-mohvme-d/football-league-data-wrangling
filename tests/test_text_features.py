"""Tests for the text and pattern features (run: python -m unittest discover -s tests -v)."""
import unittest

import pandas as pd

from src.stage2_dates import parse_dates_for_season, to_utc
from src.stage3_transformation import grid_to_matches, result_from_goals
from src.text_features import (classify_grid_cell, form_string, is_arabic, normalize_arabic,
                               normalize_team_name, parse_score, season_code_to_label, similarity,
                               split_alternate_names, strip_footnotes, wiki_title_to_label)


class TestScores(unittest.TestCase):
    def test_en_dash_score(self):
        self.assertEqual(parse_score("4–0"), (4, 0, ""))

    def test_hyphen_and_spaces(self):
        self.assertEqual(parse_score(" 2 - 3 "), (2, 3, ""))

    def test_footnote_kept_as_note(self):
        self.assertEqual(parse_score("3–0[a]"), (3, 0, "a"))

    def test_non_scores(self):
        for cell in ["—", "", None, "TBD", "a–b"]:
            self.assertIsNone(parse_score(cell))

    def test_cell_classification(self):
        self.assertEqual(classify_grid_cell("1–1"), "score")
        self.assertEqual(classify_grid_cell("—"), "diagonal")
        self.assertEqual(classify_grid_cell(""), "empty")
        self.assertEqual(classify_grid_cell("postponed"), "unparsed")

    def test_result_letter(self):
        self.assertEqual(result_from_goals(2, 1), "H")
        self.assertEqual(result_from_goals(0, 0), "D")
        self.assertEqual(result_from_goals(1, 3), "A")


class TestGridReshape(unittest.TestCase):
    def test_diagonal_and_empty_cells_rejected(self):
        cells = pd.DataFrame({
            "season": ["2023-24"] * 4, "stage": ["regular_season"] * 4, "grid_no": [1] * 4,
            "grid_row": [1, 1, 2, 2], "grid_col": [1, 2, 1, 2],
            "home_team_raw": ["A", "A", "B", "B"], "away_team_raw": ["A", "B", "A", "B"],
            "cell_raw": ["—", "2–1", "", "—"], "cell_type": ["diagonal", "score", "empty", "diagonal"],
            "source_file": ["x.html"] * 4})
        matches, rejected = grid_to_matches(cells)
        self.assertEqual(len(matches), 1)
        self.assertEqual(len(rejected), 3)
        self.assertEqual(len(matches) + len(rejected), len(cells))  # reconciliation
        row = matches.iloc[0]
        self.assertEqual((row.home_team_raw, row.away_team_raw, row.home_goals, row.away_goals), ("A", "B", 2, 1))


class TestNames(unittest.TestCase):
    def test_abbreviations(self):
        self.assertEqual(normalize_team_name("Man United"), "manchester united")
        self.assertEqual(normalize_team_name("Nott'm Forest"), "nottingham forest")

    def test_stopwords_and_punctuation(self):
        self.assertEqual(normalize_team_name("Tala'ea El Gaish"), "talaea gaish")
        self.assertEqual(normalize_team_name("Al-Mokawloon al-Arab"), normalize_team_name("Al Mokawloon Al Arab"))
        self.assertEqual(normalize_team_name("Aswan SC"), "aswan")

    def test_similarity_bands(self):
        self.assertEqual(similarity("Man City", "Manchester City"), 1.0)
        self.assertGreaterEqual(similarity("West Brom", "West Bromwich Albion"), 0.90)   # auto-accept
        self.assertEqual(similarity("Hull", "Hull City"), 0.85)                         # review band
        self.assertGreaterEqual(similarity("National Bank", "National Bank of Egypt"), 0.90)
        self.assertLess(similarity("Wolves", "Wolverhampton Wanderers"), 0.75)          # needs manual match
        self.assertLess(similarity("Tottenham", "Nottingham Forest"), 0.75)

    def test_footnotes(self):
        self.assertEqual(strip_footnotes("Zamalek[a]"), "Zamalek")
        self.assertEqual(strip_footnotes("Al Ahly[1] †"), "Al Ahly")


class TestArabic(unittest.TestCase):
    def test_detect(self):
        self.assertTrue(is_arabic("النادي الأهلي"))
        self.assertFalse(is_arabic("Al Ahly"))
        self.assertFalse(is_arabic(None))

    def test_normalize(self):
        # alef with hamza -> alef, taa marbuta -> haa, diacritics and tatweel removed
        self.assertEqual(normalize_arabic("أَهْلـي"), "اهلي")
        self.assertEqual(normalize_arabic("الزمالك ة"), "الزمالك ه")
        self.assertEqual(normalize_arabic("مصرى"), "مصري")
        self.assertEqual(normalize_arabic("الاهلي‎"), "الاهلي")  # invisible LTR mark removed

    def test_split_alternates(self):
        self.assertEqual(split_alternate_names("Arsenal FC, AFC, نادي أرسنال"), ["Arsenal FC", "AFC", "نادي أرسنال"])
        self.assertEqual(split_alternate_names(None), [])


class TestSeasonsAndForm(unittest.TestCase):
    def test_season_labels(self):
        self.assertEqual(season_code_to_label("1617"), "2016-17")
        self.assertEqual(wiki_title_to_label("2023–24"), "2023-24")

    def test_form(self):
        self.assertEqual(form_string(list("WWDLWWL"), 5), "DLWWL")


class TestDates(unittest.TestCase):
    def test_two_digit_year_explicit_format(self):
        d = parse_dates_for_season(pd.Series(["13/08/16"]), "%d/%m/%y")
        self.assertEqual(d.iloc[0], pd.Timestamp("2016-08-13"))

    def test_day_first_not_month_first(self):
        d = parse_dates_for_season(pd.Series(["05/08/2022"]), "%d/%m/%Y")
        self.assertEqual(d.iloc[0].month, 8)  # 5 August, not 8 May

    def test_wrong_format_gives_nat(self):
        d = parse_dates_for_season(pd.Series(["2022-08-05"]), "%d/%m/%Y")
        self.assertTrue(pd.isna(d.iloc[0]))

    def test_bst_and_gmt_to_utc(self):
        dates = pd.Series(pd.to_datetime(["2023-08-12", "2023-12-26"]))
        utc, known = to_utc(dates, pd.Series(["15:00", "15:00"]), "Europe/London")
        self.assertEqual(utc.iloc[0].strftime("%H:%M"), "14:00")  # summer time: UTC = local - 1 h
        self.assertEqual(utc.iloc[1].strftime("%H:%M"), "15:00")  # winter: UTC = local
        self.assertTrue(known.all())

    def test_missing_time_has_no_utc(self):
        utc, known = to_utc(pd.Series(pd.to_datetime(["2016-08-13"])), pd.Series([None]), "Europe/London")
        self.assertFalse(known.iloc[0])
        self.assertTrue(pd.isna(utc.iloc[0]))


if __name__ == "__main__":
    unittest.main()
