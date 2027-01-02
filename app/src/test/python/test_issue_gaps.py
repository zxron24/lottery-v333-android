import tempfile, unittest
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

if __name__ == "__main__":
    unittest.main()
