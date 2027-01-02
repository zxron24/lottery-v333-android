# -*- coding: utf-8 -*-
"""Regression tests for verified full app-private backup/restore."""
import base64
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from unittest.mock import patch
from datetime import datetime, timedelta

import lottery_v33_3 as engine
import service
import legacy_migration


class BackupRestoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        service.initialize(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()
        service._DATA_DIR = None

    def test_initialize_binds_all_engine_data_paths_to_app_private_directory(self):
        expected = {
            "BASE_DIR": self.temp.name,
            "HISTORY_FILE": "lottery_history_v33.json",
            "PRED_FILE": "prediction_records_v33.json",
            "CONFIG_FILE": "system_config_v33.json",
            "WEIGHTS_FILE": "weights_official.json",
            "REPORT_FILE": "model_audit_report_v33.json",
            "BACKUP_DIR": "lottery_backup_v33",
            "BAYES_REPORT_FILE": "bayes_research_report_v33.json",
            "V3_AUTO_REPORT_FILE": "auto_learning_report_v33.json",
            "AUTO_META_FILE": "auto_data_source_v333.json",
            "AUTO_CONFLICT_FILE": "auto_data_conflicts_v333.json",
            "RESEARCH_FILE": "weights_research.json",
            "CANDIDATE_FILE": "weights_candidate.json",
            "LEDGER": "blind_ledger.jsonl",
        }
        for attribute, relative in expected.items():
            actual = getattr(engine, attribute)
            wanted = relative if attribute == "BASE_DIR" else os.path.join(self.temp.name, relative)
            self.assertEqual(os.path.abspath(actual), os.path.abspath(wanted), attribute)

    def test_engine_real_file_io_stays_inside_app_private_directory(self):
        with tempfile.TemporaryDirectory() as external_dir:
            sentinel = os.path.join(external_dir, "must-not-be-touched.txt")
            with open(sentinel, "w", encoding="utf-8") as stream:
                stream.write("outside sentinel")
            service.initialize(self.temp.name)

            history = [self._row()]
            predictions = [{
                "issue": 2026002, "numbers": list(range(1, 13)),
                "zodiacs": ["鼠", "牛", "虎", "兔", "龙", "蛇"],
            }]
            engine.save_history(history)
            engine.save_predictions(predictions)
            engine.safe_save(engine.WEIGHTS_FILE, {"weights": {"bayes": 0.25}})
            engine.safe_save(engine.CONFIG_FILE, {"mode": "isolation-test"})
            engine.safe_save(engine.REPORT_FILE, {"audit": "isolation-test"})

            loaded_history = engine.load_history()
            self.assertEqual(len(loaded_history), 1)
            self.assertEqual(loaded_history[0]["issue"], history[0]["issue"])
            self.assertEqual(loaded_history[0]["main"], history[0]["main"])
            self.assertEqual(loaded_history[0]["special"], history[0]["special"])
            self.assertEqual(engine.load_predictions(), predictions)
            with open(engine.WEIGHTS_FILE, "r", encoding="utf-8") as stream:
                self.assertEqual(json.load(stream), {"weights": {"bayes": 0.25}})
            with open(engine.CONFIG_FILE, "r", encoding="utf-8") as stream:
                self.assertEqual(json.load(stream), {"mode": "isolation-test"})
            with open(engine.REPORT_FILE, "r", encoding="utf-8") as stream:
                self.assertEqual(json.load(stream), {"audit": "isolation-test"})

            for attribute in (
                "HISTORY_FILE", "PRED_FILE", "WEIGHTS_FILE", "CONFIG_FILE",
                "REPORT_FILE", "BACKUP_DIR", "BAYES_REPORT_FILE",
                "V3_AUTO_REPORT_FILE", "AUTO_META_FILE", "AUTO_CONFLICT_FILE",
                "RESEARCH_FILE", "CANDIDATE_FILE", "LEDGER",
            ):
                configured = os.path.abspath(getattr(engine, attribute))
                self.assertEqual(os.path.commonpath([self.temp.name, configured]),
                                 os.path.abspath(self.temp.name), attribute)

            with open(sentinel, "r", encoding="utf-8") as stream:
                self.assertEqual(stream.read(), "outside sentinel")
            self.assertEqual(os.listdir(external_dir), ["must-not-be-touched.txt"])

    def test_initialize_keeps_legacy_history_fallback_inside_app_private_directory(self):
        legacy = os.path.join(self.temp.name, "lottery_history_v32.json")
        with open(legacy, "w", encoding="utf-8") as stream:
            json.dump([self._row()], stream)
        service.initialize(self.temp.name)
        self.assertEqual(engine.SOURCE_HISTORY_FILE, legacy)
        self.assertEqual([row["issue"] for row in engine.load_history()], [2026001])

    def _row(self, issue=2026001):
        year, sequence = divmod(int(issue), 1000)
        draw_date = datetime(year, 1, 1) + timedelta(days=sequence - 1)
        return {
            "issue": issue, "date": draw_date.strftime("%Y-%m-%d"),
            "main": [1, 2, 3, 4, 5, 6], "special": 7,
        }

    def test_learning_status_reports_frozen_blind_experiment_compatibility_without_mutation(self):
        rows = []
        first_day = datetime(2025, 1, 1)
        for index in range(120):
            rows.append({
                "issue": 2025001 + index,
                "date": (first_day + timedelta(days=index)).strftime("%Y-%m-%d"),
                "main": [1, 2, 3, 4, 5, 6],
                "special": 7,
            })
        self.assertTrue(engine.start_experiment(rows, "开始盲测"))
        with open(engine.LEDGER, "rb") as stream:
            before = stream.read()
        compatible = service.get_learning_status()["blind_experiment"]
        self.assertTrue(compatible["active"])
        self.assertTrue(compatible["compatible"])
        with patch.object(engine, "code_hash", return_value="different-code-hash"):
            incompatible = service.get_learning_status()["blind_experiment"]
        self.assertFalse(incompatible["compatible"])
        self.assertIn("已保留", incompatible["message"])
        with open(engine.LEDGER, "rb") as stream:
            self.assertEqual(stream.read(), before)

    def test_engine_backup_retention_is_bounded_per_source_file(self):
        source = os.path.join(self.temp.name, "retention-source.json")
        with open(source, "w", encoding="utf-8") as stream:
            stream.write('{"generation": 0}')
        for index in range(25):
            with open(source, "w", encoding="utf-8") as stream:
                json.dump({"generation": index}, stream)
            engine.backup_file(source)
        backups = [
            name for name in os.listdir(engine.BACKUP_DIR)
            if name.startswith("retention-source.json.") and name.endswith(".bak")
        ]
        self.assertEqual(len(backups), 20)
        self.assertTrue(all(os.path.getsize(os.path.join(engine.BACKUP_DIR, name)) > 0 for name in backups))

    def test_export_rejects_archives_that_restore_would_reject(self):
        # A highly compressible payload would exceed the restore-side 200:1
        # ratio guard even though its uncompressed size is below 100MB.
        payload = os.path.join(self.temp.name, "highly-compressible.bin")
        with open(payload, "wb") as stream:
            stream.write(b"0" * (1024 * 1024))
        with self.assertRaisesRegex(ValueError, "压缩比超过恢复安全限制"):
            service.export_backup_base64()
        output_dir = tempfile.TemporaryDirectory()
        try:
            target = os.path.join(output_dir.name, "backup.zip")
            with self.assertRaisesRegex(ValueError, "压缩比超过恢复安全限制"):
                service.export_backup_file(target)
            self.assertFalse(os.path.exists(target))
        finally:
            output_dir.cleanup()

    def test_backup_history_validation_rejects_chronology_reversal_but_allows_blanks(self):
        first = self._row(2027001)
        first["date"] = ""
        second = self._row(2027002)
        second["date"] = "2027-01-05"
        third = self._row(2027003)
        third["date"] = "2027-01-03"
        history_path = os.path.join(self.temp.name, "lottery_history_v33.json")
        with open(history_path, "w", encoding="utf-8") as stream:
            json.dump([first, second, third], stream)
        with self.assertRaisesRegex(ValueError, "日期重复或倒序"):
            service._validate_staged_payloads(
                self.temp.name, ["lottery_history_v33.json"]
            )

    def test_backup_round_trip_preserves_blank_date_historical_rows(self):
        short = {
            "issue": 499, "date": "",
            "main": [1, 2, 3, 4, 5, 6], "special": 7,
        }
        engine.save_history([short, self._row(2026002)])
        encoded = service.export_backup_base64()
        engine.save_history([self._row(2026003)])
        restored = service.restore_backup_base64(encoded)
        self.assertTrue(restored["ok"], restored)
        saved = engine.load_history()
        self.assertEqual([499, 2026002], [row["issue"] for row in saved])
        self.assertEqual("", saved[0]["date"])

    def test_full_backup_round_trip_restores_history_predictions_and_auxiliary_files(self):
        engine.save_history([self._row()])
        engine.save_predictions([{
            "issue": 2026002, "numbers": list(range(1, 13)),
            "zodiacs": ["鼠", "牛", "虎", "兔", "龙", "蛇"],
        }])
        with open(engine.WEIGHTS_FILE, "w", encoding="utf-8") as stream:
            json.dump({"official": "keep"}, stream)

        encoded = service.export_backup_base64()
        self.assertTrue(encoded)
        engine.save_history([self._row(2026003)])
        engine.save_predictions([])
        os.remove(engine.WEIGHTS_FILE)

        restored = service.restore_backup_base64(encoded)
        self.assertTrue(restored["ok"], restored)
        self.assertEqual([r["issue"] for r in engine.load_history()], [2026001])
        self.assertEqual(len(engine.load_predictions()), 1)
        with open(engine.WEIGHTS_FILE, "r", encoding="utf-8") as stream:
            self.assertEqual(json.load(stream), {"official": "keep"})

    def test_pydroid_legacy_migration_archive_never_overwrites_live_data(self):
        engine.save_history([self._row(2026003)])
        engine.safe_save(engine.WEIGHTS_FILE, {"weights": {"bayes": 0.91}})
        with open(engine.HISTORY_FILE, "rb") as stream:
            history_before = stream.read()
        with open(engine.WEIGHTS_FILE, "rb") as stream:
            weights_before = stream.read()

        with tempfile.TemporaryDirectory() as source_dir, tempfile.TemporaryDirectory() as archive_dir:
            with open(os.path.join(source_dir, "lottery_history_v32.json"), "w", encoding="utf-8") as f:
                json.dump([self._row(2025001)], f)
            with open(os.path.join(source_dir, "model_weights_v32.json"), "w", encoding="utf-8") as f:
                json.dump({"bayes": 0.25}, f)
            archive_path = os.path.join(archive_dir, "legacy.zip")
            legacy_migration.export_pydroid_backup(source_dir, archive_path)

            restored = service.restore_backup_file(archive_path)
            self.assertTrue(restored["ok"], restored)
            self.assertTrue(restored.get("legacy"), restored)
            with open(engine.HISTORY_FILE, "rb") as stream:
                self.assertEqual(stream.read(), history_before)
            with open(engine.WEIGHTS_FILE, "rb") as stream:
                self.assertEqual(stream.read(), weights_before)
            self.assertTrue(os.path.isdir(os.path.join(self.temp.name, "legacy_archive")))

    def test_legacy_archive_preserves_alternate_and_older_named_files(self):
        with tempfile.TemporaryDirectory() as source_dir, tempfile.TemporaryDirectory() as archive_dir:
            with open(os.path.join(source_dir, "lottery_history_v33.json"), "w", encoding="utf-8") as stream:
                json.dump([], stream)
            with open(os.path.join(source_dir, "lottery_history_v32.json"), "w", encoding="utf-8") as stream:
                json.dump([self._row(2025001)], stream)
            with open(os.path.join(source_dir, "prediction_records.json"), "w", encoding="utf-8") as stream:
                json.dump([{"issue": 2025002, "numbers": [1, 2, 3]}], stream)
            with open(os.path.join(source_dir, "auto_learning_report_v3.json"), "w", encoding="utf-8") as stream:
                json.dump({"report": "legacy-v3"}, stream)
            backup_dir = os.path.join(source_dir, "lottery_backup")
            os.makedirs(backup_dir)
            with open(os.path.join(backup_dir, "old-backup.json"), "w", encoding="utf-8") as stream:
                stream.write('{"backup": true}')

            archive_path = os.path.join(archive_dir, "legacy-all.zip")
            result = legacy_migration.export_pydroid_backup(source_dir, archive_path)
            self.assertTrue(result["ok"])
            with zipfile.ZipFile(archive_path, "r") as archive:
                names = set(archive.namelist())
                self.assertIn("legacy_sources/lottery_history_v33.json", names)
                self.assertIn("prediction_records_v33.json", names)
                self.assertIn("auto_learning_report_v33.json", names)
                self.assertIn("lottery_backup/old-backup.json", names)
                manifest = json.loads(archive.read("manifest.json"))
                self.assertIn("unrecognized_or_skipped", manifest)

    def test_legacy_archive_reports_nested_and_top_level_symlinks(self):
        with tempfile.TemporaryDirectory() as source_dir, tempfile.TemporaryDirectory() as archive_dir:
            with open(os.path.join(source_dir, "lottery_history_v32.json"), "w", encoding="utf-8") as stream:
                json.dump([self._row(2025001)], stream)
            backup_dir = os.path.join(source_dir, "lottery_backup")
            os.makedirs(backup_dir)
            external = os.path.join(archive_dir, "outside.txt")
            with open(external, "w", encoding="utf-8") as stream:
                stream.write("outside")
            try:
                os.symlink(external, os.path.join(source_dir, "linked-data.json"))
                os.symlink(external, os.path.join(backup_dir, "linked-backup.json"))
            except (OSError, NotImplementedError):
                self.skipTest("symlink creation is unavailable")
            output = os.path.join(archive_dir, "legacy.zip")
            legacy_migration.export_pydroid_backup(source_dir, output)
            with zipfile.ZipFile(output, "r") as archive:
                manifest = json.loads(archive.read("manifest.json"))
            skipped = {(item["path"], item["reason"]) for item in manifest["unrecognized_or_skipped"]}
            self.assertIn(("linked-data.json", "symbolic_link_not_followed"), skipped)
            self.assertIn(("lottery_backup/linked-backup.json", "symbolic_link_not_followed"), skipped)

    def test_legacy_archive_accepts_integral_json_floats_and_rejects_fractional_values(self):
        with tempfile.TemporaryDirectory() as source_dir, tempfile.TemporaryDirectory() as archive_dir:
            history = [self._row(2025001)]
            history[0]["main"] = [float(n) for n in history[0]["main"]]
            history[0]["special"] = 7.0
            history_path = os.path.join(source_dir, "lottery_history_v32.json")
            with open(history_path, "w", encoding="utf-8") as stream:
                json.dump(history, stream)
            output = os.path.join(archive_dir, "legacy-integral.zip")
            result = legacy_migration.export_pydroid_backup(source_dir, output)
            self.assertTrue(result["ok"])
            with zipfile.ZipFile(output, "r") as archive:
                restored_history = json.loads(archive.read("lottery_history_v33.json"))
            self.assertEqual(restored_history[0]["main"], [1, 2, 3, 4, 5, 6])
            self.assertEqual(restored_history[0]["special"], 7)

            history[0]["special"] = 7.5
            with open(history_path, "w", encoding="utf-8") as stream:
                json.dump(history, stream)
            bad_output = os.path.join(archive_dir, "legacy-fractional.zip")
            with self.assertRaisesRegex(ValueError, "特码包含小数"):
                legacy_migration.export_pydroid_backup(source_dir, bad_output)
            self.assertFalse(os.path.exists(bad_output))

    def test_legacy_export_rejects_archives_that_restore_would_reject(self):
        with tempfile.TemporaryDirectory() as source_dir, tempfile.TemporaryDirectory() as archive_dir:
            with open(os.path.join(source_dir, "lottery_history_v32.json"), "w", encoding="utf-8") as stream:
                json.dump([self._row(2025001)], stream)
            with open(os.path.join(source_dir, "unclassified.dat"), "wb") as stream:
                stream.write(b"0" * (1024 * 1024))
            output = os.path.join(archive_dir, "legacy.zip")
            with self.assertRaisesRegex(ValueError, "压缩比超过恢复安全限制"):
                legacy_migration.export_pydroid_backup(source_dir, output)
            self.assertFalse(os.path.exists(output))

    def test_restore_rejects_semantically_invalid_history_with_valid_manifest(self):
        engine.save_history([self._row(2026003)])
        before = open(engine.HISTORY_FILE, "rb").read()
        original = base64.b64decode(service.export_backup_base64())
        source = io.BytesIO(original)
        output = io.BytesIO()
        with zipfile.ZipFile(source, "r") as zin:
            items = [(item.filename, zin.read(item.filename)) for item in zin.infolist()]
        manifest = json.loads(next(data for name, data in items if name == "manifest.json"))
        payloads = {name: data for name, data in items if name != "manifest.json"}
        payloads["lottery_history_v33.json"] = b'"garbage"'
        for item in manifest["files"]:
            data = payloads[item["path"]]
            item["size"] = len(data)
            item["sha256"] = __import__("hashlib").sha256(data).hexdigest()
        manifest["total_bytes"] = sum(len(data) for data in payloads.values())
        with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as zout:
            for name, data in payloads.items():
                zout.writestr(name, data)
            zout.writestr("manifest.json", json.dumps(manifest).encode("utf-8"))
        result = service.restore_backup_base64(base64.b64encode(output.getvalue()).decode("ascii"))
        self.assertFalse(result["ok"], result)
        self.assertIn("历史内容无效", result["message"])
        with open(engine.HISTORY_FILE, "rb") as stream:
            self.assertEqual(stream.read(), before)

    def test_restore_keyboard_interrupt_rolls_back_live_files(self):
        engine.save_history([self._row(2026001)])
        backup = base64.b64decode(service.export_backup_base64())
        backup_path = os.path.join(self.temp.name, "interrupt-source.zip")
        with open(backup_path, "wb") as stream:
            stream.write(backup)
        engine.save_history([self._row(2026003)])
        with open(engine.HISTORY_FILE, "rb") as stream:
            before = stream.read()
        real_replace = os.replace
        interrupted = {"done": False}

        def interrupt_during_install(source, destination):
            if (not interrupted["done"] and os.path.basename(source) == "lottery_history_v33.json"
                    and os.path.basename(os.path.dirname(source)) == "new"):
                interrupted["done"] = True
                raise KeyboardInterrupt("simulated process interruption")
            return real_replace(source, destination)

        with patch("service.os.replace", side_effect=interrupt_during_install):
            with self.assertRaises(KeyboardInterrupt):
                service.restore_backup_file(backup_path)
        with open(engine.HISTORY_FILE, "rb") as stream:
            self.assertEqual(stream.read(), before)

    def test_restore_preserves_recovery_copy_if_rollback_is_interrupted(self):
        engine.save_history([self._row(2026001)])
        backup = base64.b64decode(service.export_backup_base64())
        backup_path = os.path.join(self.temp.name, "rollback-interrupt-source.zip")
        with open(backup_path, "wb") as stream:
            stream.write(backup)
        engine.save_history([self._row(2026003)])

        real_replace = os.replace

        def interrupt_install_and_rollback(source, destination):
            source = str(source)
            if os.path.basename(source).startswith("lottery_history_v33.json"):
                if os.path.basename(os.path.dirname(source)) == "new":
                    raise OSError("simulated install failure")
                if "old" in source.split(os.sep):
                    raise KeyboardInterrupt("simulated interruption during rollback")
            return real_replace(source, destination)

        with patch("service.os.replace", side_effect=interrupt_install_and_rollback):
            with self.assertRaises(KeyboardInterrupt):
                service.restore_backup_file(backup_path)

        recovery_dirs = [name for name in os.listdir(self.temp.name)
                         if name.startswith(".lottery_restore_")]
        self.assertEqual(len(recovery_dirs), 1)
        staging = os.path.join(self.temp.name, recovery_dirs[0])
        with open(os.path.join(staging, "journal.json"), "r", encoding="utf-8") as stream:
            journal = json.load(stream)
        self.assertEqual(journal["state"], "applying")
        recovery_copy = os.path.join(
            staging, "old", "lottery_history_v33.json"
        )
        self.assertTrue(os.path.isfile(recovery_copy))
        with open(recovery_copy, "rb") as stream:
            self.assertTrue(stream.read())

    def test_initialize_recovers_interrupted_restore_from_journal(self):
        engine.save_history([self._row(2026001)])
        original = open(engine.HISTORY_FILE, "rb").read()
        staging = os.path.join(self.temp.name, ".lottery_restore_crash_test")
        old_dir = os.path.join(staging, "old")
        os.makedirs(old_dir)
        with open(os.path.join(old_dir, "lottery_history_v33.json"), "wb") as stream:
            stream.write(original)
        with open(engine.HISTORY_FILE, "wb") as stream:
            stream.write(b'["partially installed new state"]')
        journal = {
            "version": 1, "state": "applying",
            "operations": [{"path": "lottery_history_v33.json", "existed": True}],
        }
        with open(os.path.join(staging, "journal.json"), "w", encoding="utf-8") as stream:
            json.dump(journal, stream)
        service.initialize(self.temp.name)
        with open(engine.HISTORY_FILE, "rb") as stream:
            self.assertEqual(stream.read(), original)
        self.assertFalse(os.path.exists(staging))

    def test_pydroid_v32_official_weights_alias_is_preserved_exactly(self):
        with tempfile.TemporaryDirectory() as source_dir:
            with open(os.path.join(source_dir, "lottery_history_v32.json"), "w", encoding="utf-8") as f:
                json.dump([self._row()], f)
            original_weights = {
                "weights": {"bayes": 0.4, "recent": 0.2, "markov": 0.1, "ml": 0.3},
                "approved_at": "legacy-v32",
            }
            with open(os.path.join(source_dir, "model_weights_v32.json"), "w", encoding="utf-8") as f:
                json.dump(original_weights, f)
            with tempfile.TemporaryDirectory() as archive_dir:
                archive_path = os.path.join(archive_dir, "v32-weights.zip")
                legacy_migration.export_pydroid_backup(source_dir, archive_path)
                with zipfile.ZipFile(archive_path, "r") as archive:
                    self.assertIn("weights_official.json", archive.namelist())
                    migrated = json.loads(archive.read("weights_official.json").decode("utf-8"))
                self.assertEqual(migrated, original_weights)
                restored = service.restore_backup_file(archive_path)
                self.assertTrue(restored["ok"], restored)
                self.assertTrue(restored.get("legacy"), restored)
                self.assertEqual(engine.load_weights(), engine.DEFAULT_WEIGHTS)

    def test_pydroid_v32_raw_weights_are_wrapped_for_v33_loader(self):
        with tempfile.TemporaryDirectory() as source_dir:
            with open(os.path.join(source_dir, "lottery_history_v32.json"), "w", encoding="utf-8") as f:
                json.dump([self._row()], f)
            raw_weights = {"bayes": 0.4, "recent": 0.2, "markov": 0.1, "ml": 0.3}
            with open(os.path.join(source_dir, "model_weights_v32.json"), "w", encoding="utf-8") as f:
                json.dump(raw_weights, f)
            with tempfile.TemporaryDirectory() as archive_dir:
                archive_path = os.path.join(archive_dir, "raw-v32-weights.zip")
                legacy_migration.export_pydroid_backup(source_dir, archive_path)
                with zipfile.ZipFile(archive_path, "r") as archive:
                    migrated = json.loads(archive.read("weights_official.json").decode("utf-8"))
                self.assertEqual(migrated, {"weights": raw_weights})
                restored = service.restore_backup_file(archive_path)
                self.assertTrue(restored["ok"], restored)
                self.assertTrue(restored.get("legacy"), restored)
                self.assertEqual(engine.load_weights(), engine.DEFAULT_WEIGHTS)

    def test_pydroid_migration_rejects_invalid_history_before_creating_archive(self):
        with tempfile.TemporaryDirectory() as source_dir, tempfile.TemporaryDirectory() as output_dir:
            invalid = [self._row()]
            invalid[0]["main"] = [1, 2, 3, 4, 5]
            source_path = os.path.join(source_dir, "lottery_history_v32.json")
            with open(source_path, "w", encoding="utf-8") as stream:
                json.dump(invalid, stream)
            archive_path = os.path.join(output_dir, "invalid-history.zip")
            with self.assertRaisesRegex(ValueError, "号码格式错误"):
                legacy_migration.export_pydroid_backup(source_dir, archive_path)
            self.assertTrue(os.path.isfile(source_path))
            self.assertFalse(os.path.exists(archive_path))

    def test_pydroid_migration_rejects_boolean_and_fractional_numbers(self):
        invalid_rows = []
        for field, value in (("special", True), ("special", 7.5),
                             ("main", [1, 2, 3, 4, 5, True]),
                             ("main", [1, 2, 3, 4, 5, 6.5])):
            row = self._row()
            row[field] = value
            invalid_rows.append(row)

        for index, row in enumerate(invalid_rows):
            with self.subTest(index=index), tempfile.TemporaryDirectory() as source_dir, tempfile.TemporaryDirectory() as output_dir:
                source_path = os.path.join(source_dir, "lottery_history_v32.json")
                with open(source_path, "w", encoding="utf-8") as stream:
                    json.dump([row], stream)
                archive_path = os.path.join(output_dir, "invalid-number.zip")
                with self.assertRaisesRegex(ValueError, "不是整数|包含小数|包含布尔值"):
                    legacy_migration.export_pydroid_backup(source_dir, archive_path)
                self.assertTrue(os.path.isfile(source_path))
                self.assertFalse(os.path.exists(archive_path))

    def test_pydroid_migration_rejects_malformed_json_before_creating_archive(self):
        with tempfile.TemporaryDirectory() as source_dir, tempfile.TemporaryDirectory() as output_dir:
            source_path = os.path.join(source_dir, "lottery_history_v32.json")
            with open(source_path, "w", encoding="utf-8") as stream:
                stream.write("{invalid json")
            archive_path = os.path.join(output_dir, "malformed-history.zip")
            with self.assertRaisesRegex(ValueError, "JSON无法解析"):
                legacy_migration.export_pydroid_backup(source_dir, archive_path)
            self.assertTrue(os.path.isfile(source_path))
            self.assertFalse(os.path.exists(archive_path))

    def test_pydroid_migration_rejects_output_through_symlink_into_source(self):
        with tempfile.TemporaryDirectory() as source_dir, tempfile.TemporaryDirectory() as link_parent:
            source_path = os.path.join(source_dir, "lottery_history_v32.json")
            with open(source_path, "w", encoding="utf-8") as stream:
                json.dump([self._row()], stream)
            link_path = os.path.join(link_parent, "source-link")
            try:
                os.symlink(source_dir, link_path)
            except (OSError, NotImplementedError):
                self.skipTest("symlinks are unavailable on this platform")
            with self.assertRaisesRegex(ValueError, "不能写入源数据目录"):
                legacy_migration.export_pydroid_backup(
                    source_dir, os.path.join(link_path, "migration.zip")
                )
            self.assertFalse(os.path.exists(os.path.join(source_dir, "migration.zip")))

    def test_pydroid_migration_refuses_to_overwrite_existing_backup(self):
        with tempfile.TemporaryDirectory() as source_dir, tempfile.TemporaryDirectory() as output_dir:
            source_path = os.path.join(source_dir, "lottery_history_v32.json")
            with open(source_path, "w", encoding="utf-8") as stream:
                json.dump([self._row()], stream)
            archive_path = os.path.join(output_dir, "existing-backup.zip")
            original = b"existing user backup must survive"
            with open(archive_path, "wb") as stream:
                stream.write(original)

            with patch("legacy_migration.zipfile.ZipFile") as zip_writer:
                with self.assertRaisesRegex(ValueError, "已存在"):
                    legacy_migration.export_pydroid_backup(source_dir, archive_path)
                zip_writer.assert_not_called()

            with open(archive_path, "rb") as stream:
                self.assertEqual(stream.read(), original)
            self.assertEqual(
                [name for name in os.listdir(output_dir) if name.startswith(".lottery-migration-")],
                [],
            )

    def test_pydroid_migration_archive_failure_leaves_no_partial_output(self):
        with tempfile.TemporaryDirectory() as source_dir, tempfile.TemporaryDirectory() as output_dir:
            source_path = os.path.join(source_dir, "lottery_history_v32.json")
            with open(source_path, "w", encoding="utf-8") as stream:
                json.dump([self._row()], stream)
            archive_path = os.path.join(output_dir, "new-backup.zip")

            with patch("legacy_migration.zipfile.ZipFile", side_effect=OSError("simulated archive failure")):
                with self.assertRaisesRegex(OSError, "simulated archive failure"):
                    legacy_migration.export_pydroid_backup(source_dir, archive_path)

            self.assertFalse(os.path.exists(archive_path))
            self.assertEqual(
                [name for name in os.listdir(output_dir) if name.startswith(".lottery-migration-")],
                [],
            )

    def test_pydroid_migration_requires_history_and_never_overwrites_source(self):
        with tempfile.TemporaryDirectory() as source_dir:
            output_path = os.path.join(self.temp.name, "migration.zip")
            with self.assertRaisesRegex(ValueError, "未找到历史开奖文件"):
                legacy_migration.export_pydroid_backup(source_dir, output_path)
            self.assertFalse(os.path.exists(output_path))
            with open(os.path.join(source_dir, "lottery_history_v33.json"), "w") as f:
                f.write("[]")
            with self.assertRaisesRegex(ValueError, "不能写入源数据目录"):
                legacy_migration.export_pydroid_backup(
                    source_dir, os.path.join(source_dir, "inside.zip")
                )
            self.assertTrue(os.path.isfile(os.path.join(source_dir, "lottery_history_v33.json")))

    def test_streamed_file_export_round_trip(self):
        engine.save_history([self._row()])
        with tempfile.TemporaryDirectory() as export_dir:
            backup_path = os.path.join(export_dir, "streamed-backup.zip")
            exported = service.export_backup_file(backup_path)
            self.assertTrue(exported["ok"], exported)
            self.assertGreater(exported["bytes"], 0)
            self.assertTrue(zipfile.is_zipfile(backup_path))

            engine.save_history([self._row(2026003)])
            restored = service.restore_backup_file(backup_path)
            self.assertTrue(restored["ok"], restored)
            self.assertEqual([row["issue"] for row in engine.load_history()], [2026001])

    def test_streamed_file_export_rejects_destination_inside_data_directory(self):
        engine.save_history([self._row()])
        backup_path = os.path.join(self.temp.name, "unsafe-backup.zip")
        with self.assertRaisesRegex(ValueError, "应用数据目录之外"):
            service.export_backup_file(backup_path)
        self.assertFalse(os.path.exists(backup_path))

    def test_streamed_export_refuses_existing_nonempty_target_without_deleting_it(self):
        engine.save_history([self._row()])
        with tempfile.TemporaryDirectory() as output_dir:
            backup_path = os.path.join(output_dir, "existing-backup.zip")
            original = b"previous valid backup must survive"
            with open(backup_path, "wb") as stream:
                stream.write(original)
            with patch("service.zipfile.ZipFile") as writer:
                with self.assertRaisesRegex(ValueError, "拒绝覆盖"):
                    service.export_backup_file(backup_path)
                writer.assert_not_called()
            with open(backup_path, "rb") as stream:
                self.assertEqual(stream.read(), original)

    def test_streamed_export_accepts_empty_android_temp_placeholder(self):
        engine.save_history([self._row()])
        with tempfile.TemporaryDirectory() as output_dir:
            backup_path = os.path.join(output_dir, "android-created-empty.zip")
            open(backup_path, "wb").close()
            result = service.export_backup_file(backup_path)
            self.assertTrue(result["ok"], result)
            self.assertGreater(os.path.getsize(backup_path), 0)
            with zipfile.ZipFile(backup_path, "r") as archive:
                self.assertIn("manifest.json", archive.namelist())

    def test_streamed_export_failure_preserves_empty_placeholder_and_cleans_temp(self):
        engine.save_history([self._row()])
        with tempfile.TemporaryDirectory() as output_dir:
            backup_path = os.path.join(output_dir, "empty-placeholder.zip")
            open(backup_path, "wb").close()
            with patch("service.zipfile.ZipFile", side_effect=OSError("simulated ZIP failure")):
                with self.assertRaisesRegex(OSError, "simulated ZIP failure"):
                    service.export_backup_file(backup_path)
            self.assertTrue(os.path.isfile(backup_path))
            self.assertEqual(os.path.getsize(backup_path), 0)
            self.assertFalse(any(name.startswith(".lottery-export-") for name in os.listdir(output_dir)))

    def test_streamed_export_rejects_symlink_parent_into_data_directory(self):
        engine.save_history([self._row()])
        with tempfile.TemporaryDirectory() as outside_dir:
            link = os.path.join(outside_dir, "data-link")
            try:
                os.symlink(self.temp.name, link)
            except (OSError, NotImplementedError):
                self.skipTest("symlinks are unavailable on this platform")
            with self.assertRaisesRegex(ValueError, "应用数据目录之外"):
                service.export_backup_file(os.path.join(link, "backup.zip"))
            self.assertFalse(os.path.exists(os.path.join(self.temp.name, "backup.zip")))

    def test_restore_from_private_file_round_trip(self):
        engine.save_history([self._row()])
        encoded = service.export_backup_base64()
        backup_path = os.path.join(self.temp.name, "restore-source.zip")
        with open(backup_path, "wb") as stream:
            stream.write(base64.b64decode(encoded))
        engine.save_history([self._row(2026003)])

        restored = service.restore_backup_file(backup_path)
        self.assertTrue(restored["ok"], restored)
        self.assertEqual([row["issue"] for row in engine.load_history()], [2026001])

    def test_restore_preserves_live_file_if_backup_rename_fails(self):
        engine.save_history([self._row(2026001)])
        encoded = service.export_backup_base64()
        backup_path = os.path.join(self.temp.name, "restore-rename-failure.zip")
        with open(backup_path, "wb") as stream:
            stream.write(base64.b64decode(encoded))

        engine.save_history([self._row(2026003)])
        before = engine.history_hash(engine.load_history())
        real_replace = os.replace
        calls = {"count": 0}

        def fail_first_replace(source, destination):
            calls["count"] += 1
            if calls["count"] == 1:
                raise OSError("simulated failure moving live file to rollback")
            return real_replace(source, destination)

        with patch("service.os.replace", side_effect=fail_first_replace):
            result = service.restore_backup_file(backup_path)

        self.assertFalse(result["ok"])
        self.assertEqual(engine.history_hash(engine.load_history()), before)
        self.assertTrue(os.path.isfile(engine.HISTORY_FILE))

    def test_restore_preserves_recovery_copy_when_rollback_itself_fails(self):
        engine.save_history([self._row(2026001)])
        encoded = service.export_backup_base64()
        backup_path = os.path.join(self.temp.name, "rollback-double-failure.zip")
        with open(backup_path, "wb") as stream:
            stream.write(base64.b64decode(encoded))
        engine.save_history([self._row(2026003)])
        original_path = engine.HISTORY_FILE
        with open(original_path, "rb") as stream:
            original_bytes = stream.read()

        real_replace = os.replace
        calls = {"count": 0}

        def fail_install_and_rollback(source, destination):
            calls["count"] += 1
            if calls["count"] in (2, 3):
                raise OSError("simulated install/rollback failure")
            return real_replace(source, destination)

        with patch("service.os.replace", side_effect=fail_install_and_rollback):
            result = service.restore_backup_file(backup_path)

        self.assertFalse(result["ok"])
        self.assertIn("暂存目录已保留", result["message"])
        recovery_dirs = [name for name in os.listdir(self.temp.name)
                         if name.startswith(".lottery_restore_")]
        self.assertEqual(len(recovery_dirs), 1)
        recovery_copy = os.path.join(
            self.temp.name, recovery_dirs[0], "old", "lottery_history_v33.json"
        )
        with open(recovery_copy, "rb") as stream:
            self.assertEqual(stream.read(), original_bytes)

    def test_restore_from_private_file_rejects_oversized_archive(self):
        backup_path = os.path.join(self.temp.name, "oversized.zip")
        with open(backup_path, "wb") as stream:
            stream.truncate(service._BACKUP_MAX_BYTES + 1)
        result = service.restore_backup_file(backup_path)
        self.assertFalse(result["ok"])
        self.assertIn("超过100MB限制", result["message"])

    def test_restore_rejects_tampered_payload_without_mutating_existing_data(self):
        engine.save_history([self._row()])
        encoded = service.export_backup_base64()
        raw = base64.b64decode(encoded)
        source = io.BytesIO(raw)
        out = io.BytesIO()
        with zipfile.ZipFile(source, "r") as zin, zipfile.ZipFile(out, "w") as zout:
            for item in zin.infolist():
                data = zin.read(item.filename)
                if item.filename.endswith(".json") and item.filename != "manifest.json":
                    data += b" "
                zout.writestr(item.filename, data)
        before = engine.history_hash(engine.load_history())
        result = service.restore_backup_base64(base64.b64encode(out.getvalue()).decode("ascii"))
        self.assertFalse(result["ok"])
        self.assertEqual(engine.history_hash(engine.load_history()), before)

    def test_restore_rejects_tampered_manifest_metadata_without_mutating_data(self):
        engine.save_history([self._row()])
        encoded = service.export_backup_base64()
        original = base64.b64decode(encoded)
        before = engine.history_hash(engine.load_history())

        def rewrite(change):
            source = io.BytesIO(original)
            output = io.BytesIO()
            with zipfile.ZipFile(source, "r") as zin:
                items = [(item.filename, zin.read(item.filename)) for item in zin.infolist()]
            manifest = json.loads(next(data for name, data in items if name == "manifest.json"))
            change(manifest)
            with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as zout:
                for name, data in items:
                    zout.writestr(name, json.dumps(manifest).encode("utf-8")
                                  if name == "manifest.json" else data)
            return base64.b64encode(output.getvalue()).decode("ascii")

        mutations = [
            lambda m: m.update(file_count=m["file_count"] + 1),
            lambda m: m.update(total_bytes=m["total_bytes"] + 1),
            lambda m: m["files"][0].update(size=True),
            lambda m: m["files"][0].update(sha256="g" * 64),
        ]
        for mutate in mutations:
            with self.subTest(mutation=mutate):
                result = service.restore_backup_base64(rewrite(mutate))
                self.assertFalse(result["ok"], result)
                self.assertEqual(engine.history_hash(engine.load_history()), before)

    def test_restore_rejects_path_traversal(self):
        manifest = {
            "format": service._BACKUP_FORMAT, "version": 1,
            "file_count": 1, "total_bytes": 1,
            "files": [{"path": "../escape.txt", "size": 1, "sha256": "x"}],
        }
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as archive:
            archive.writestr("../escape.txt", b"x")
            archive.writestr("manifest.json", json.dumps(manifest))
        result = service.restore_backup_base64(base64.b64encode(out.getvalue()).decode("ascii"))
        self.assertFalse(result["ok"])
        self.assertFalse(os.path.exists(os.path.join(os.path.dirname(self.temp.name), "escape.txt")))


    def test_restore_rejects_manifest_over_5mb_before_parsing(self):
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_STORED) as archive:
            archive.writestr("manifest.json", b" " * (5 * 1024 * 1024 + 1))
        result = service.restore_backup_base64(base64.b64encode(out.getvalue()).decode("ascii"))
        self.assertFalse(result["ok"])
        self.assertIn("清单超过5MB限制", result["message"])

    def test_restore_rejects_manifest_compression_ratio_over_200(self):
        manifest = {
            "format": service._BACKUP_FORMAT,
            "version": 1,
            "file_count": 0,
            "total_bytes": 0,
            "files": [],
            "padding": "0" * 250000,
        }
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("manifest.json", json.dumps(manifest).encode("utf-8"))
        with zipfile.ZipFile(io.BytesIO(out.getvalue()), "r") as archive:
            info = archive.getinfo("manifest.json")
            self.assertLess(info.file_size, 5 * 1024 * 1024)
            self.assertGreater(info.file_size, info.compress_size * 200)
        result = service.restore_backup_base64(base64.b64encode(out.getvalue()).decode("ascii"))
        self.assertFalse(result["ok"])
        self.assertIn("清单压缩比异常", result["message"])


    def test_export_excludes_restore_quarantine(self):
        engine.save_history([self._row()])
        quarantine = os.path.join(self.temp.name, "restore_quarantine", "orphan", "new")
        os.makedirs(quarantine)
        with open(os.path.join(quarantine, "lottery_history_v33.json"), "w", encoding="utf-8") as stream:
            stream.write('{"records": [')
        with tempfile.TemporaryDirectory() as output_dir:
            backup_path = os.path.join(output_dir, "clean-backup.zip")
            result = service.export_backup_file(backup_path)
            self.assertTrue(result["ok"], result)
            with zipfile.ZipFile(backup_path, "r") as archive:
                self.assertFalse(any(name.startswith("restore_quarantine/") for name in archive.namelist()))
        encoded = service.export_backup_base64()
        with zipfile.ZipFile(io.BytesIO(base64.b64decode(encoded)), "r") as archive:
            self.assertFalse(any(name.startswith("restore_quarantine/") for name in archive.namelist()))

    def test_restore_rejects_backup_with_head_without_blind_ledger(self):
        engine.save_history([self._row()])
        head_path = os.path.join(self.temp.name, "blind_ledger.jsonl.head")
        with open(head_path, "w", encoding="utf-8") as stream:
            stream.write("a" * 64)
        with tempfile.TemporaryDirectory() as output_dir:
            backup_path = os.path.join(output_dir, "head-only.zip")
            exported = service.export_backup_file(backup_path)
            self.assertTrue(exported["ok"], exported)
            os.remove(head_path)
            restored = service.restore_backup_file(backup_path)
            self.assertFalse(restored["ok"])
            self.assertIn("必须同时存在", restored["message"])


    def test_legacy_migration_cli_help_explains_archive_only_semantics(self):
        completed = subprocess.run(
            [sys.executable, legacy_migration.__file__, "--help"],
            check=False, capture_output=True, text=True,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("旧版归档ZIP", completed.stdout)
        self.assertIn("不覆盖现用历史", completed.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)