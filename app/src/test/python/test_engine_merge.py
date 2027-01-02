import os, tempfile, time, unittest
from datetime import date, timedelta
import lottery_v33_3 as e

class MergeTests(unittest.TestCase):
    def test_new_year_boundaries_and_input_types(self):
        self.assertEqual("马", e.zodiac_for_number(1, "2015-01-01"))
        self.assertEqual("马", e.zodiac_for_number(1, "2015-02-18"))
        self.assertEqual("羊", e.zodiac_for_number(1, "2015-02-19"))
        for year in range(2031, 2036):
            m, d = e.CNY[year]
            new_year_day = date(year, m, d)
            for offset, zodiac_year in ((-1, year - 1), (0, year), (1, year)):
                day = (new_year_day + timedelta(days=offset)).isoformat()
                expected = e.ZODIAC_ORDER[
                    (e.ZODIAC_ORDER.index(e.BASE_NUMBER_ZODIAC[1]) + zodiac_year - 2026) % 12
                ]
                self.assertEqual(expected, e.zodiac_for_number(1, day), day)
        for bad in (True, False, 0, 50, 1.9, "7", None):
            self.assertRaises(ValueError, e.zodiac_for_number, bad, "2026-03-01")
        self.assertRaises(ValueError, e.zodiac_for_number, 1, "2036-03-01")

    def test_boolean_numbers_are_rejected_before_integer_coercion(self):
        base = {"issue": 2026001, "date": "2026-03-01",
                "main": [1, 2, 3, 4, 5, 6], "special": 7}
        self.assertIsNone(e.normalize_record(dict(base, special=True)))
        self.assertIsNone(e.normalize_record(dict(base, main=[True, 2, 3, 4, 5, 6])))
        self.assertIsNone(e.normalize_record(dict(base, special=7.5)))
        self.assertIsNone(e.normalize_record(dict(base, main=[1, 2, 3, 4, 5.5, 6])))
        # Legacy JSON may encode mathematically integral values as 7.0.
        normalized_legacy = e.normalize_record(dict(
            base, special=7.0, main=[1.0, 2.0, 3.0, 4.0, 5.0, 6.0]))
        self.assertIsNotNone(normalized_legacy)
        self.assertEqual(normalized_legacy["special"], 7)
        self.assertEqual(normalized_legacy["main"], [1, 2, 3, 4, 5, 6])
        with self.assertRaises(ValueError):
            e.validate_record(dict(base, special=7.5))
        with self.assertRaises(ValueError):
            e.validate_record(dict(base, main=[1, 2, 3, 4, 5.5, 6]))
        with self.assertRaises(ValueError):
            e.validate_record(dict(base, special=True))
        with self.assertRaises(ValueError):
            e.validate_record(dict(base, main=[True, 2, 3, 4, 5, 6])) 
        with self.assertRaises(ValueError):
            e.verify_blind_test(2026002, True)
        with self.assertRaises(ValueError):
            e.correct_draw([base], 2026001, True, "invalid bool test")

    def test_top6_zodiac_helper(self):
        scores = {n: float(50 - n) for n in range(1, 50)}
        result = e._v3_top6_zodiac_hit(scores, 1, "2027-02-06")
        self.assertIn(result, (0, 1))

    def test_2744_record_statistical_performance(self):
        rows = []
        for i in range(2744):
            special = (i % 49) + 1
            main = [((special + j + 1) % 49) + 1 for j in range(6)]
            rows.append({"issue": 2023001 + i, "date": "2026-01-01",
                         "main": main, "special": special})
        started = time.perf_counter()
        scores = (e.bayes_scores(rows), e.recent_scores(rows), e.markov_scores(rows))
        elapsed = time.perf_counter() - started
        for score in scores:
            self.assertEqual(49, len(score))
            self.assertAlmostEqual(1.0, sum(score.values()), places=6)
        self.assertLess(elapsed, 30.0, "2744期统计评分超过30秒")
        print("PERF_2744_STAT_SECONDS=%.6f" % elapsed)

    def test_next_issue_2026365(self):
        rows = [{"issue": 2026365, "date": "2026-12-31 21:30:00"}]
        self.assertEqual(2027001, e.next_issue_id(rows))

    def test_correction_not_counted(self):
        kinds = ("pred", "result", "correction", "missed", "correction")
        self.assertEqual(2, e.blind_sample_count([{"type": k} for k in kinds]))

    def test_all_paths_follow_set_dir(self):
        saved = {k: v for k, v in vars(e).items() if k.endswith(("_FILE", "_DIR")) or k == "LEDGER"}
        try:
            with tempfile.TemporaryDirectory() as d:
                e.set_dir(d)
                for name in saved:
                    path = getattr(e, name)
                    self.assertTrue(path == d or path.startswith(d + os.sep), name)
        finally:
            vars(e).update(saved)

    def test_remote_audit_is_read_only(self):
        local = [{"issue": 2025001, "date": "2025-01-01", "main": [1, 2, 3, 4, 5, 6], "special": 7}]
        remote = [dict(local[0], special=8)]
        before = e.history_hash(local)
        self.assertEqual(1, e.audit_remote_history(local, remote)["number_conflict_count"])
        self.assertEqual(before, e.history_hash(local))

if __name__ == "__main__":
    unittest.main()
