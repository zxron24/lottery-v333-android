import json, os, tempfile, unittest, zipfile
import service, legacy_migration as m, lottery_v33_3 as e

ROW = {"issue": 2026001, "date": "2026-01-01", "main": [1, 2, 3, 4, 5, 6], "special": 7}

def put(path, value):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as s:
        s.write(value if isinstance(value, str) else json.dumps(value))

def get(path):
    with open(path, encoding="utf-8") as s:
        return s.read()

class ReviewFixTests(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.tmp = t.name
        self.data, self.old = t.name + "/data", t.name + "/old"
        service.initialize(self.data)
        put(e.HISTORY_FILE, [ROW])
        put(self.old + "/lottery_history_v33.json", [ROW])

    def test_staging_without_journal_does_not_block_start(self):
        put(self.data + "/.lottery_restore_x/old/weights_official.json", {"weights": {}})
        service.initialize(self.data)
        self.assertTrue(os.path.isfile(self.data + "/restore_quarantine/lottery_restore_x/old/weights_official.json"))
        self.assertTrue(os.path.isfile(self.data + "/weights_official.json"))

    def test_interrupted_rollback_can_be_repeated(self):
        stage = self.data + "/.lottery_restore_y"
        for n in ("a", "b"):
            put(stage + "/old/" + n + ".json", "old" + n)
        put(self.data + "/a.json", "olda")
        put(self.data + "/b.json", "newb")
        ops = [{"path": n + ".json", "existed": True} for n in "ab"]
        journal = {"version": 1, "state": "applying", "operations": ops}
        service._write_restore_journal(stage, journal)
        self.assertEqual([], service._rollback_restore(self.data, stage, journal))
        service.initialize(self.data)
        self.assertEqual("oldb", get(self.data + "/b.json"))
        self.assertFalse(os.path.exists(stage))

    def test_backup_still_restores_after_importing_broken_legacy_file(self):
        put(self.old + "/lottery_history_v32.json", "{broken")
        m.export_pydroid_backup(self.old, self.tmp + "/l.zip")
        self.assertTrue(service.restore_backup_file(self.tmp + "/l.zip")["ok"])
        self.assertTrue(service.export_backup_file(self.tmp + "/f.zip")["ok"])
        self.assertTrue(service.restore_backup_file(self.tmp + "/f.zip")["ok"])

    def test_export_rejects_invalid_live_history(self):
        put(e.HISTORY_FILE, "garbage")
        self.assertRaises(ValueError, service.export_backup_file, self.tmp + "/f.zip")
        self.assertFalse(os.path.exists(self.tmp + "/f.zip"))

    def test_older_ledger_cannot_rewind(self):
        e.ledger_add({"type": "start", "n": 5, "code": "x", "env": {}, "id": "t"})
        service.export_backup_file(self.tmp + "/f.zip")
        e.ledger_add({"type": "pred", "issue": 1})
        before = get(e.LEDGER)
        self.assertFalse(service.restore_backup_file(self.tmp + "/f.zip")["ok"])
        self.assertEqual(before, get(e.LEDGER))

    def test_migration_lists_links_and_keeps_side_files(self):
        os.symlink("/etc/hostname", self.old + "/prediction_records.json")
        put(self.old + "/auto_data_source_v332.json", "")
        put(self.old + "/V2.1盲测报告/r.json", [1])
        result = m.export_pydroid_backup(self.old, self.tmp + "/l.zip")
        self.assertIn("prediction_records.json", [x["path"] for x in result["unrecognized_or_skipped"]])
        with zipfile.ZipFile(self.tmp + "/l.zip") as z:
            self.assertIn("legacy_unclassified/V2.1盲测报告/r.json", z.namelist())
            self.assertIn("auto_data_source_v333.json", z.namelist())

    def test_prune_ignores_source_mtime_and_head_files(self):
        put(e.LEDGER, "a")
        put(e.LEDGER + ".head", "h")
        e.backup_file(e.LEDGER)
        for _ in range(21):
            e.backup_file(e.LEDGER + ".head")
        names = os.listdir(e.BACKUP_DIR)
        self.assertEqual(21, len(names))
        for _ in range(20):
            e.backup_file(e.HISTORY_FILE)
        put(e.HISTORY_FILE, "newest")
        os.utime(e.HISTORY_FILE, (1, 1))
        e.backup_file(e.HISTORY_FILE)
        self.assertIn("newest", [get(os.path.join(e.BACKUP_DIR, n)) for n in os.listdir(e.BACKUP_DIR)])

if __name__ == "__main__":
    unittest.main()
