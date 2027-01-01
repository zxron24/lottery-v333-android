import os, tempfile, unittest
import lottery_v33_3 as e

class MergeTests(unittest.TestCase):
    def test_new_year_boundaries_and_input_types(self):
        self.assertEqual("马", e.zodiac_for_number(1, "2015-01-01"))
        self.assertEqual("马", e.zodiac_for_number(1, "2015-02-18"))
        self.assertEqual("羊", e.zodiac_for_number(1, "2015-02-19"))
        for year in range(2031, 2036):
            m, d = e.CNY[year]
            self.assertNotEqual(e.zodiac_for_number(1, "%d-01-01" % year),
                                e.zodiac_for_number(1, "%d-%02d-%02d" % (year, m, d)))
        for bad in (True, False, 0, 50, 1.9, "7", None):
            self.assertRaises(ValueError, e.zodiac_for_number, bad, "2026-03-01")
        self.assertRaises(ValueError, e.zodiac_for_number, 1, "2036-03-01")

    def test_boolean_numbers_are_rejected_before_integer_coercion(self):
        base = {"issue": 2026001, "date": "2026-03-01",
                "main": [1, 2, 3, 4, 5, 6], "special": 7}
        self.assertIsNone(e.normalize_record(dict(base, special=True)))
        self.assertIsNone(e.normalize_record(dict(base, main=[True, 2, 3, 4, 5, 6])))
        with self.assertRaises(ValueError):
            e.validate_record(dict(base, special=True))
        with self.assertRaises(ValueError):
            e.validate_record(dict(base, main=[True, 2, 3, 4, 5, 6])) 
        with self.assertRaises(ValueError):
            e.verify_blind_test(2026002, True)
        with self.assertRaises(ValueError):
            e.correct_draw([base], 2026001, True, "invalid bool test")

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
