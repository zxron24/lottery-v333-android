import json, tempfile, unittest
import service, lottery_v33_3 as e

def row(issue, day):
    return {"issue": issue, "date": day + " 21:32:32", "main": [1, 2, 3, 4, 5, 6], "special": 7}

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
        self.assertEqual(1, result["issue_gaps"][0]["missing_count"])

    def test_existing_bad_record_does_not_block_sync(self):
        e.save_history([row(2026366, "2027-01-01")])
        result = self.sync([row(2027002, "2027-01-02")])
        self.assertEqual([2026366, 2027002], self.issues())
        self.assertIn("reason", result["issue_gaps"][0])

    def test_gap_is_reported_again_on_next_sync(self):
        remote = [row(2026363, "2026-12-29"), row(2027002, "2027-01-02")]
        e.save_history(remote[:1])
        first, second = self.sync(remote), self.sync(remote)
        self.assertEqual(first["issue_gaps"], second["issue_gaps"])
        self.assertEqual(3, second["issue_gaps"][0]["missing_count"])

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

    def test_gap_detection_handles_malformed_issue_without_raising(self):
        result = e.detect_issue_gaps(row(2027001, "2027-01-01"), [{"date": "2027-01-02"}])
        self.assertEqual(1, len(result))
        self.assertIn("reason", result[0])

if __name__ == "__main__":
    unittest.main()
