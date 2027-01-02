import json, tempfile, unittest
from unittest.mock import patch
import service, lottery_v33_3 as e

def row(issue, day):
    return {"issue": issue, "date": (day + " 21:32:32") if day else "", "main": [1, 2, 3, 4, 5, 6], "special": 7}

class IssueGapTests(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        service.initialize(t.name)

    def sync(self, remote):
        return e.auto_update_history(e.load_history(), fetcher=lambda: (remote, "a" * 64))

    def issues(self):
        return [r["issue"] for r in e.load_history()]

    def test_impossible_issue_is_quarantined_and_sync_continues(self):
        e.save_history([row(2026365, "2026-12-31")])
        result = self.sync([row(2026366, "2027-01-01"), row(2027002, "2027-01-02")])
        self.assertEqual([2026365, 2027002], self.issues())
        self.assertEqual(1, len(result["conflicts"]))
        self.assertIsNone(result["issue_gaps"][0]["missing_count"])
        self.assertIn("跨年", result["issue_gaps"][0]["reason"])

    def test_existing_bad_local_record_is_preserved_and_sync_continues(self):
        e.save_history([row(2026366, "2027-01-01")])
        result = self.sync([row(2027002, "2027-01-02")])
        self.assertEqual([2026366, 2027002], self.issues())
        self.assertEqual(1, result["added"])
        self.assertEqual(2026366, e.load_history()[0]["issue"])

    def test_gap_is_reported_again_on_next_sync(self):
        remote = [row(2026363, "2026-12-29"), row(2027002, "2027-01-02")]
        e.save_history(remote[:1])
        first, second = self.sync(remote), self.sync(remote)
        self.assertEqual(first["issue_gaps"], second["issue_gaps"])
        self.assertIsNone(second["issue_gaps"][0]["missing_count"])
        self.assertIn("跨年", second["issue_gaps"][0]["reason"])

    def test_empty_database_import_checks_gaps(self):
        result = self.sync([row(2026360, "2026-12-26"), row(2026363, "2026-12-29")])
        self.assertEqual(2, result["issue_gaps"][0]["missing_count"])


    def test_short_to_full_issue_mixture_does_not_crash_sync(self):
        e.save_history([row(364, "2026-12-30")])
        imported = service.import_payload(json.dumps([row(2026365, "2026-12-31")]), "history.json")
        self.assertTrue(imported["ok"], imported)
        result = self.sync([row(2027001, "2027-01-01")])
        self.assertEqual([364, 2026365, 2027001], self.issues())
        self.assertEqual(1, result["added"])
        self.assertTrue(isinstance(result["issue_gaps"], list))

    def test_wrong_sequence_inside_year_is_quarantined_and_sync_continues(self):
        e.save_history([row(2027001, "2027-01-01")])
        result = self.sync([row(2027300, "2027-01-02"), row(2027002, "2027-01-02")])
        self.assertEqual([2027001, 2027002], self.issues())
        self.assertEqual(1, len(result["conflicts"]))
        self.assertEqual(2027300, result["conflicts"][0]["remote_issue"])

    def test_leap_year_last_day_is_valid(self):
        self.assertIsNone(e.issue_problem(row(2028366, "2028-12-31")))
        self.assertIsNotNone(e.issue_problem(row(2028366, "2029-01-01")))

    def test_2020_skipped_draw_days_do_not_invalidate_lower_sequence(self):
        self.assertIsNone(e.issue_problem(row(2020355, "2020-12-31")))

    def test_cross_year_gap_does_not_assume_previous_year_ended_at_365_or_366(self):
        previous = row(2020355, "2020-12-31")
        current = row(2021001, "2021-01-01")
        self.assertEqual([], e.detect_issue_gaps(previous, [current]))

    def test_sequence_greater_than_calendar_day_is_rejected(self):
        self.assertIsNotNone(e.issue_problem(row(2027300, "2027-01-02")))

    def test_short_issue_range_is_enforced(self):
        self.assertIsNone(e.issue_problem(row(366, "2024-12-31")))
        self.assertIsNone(e.issue_problem(row(499, "")))
        self.assertIsNone(e.issue_problem(row(999, "")))
        self.assertIsNotNone(e.issue_problem(row(1000, "")))
        self.assertIsNotNone(e.issue_problem(row(202701, "2027-01-01")))

    def test_data_validation_reports_nonstandard_short_issue(self):
        e.save_history([row(202701, "2027-01-01")])
        result = service.validate_data()
        self.assertFalse(result["ok"])
        self.assertIn("短期号必须在1—999范围内", result["date_errors"][0])

    def test_full_issue_import_with_blank_historical_date_is_allowed(self):
        payload = json.dumps([row(2027001, ""), row(2027002, "2027-01-02")])
        result = service.import_payload(payload, "history.json")
        self.assertTrue(result["ok"], result)
        saved = e.load_history()
        self.assertEqual([2027001, 2027002], [item["issue"] for item in saved])
        self.assertEqual("", saved[0]["date"])

    def test_sync_with_no_new_draws_preserves_blank_date_history_byte_for_byte(self):
        rows = [row(2027001, ""), row(2027002, ""),
                row(2027003, "2027-01-03"), row(2027004, "")]
        e.save_history(rows)
        with open(e.HISTORY_FILE, "rb") as stream:
            before = stream.read()
        result = self.sync([row(2027001, "2027-01-01"),
                            row(2027002, "2027-01-02"),
                            row(2027003, "2027-01-03"),
                            row(2027004, "2027-01-04")])
        with open(e.HISTORY_FILE, "rb") as stream:
            after = stream.read()
        self.assertEqual(0, result["added"])
        self.assertEqual(before, after)
        self.assertEqual(4, len(e.load_history()))

    def test_sync_keeps_all_short_issue_rows_when_dates_are_missing(self):
        rows = [row(issue, "") for issue in range(300, 500)]
        e.save_history(rows)
        with open(e.HISTORY_FILE, "rb") as stream:
            before = stream.read()
        result = self.sync([row(2027001, "2027-01-01")])
        with open(e.HISTORY_FILE, "rb") as stream:
            after = stream.read()
        self.assertEqual(0, result["added"])
        self.assertEqual(before, after)
        self.assertEqual(list(range(300, 500)), self.issues())
        self.assertTrue(result["conflicts"])

    def test_remote_new_draw_must_be_after_latest_local_date(self):
        e.save_history([row(2027001, "2027-01-01"),
                        row(2027002, "2027-01-05")])
        result = self.sync([row(2027003, "2027-01-03")])
        self.assertEqual([2027001, 2027002], self.issues())
        self.assertEqual(0, result["added"])
        self.assertTrue(any("不晚于本地最近有效日期" in item["reason"]
                            for item in result["conflicts"]))

    def test_sync_appends_new_draw_without_rewriting_blank_date_rows(self):
        rows = [row(2027001, ""), row(2027002, "2027-01-02")]
        e.save_history(rows)
        result = self.sync([row(2027001, "2027-01-01"),
                            row(2027002, "2027-01-02"),
                            row(2027003, "2027-01-03")])
        self.assertEqual(1, result["added"])
        saved = e.load_history()
        self.assertEqual([2027001, 2027002, 2027003],
                         [item["issue"] for item in saved])
        self.assertEqual("", saved[0]["date"])

    def test_conflict_history_is_not_truncated_at_2000(self):
        remote = [row(year * 1000 + 500, "%04d-01-01" % year)
                  for year in range(2027, 4028)]
        result = self.sync(remote)
        self.assertEqual(0, result["added"])
        self.assertEqual(2001, len(result["conflicts"]))
        with open(e.AUTO_CONFLICT_FILE, "r", encoding="utf-8") as stream:
            report = json.load(stream)
        self.assertEqual(2001, report["count"])
        self.assertEqual(2001, len(report["items"]))

    def test_gap_detection_handles_malformed_issue_without_raising(self):
        result = e.detect_issue_gaps(row(2027001, "2027-01-01"), [{"date": "2027-01-02"}])
        self.assertEqual(1, len(result))
        self.assertIn("reason", result[0])

    def test_fetch_remote_quarantines_bad_row_before_date_order_check(self):
        class FakeResponse:
            status = 200
            def __init__(self, raw):
                self.raw = raw
            def __enter__(self):
                return self
            def __exit__(self, exc_type, exc, traceback):
                return False
            def read(self, limit=-1):
                return self.raw if limit < 0 else self.raw[:limit]

        local = row(2027001, "2027-01-01")
        payload = [
            local,
            row(2027002, "2027-01-02"),
            row(2027300, "2027-01-02"),
            row(2027003, "2027-01-03"),
        ]
        e.save_history([local])
        raw = json.dumps(payload).encode("utf-8")
        with patch.object(e.urllib.request, "urlopen",
                                        return_value=FakeResponse(raw)):
            result = e.auto_update_history(
                e.load_history(),
                fetcher=lambda: e.fetch_remote_draws(url="https://example.invalid/draws.json"))
        self.assertEqual([2027001, 2027002, 2027003], self.issues())
        self.assertEqual(2, result["added"])
        self.assertEqual(1, len(result["conflicts"]))
        self.assertEqual(2027300, result["conflicts"][0]["remote_issue"])
        self.assertEqual(payload[2], result["conflicts"][0]["record"])

    def test_short_full_boundary_is_not_reported_as_continuous(self):
        result = e.detect_issue_gaps(row(365, "2026-12-31"), [row(2027001, "2027-01-01")])
        self.assertTrue(result)
        self.assertIn("交界", result[0]["reason"])

if __name__ == "__main__":
    unittest.main()