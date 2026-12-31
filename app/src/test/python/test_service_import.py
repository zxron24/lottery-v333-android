# -*- coding: utf-8 -*-
"""Regression tests for atomic CSV/JSON history import."""
import json
import tempfile
import unittest

import lottery_v33_3 as engine
import service


class ImportServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        service.initialize(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()
        service._DATA_DIR = None

    def _row(self, issue, day, special=7):
        main = [n for n in range(1, 50) if n != special][:6]
        return {"issue": issue, "date": day, "main": main, "special": special}

    def test_import_english_csv_headers(self):
        csv_text = (
            "issue,date,main1,main2,main3,main4,main5,main6,special\n"
            "2026001,2026-01-01,1,2,3,4,5,6,7\n"
        )
        result = service.import_payload(csv_text, "draws.csv")
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["added"], 1)
        self.assertEqual(engine.load_history()[0]["special"], 7)

    def test_import_chinese_csv_headers(self):
        csv_text = (
            "期号,开奖日期,平码1,平码2,平码3,平码4,平码5,平码6,特码\n"
            "2026001,2026-01-01,1,2,3,4,5,6,7\n"
        )
        result = service.import_payload(csv_text, "draws.csv")
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["total"], 1)

    def test_import_user_csv_number_headers_without_dates(self):
        csv_text = (
            "期号,号码1,号码2,号码3,号码4,号码5,号码6,特别号\n"
            "081,04,14,15,35,36,41,17\n"
            "082,03,21,25,33,37,41,27\n"
            "083,01,08,23,30,36,46,05\n"
        )
        result = service.import_payload(csv_text, "开奖记录_081-345期.csv")
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["added"], 3)
        rows = engine.load_history()
        self.assertEqual([row["issue"] for row in rows], [81, 82, 83])
        self.assertEqual(rows[0]["main"], [4, 14, 15, 35, 36, 41])
        self.assertEqual(rows[0]["special"], 17)
        self.assertEqual(rows[0]["date"], "")

    def test_import_without_dates_preserves_existing_history(self):
        existing = self._row(80, "2026-03-21")
        engine.save_history([existing])
        csv_text = (
            "期号,号码1,号码2,号码3,号码4,号码5,号码6,特别号\n"
            "081,04,14,15,35,36,41,17\n"
        )
        result = service.import_payload(csv_text, "draws.csv")
        self.assertTrue(result["ok"], result)
        rows = engine.load_history()
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["date"], "2026-03-21 21:30:00")
        self.assertEqual(rows[1]["date"], "")

    def test_validate_data_reports_missing_dates_without_failing_valid_draws(self):
        csv_text = (
            "期号,号码1,号码2,号码3,号码4,号码5,号码6,特别号\\n"
            "081,04,14,15,35,36,41,17\\n"
            "082,03,21,25,33,37,41,27\\n"
        )
        imported = service.import_payload(csv_text, "draws.csv")
        self.assertTrue(imported["ok"], imported)
        report = service.validate_data()
        self.assertTrue(report["ok"], report)
        self.assertEqual(report["missing_date_count"], 2)
        self.assertIn("未伪造日期", report["message"])

    def test_import_invalid_nonempty_date_is_rejected_atomically(self):
        csv_text = (
            "期号,开奖日期,号码1,号码2,号码3,号码4,号码5,号码6,特别号\n"
            "2026001,not-a-date,1,2,3,4,5,6,7\n"
        )
        result = service.import_payload(csv_text, "draws.csv")
        self.assertFalse(result["ok"])
        self.assertEqual(engine.load_history(), [])

    def test_json_import_merges_new_rows_and_skips_exact_duplicates(self):
        first = self._row(2026001, "2026-01-01")
        second = self._row(2026002, "2026-01-02", 8)
        engine.save_history([first])
        payload = json.dumps({"records": [first, second]}, ensure_ascii=False)
        result = service.import_payload(payload, "draws.json")
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["added"], 1)
        self.assertEqual(result["skipped"], 1)
        self.assertEqual(len(engine.load_history()), 2)

    def test_conflict_rejects_whole_batch_without_mutating_history(self):
        first = self._row(2026001, "2026-01-01")
        engine.save_history([first])
        before = engine.history_hash(engine.load_history())
        conflict = self._row(2026001, "2026-01-01", 8)
        new_row = self._row(2026002, "2026-01-02", 9)
        result = service.import_payload(
            json.dumps([new_row, conflict]), "draws.json"
        )
        self.assertFalse(result["ok"])
        self.assertEqual(engine.history_hash(engine.load_history()), before)

    def test_invalid_row_rejects_whole_batch_without_partial_write(self):
        first = self._row(2026001, "2026-01-01")
        engine.save_history([first])
        before = engine.history_hash(engine.load_history())
        good = self._row(2026002, "2026-01-02", 8)
        bad = self._row(2026003, "2026-01-03", 9)
        bad["special"] = 50
        result = service.import_payload(json.dumps([good, bad]), "draws.json")
        self.assertFalse(result["ok"])
        self.assertEqual(engine.history_hash(engine.load_history()), before)

    def test_duplicate_issue_inside_import_is_rejected(self):
        first = self._row(2026001, "2026-01-01")
        second = self._row(2026001, "2026-01-02", 8)
        result = service.import_payload(json.dumps([first, second]), "draws.json")
        self.assertFalse(result["ok"])
        self.assertEqual(len(engine.load_history()), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
