# -*- coding: utf-8 -*-
"""Regression tests for the Android service statistics API."""
import datetime
import os
import tempfile
import unittest

import lottery_v33_3 as engine
import service


class StatisticsServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        service.initialize(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()
        service._DATA_DIR = None

    def _rows(self, count, end_date=None):
        end = end_date or datetime.date(2026, 12, 29)
        start = end - datetime.timedelta(days=count - 1)
        rows = []
        for i in range(count):
            day = start + datetime.timedelta(days=i)
            special = (i * 17) % 49 + 1
            main = [n for n in range(1, 50) if n != special][:6]
            rows.append({
                "issue": day.year * 1000 + day.timetuple().tm_yday,
                "date": day.strftime("%Y-%m-%d"),
                "main": main,
                "special": special,
            })
        return rows

    def test_2478_record_frequency_totals_and_expected_count(self):
        rows = self._rows(2478)
        engine.save_history(rows)
        result = service.get_statistics()

        self.assertEqual(result["records"], 2478)
        all_counts = {n: 0 for n in range(1, 50)}
        for row in rows:
            all_counts[row["special"]] += 1
        self.assertEqual(sum(all_counts.values()), 2478)
        self.assertAlmostEqual(result["expected_count_per_number"], 2478 / 49, places=2)

        # The returned TOP/BOTTOM slices must be sorted from the same 49-number
        # frequency population, with deterministic number-order tie breaking.
        top = result["frequency_top12"]
        bottom = result["frequency_bottom12"]
        expected_top = sorted(range(1, 50), key=lambda n: (-all_counts[n], n))[:12]
        expected_bottom = sorted(range(1, 50), key=lambda n: (all_counts[n], n))[:12]
        self.assertEqual([x["number"] for x in top], expected_top)
        self.assertEqual([x["number"] for x in bottom], expected_bottom)
        for item in top + bottom:
            self.assertEqual(item["count"], all_counts[item["number"]])
            self.assertAlmostEqual(item["percent"], item["count"] / 2478 * 100, places=2)
            self.assertAlmostEqual(item["expected_count"], 2478 / 49, places=2)

    def test_current_omission_is_counted_backwards_from_latest_special(self):
        # Include every number once, then append 1, 2, 3. The API returns only
        # the 12 largest gaps, so recently drawn numbers need not appear.
        rows = self._rows(52)
        specials = list(range(1, 50)) + [1, 2, 3]
        for row, special in zip(rows, specials):
            row["special"] = special
            row["main"] = [n for n in range(1, 50) if n != special][:6]
        engine.save_history(rows)

        result = service.get_statistics()
        gaps = {x["number"]: x["gap"] for x in result["omission_top12"]}
        self.assertEqual(gaps[49], 48)
        self.assertEqual(gaps[48], 47)
        self.assertNotIn(3, gaps)
        self.assertEqual(len(result["omission_top12"]), 12)
        self.assertEqual(
            result["omission_top12"],
            sorted(result["omission_top12"],
                   key=lambda x: (-x["gap"], x["number"]))
        )

    def test_empty_history_returns_zeroed_statistics(self):
        engine.save_history([])
        result = service.get_statistics()
        self.assertEqual(result["records"], 0)
        self.assertEqual(result["expected_count_per_number"], 0)
        self.assertEqual(len(result["frequency_top12"]), 12)
        self.assertEqual(len(result["frequency_bottom12"]), 12)
        self.assertEqual(result["random_12_pick_reference_percent"], 24.49)

    def test_statistics_exclude_main_numbers(self):
        rows = self._rows(20)
        # Make every special equal to 1 while keeping the six main numbers varied.
        for i, row in enumerate(rows):
            row["special"] = 1
            row["main"] = [n for n in range(2, 8)]
        engine.save_history(rows)

        result = service.get_statistics()
        counts = {x["number"]: x["count"]
                  for x in result["frequency_top12"] + result["frequency_bottom12"]}
        self.assertEqual(result["records"], 20)
        self.assertEqual(counts[1], 20)
        self.assertEqual(sum(x["count"] for x in result["frequency_top12"]), 20)


if __name__ == "__main__":
    unittest.main(verbosity=2)
