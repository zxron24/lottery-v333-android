# -*- coding: utf-8 -*-
"""Regression tests for prediction issue sequencing and settlement."""
import datetime
import json
import os
import tempfile
import unittest
from unittest.mock import patch

import lottery_v33_3 as engine
import service


class PredictionServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        service.initialize(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()
        service._DATA_DIR = None

    def _draw(self, issue, date, special=7):
        main = [n for n in range(1, 50) if n != special][:6]
        return {"issue": issue, "date": date, "main": main, "special": special}

    def _prediction(self, issue, date, special=7):
        actual_zodiac = engine.zodiac_for_number(special, date)
        zodiacs = [actual_zodiac] + [
            z for z in engine.ZODIAC_ORDER if z != actual_zodiac
        ][:5]
        return {
            "issue": issue,
            "date": date + " 21:30:00",
            "numbers": list(range(1, 13)),
            "zodiacs": zodiacs,
            "model": "test fixture",
            "checked": False,
            "actual_special": 1,
            "hit": False,
            "audit": {"checked": False},
        }

    def test_next_issue_increments_within_year(self):
        rows = [self._draw(2026363, "2026-12-29")]
        self.assertEqual(engine.next_issue_id(rows), 2026364)

    def test_next_issue_rolls_to_001_on_new_year(self):
        rows = [self._draw(2026365, "2026-12-31")]
        self.assertEqual(engine.next_issue_id(rows), 2027001)

    def test_next_issue_rejects_issue_date_year_mismatch(self):
        rows = [self._draw(2026365, "2027-01-01")]
        with self.assertRaises(ValueError):
            engine.next_issue_id(rows)

    def test_legacy_short_issue_keeps_incrementing(self):
        rows = [self._draw(363, "2026-12-29")]
        self.assertEqual(engine.next_issue_id(rows), 364)

    def test_next_draw_date_uses_next_calendar_day_across_rollover(self):
        rows = [self._draw(2026365, "2026-12-31")]
        result = engine.scheduled_draw(rows)
        self.assertEqual(result.date(), datetime.date(2027, 1, 1))

    def test_prediction_service_returns_existing_record_without_overwriting(self):
        draw = self._draw(2026363, "2026-12-29", 7)
        engine.save_history([draw])
        pred = self._prediction(2026364, "2026-12-30", 7)
        pred["numbers"] = [12, 11, 10, 9, 8, 7, 6, 5, 4, 3, 2, 1]
        engine.save_predictions([pred])

        result = service.generate_next_prediction()
        self.assertTrue(result["ok"])
        self.assertTrue(result["existing"])
        self.assertFalse(result["generated"])
        self.assertEqual(result["numbers"], pred["numbers"])
        self.assertEqual(engine.load_predictions(), [pred])

    def test_prediction_service_generates_and_confirms_persisted_record(self):
        draw = self._draw(2026363, "2026-12-29", 7)
        engine.save_history([draw])
        rec = self._prediction(2026364, "2026-12-30", 7)

        def fake_make(rows):
            engine.save_predictions([rec])
            return rec

        with patch.object(engine, "experiment", return_value=(False, None)), \
             patch.object(engine, "make_auto_prediction", side_effect=fake_make):
            result = service.generate_next_prediction()

        self.assertTrue(result["ok"])
        self.assertTrue(result["generated"])
        self.assertFalse(result["existing"])
        self.assertEqual(result["issue"], 2026364)
        self.assertEqual(len(engine.load_predictions()), 1)

    def test_prediction_service_blocks_empty_history(self):
        result = service.generate_next_prediction()
        self.assertFalse(result["ok"])
        self.assertFalse(result["generated"])

    def test_sync_service_has_working_prediction_generation_entrypoint(self):
        draw = self._draw(2026363, "2026-12-29", 7)
        engine.save_history([draw])
        sync_result = {
            "added": 0, "total": 1, "latest_issue": 2026363,
            "remote_records": 1, "source_url": "https://example.invalid",
            "source_hash": "test-hash", "conflicts": [],
            "history_audit": {"overlap_dates": 1, "number_conflict_count": 0,
                              "local_only_date_count": 0, "remote_only_date_count": 0},
            "issue_gaps": [{"after_issue": 2026363, "expected_issue": 2026364,
                            "actual_issue": 2026366, "missing_count": 2}],
        }
        with patch.object(engine, "auto_update_history", return_value=sync_result), \
             patch.object(service, "audit_predictions", return_value={"checked": 0}), \
             patch.object(service, "generate_next_prediction",
                          return_value={"ok": True, "existing": True, "issue": 2026364}):
            result = service.sync_remote_data()
        self.assertTrue(result["ok"])
        self.assertEqual(result["prediction"]["issue"], 2026364)
        self.assertEqual(result["issue_gaps"][0]["expected_issue"], 2026364)

    def test_audit_recalculates_all_cached_fields_and_is_idempotent(self):
        draw = self._draw(2026364, "2026-12-30", 7)
        engine.save_history([draw])
        pred = self._prediction(2026364, "2026-12-30", 7)
        engine.save_predictions([pred])

        result = service.audit_predictions()
        self.assertEqual(result["checked"], 1)
        self.assertEqual(result["updated"], 1)
        self.assertEqual(result["number_hit_count"], 1)
        self.assertEqual(result["zodiac_hit_count"], 1)
        self.assertEqual(result["latest"][0]["issue"], 2026364)

        saved = engine.load_predictions()[0]
        self.assertTrue(saved["checked"])
        self.assertEqual(saved["actual_special"], 7)
        self.assertTrue(saved["hit"])
        self.assertTrue(saved["audit"]["zodiac_hit"])

        second = service.audit_predictions()
        self.assertEqual(second["checked"], 1)
        self.assertEqual(second["updated"], 0)

    def test_audit_rejects_wrong_count_duplicate_or_out_of_range_numbers(self):
        draw = self._draw(2026364, "2026-12-30", 7)
        engine.save_history([draw])
        bad = self._prediction(2026364, "2026-12-30", 7)
        bad["numbers"] = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11]
        engine.save_predictions([bad])
        result = service.audit_predictions()
        self.assertEqual(result["checked"], 0)
        self.assertEqual(result["invalid_prediction_count"], 1)

        bad["numbers"] = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 50]
        engine.save_predictions([bad])
        result = service.audit_predictions()
        self.assertEqual(result["checked"], 0)
        self.assertEqual(result["invalid_prediction_count"], 1)

    def test_audit_excludes_duplicate_forecasts_for_same_issue(self):
        draw = self._draw(2026364, "2026-12-30", 7)
        engine.save_history([draw])
        first = self._prediction(2026364, "2026-12-30", 7)
        second = self._prediction(2026364, "2026-12-30", 7)
        second["created_at"] = "later"
        engine.save_predictions([first, second])

        result = service.audit_predictions()
        self.assertEqual(result["checked"], 0)
        self.assertEqual(result["duplicate_issue_count"], 1)
        self.assertEqual(result["duplicate_issues"], [2026364])


    def test_remote_update_reports_skipped_issue_numbers_without_fabricating_draws(self):
        local = self._draw(2026362, "2026-12-28", 7)
        remote = [
            local,
            self._draw(2026365, "2026-12-31", 8),
        ]
        engine.save_history([local])
        engine.AUTO_LAST_SOURCE_URL = "https://example.invalid/verified-draws.json"
        with patch.object(engine, "experiment", return_value=(False, None)):
            result = engine.auto_update_history(
                [local], fetcher=lambda: (remote, "c" * 64))
        self.assertEqual(result["added"], 1)
        self.assertEqual([r["issue"] for r in engine.load_history()],
                         [2026362, 2026365])
        self.assertEqual(result["issue_gaps"], [{
            "after_issue": 2026362, "expected_issue": 2026363,
            "actual_issue": 2026365, "missing_count": 2,
        }])

    def test_issue_gap_check_accepts_year_rollover_when_consecutive(self):
        previous = self._draw(2026365, "2026-12-31")
        next_row = self._draw(2027001, "2027-01-01")
        self.assertEqual(engine.detect_issue_gaps(previous, [next_row]), [])

    def test_remote_update_is_idempotent_and_quarantines_conflicts_without_rewriting_local_draws(self):
        local = self._draw(2026363, "2026-12-29", 7)
        conflicting_same_day = self._draw(2026363, "2026-12-29", 8)
        next_draw = self._draw(2026364, "2026-12-30", 9)
        engine.save_history([local])
        engine.ledger_add({"type": "test_marker", "value": "must remain unchanged"})
        with open(engine.LEDGER, "rb") as stream:
            ledger_before = stream.read()
        with open(engine.LEDGER + ".head", "rb") as stream:
            head_before = stream.read()

        def fixed_remote_source():
            engine.AUTO_LAST_SOURCE_URL = "https://example.invalid/verified-draws.json"
            return [conflicting_same_day, next_draw], "a" * 64

        first = engine.auto_update_history(engine.load_history(), fetcher=fixed_remote_source)
        self.assertEqual(first["added"], 1)
        self.assertEqual(len(first["conflicts"]), 1)
        saved = engine.load_history()
        self.assertEqual([row["issue"] for row in saved], [2026363, 2026364])
        self.assertEqual(saved[0]["special"], 7)
        self.assertEqual(saved[1]["special"], 9)

        second = engine.auto_update_history(engine.load_history(), fetcher=fixed_remote_source)
        self.assertEqual(second["added"], 0)
        self.assertEqual(second["total"], 2)
        self.assertEqual(len(second["conflicts"]), 1)
        self.assertEqual(engine.load_history(), saved)
        with open(engine.LEDGER, "rb") as stream:
            self.assertEqual(stream.read(), ledger_before)
        with open(engine.LEDGER + ".head", "rb") as stream:
            self.assertEqual(stream.read(), head_before)

        with open(engine.AUTO_CONFLICT_FILE, "r", encoding="utf-8") as stream:
            conflict_report = json.load(stream)
        self.assertEqual(conflict_report["count"], 1)
        with open(engine.AUTO_META_FILE, "r", encoding="utf-8") as stream:
            sync_meta = json.load(stream)
        self.assertEqual(sync_meta["source_sha256"], "a" * 64)
        self.assertEqual(sync_meta["latest_issue"], 2026364)

    def test_end_to_end_sync_settles_previous_and_saves_next_forecast(self):
        previous_draw = self._draw(2026363, "2026-12-29", 9)
        settled_draw = self._draw(2026364, "2026-12-30", 7)
        engine.save_history([previous_draw])
        previous_prediction = self._prediction(2026364, "2026-12-30", 7)
        engine.save_predictions([previous_prediction])

        next_prediction = self._prediction(2026365, "2026-12-31", 11)

        def fake_make(rows):
            saved = engine.load_predictions()
            saved.append(next_prediction)
            engine.save_predictions(saved)
            return next_prediction

        remote_rows = [previous_draw, settled_draw]
        engine.AUTO_LAST_SOURCE_URL = "https://example.invalid/verified-draws.json"
        with patch.object(engine, "fetch_remote_draws",
                          return_value=(remote_rows, "b" * 64)), \
             patch.object(engine, "make_auto_prediction", side_effect=fake_make):
            result = service.sync_remote_data()

        self.assertTrue(result["ok"])
        self.assertEqual(result["added"], 1)
        self.assertEqual(result["latest_issue"], 2026364)
        self.assertEqual(result["audit"]["checked"], 1)
        self.assertEqual(result["audit"]["number_hit_count"], 1)
        self.assertTrue(result["prediction"]["ok"])
        self.assertTrue(result["prediction"]["generated"])
        self.assertEqual(result["prediction"]["issue"], 2026365)

        saved = engine.load_predictions()
        self.assertEqual(len(saved), 2)
        settled = next(item for item in saved if engine.pred_issue(item) == 2026364)
        generated = next(item for item in saved if engine.pred_issue(item) == 2026365)
        self.assertTrue(settled["checked"])
        self.assertEqual(settled["audit"]["actual_special"], 7)
        self.assertTrue(settled["audit"]["number_hit"])
        self.assertEqual(generated["numbers"], next_prediction["numbers"])
        self.assertEqual([row["issue"] for row in engine.load_history()],
                         [2026363, 2026364])

    def test_sync_failure_does_not_audit_or_generate_prediction(self):
        with patch.object(engine, "auto_update_history", side_effect=RuntimeError("remote source unavailable")), \
             patch.object(service, "audit_predictions") as audit, \
             patch.object(service, "generate_next_prediction") as prediction:
            result = json.loads(service.sync_json())
        self.assertFalse(result["ok"])
        self.assertIn("remote source unavailable", result["message"])
        audit.assert_not_called()
        prediction.assert_not_called()


    def test_remote_draw_parser_rejects_fractional_and_boolean_numbers_before_coercion(self):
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

        base = {
            "issue": 2027001, "date": "2027-01-01",
            "numbers": [1, 2, 3, 4, 5, 6], "special": 7,
        }
        invalid_items = []
        fractional_main = dict(base)
        fractional_main["numbers"] = [1, 2, 3, 4, 5.5, 6]
        invalid_items.append(fractional_main)
        fractional_special = dict(base)
        fractional_special["special"] = 7.5
        invalid_items.append(fractional_special)
        boolean_main = dict(base)
        boolean_main["numbers"] = [1, 2, 3, 4, 5, True]
        invalid_items.append(boolean_main)
        boolean_special = dict(base)
        boolean_special["special"] = True
        invalid_items.append(boolean_special)

        for item in invalid_items:
            raw = json.dumps([item]).encode("utf-8")
            with self.subTest(item=item), patch.object(
                    engine.urllib.request, "urlopen", return_value=FakeResponse(raw)):
                with self.assertRaisesRegex(RuntimeError, "无法按整数解析"):
                    engine.fetch_remote_draws(url="https://example.invalid/draws.json")

    def test_remote_draw_parser_accepts_integral_float_compatibility_values(self):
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

        payload = [{
            "issue": 2027001.0, "date": "2027-01-01",
            "numbers": [1.0, 2.0, 3.0, 4.0, 5.0, 6.0], "special": 7.0,
        }]
        raw = json.dumps(payload).encode("utf-8")
        with patch.object(engine.urllib.request, "urlopen", return_value=FakeResponse(raw)):
            rows, digest = engine.fetch_remote_draws(url="https://example.invalid/draws.json")
        self.assertEqual(rows[0]["issue"], 2027001)
        self.assertEqual(rows[0]["main"], [1, 2, 3, 4, 5, 6])
        self.assertEqual(rows[0]["special"], 7)
        self.assertEqual(len(digest), 64)


    def test_audit_keeps_number_settlement_when_actual_draw_date_is_missing(self):
        draw = self._draw(2026364, "", 7)
        engine.save_history([draw])
        pred = self._prediction(2026364, "2026-12-30", 7)
        engine.save_predictions([pred])

        result = service.audit_predictions()
        self.assertEqual(result["checked"], 1)
        self.assertEqual(result["number_hit_count"], 1)
        self.assertEqual(result["zodiac_checked_count"], 0)
        self.assertEqual(result["zodiac_unavailable_count"], 1)
        self.assertIsNone(result["zodiac_hit_rate"])
        self.assertIsNone(result["latest"][0]["zodiac_hit"])
        saved = engine.load_predictions()[0]
        self.assertTrue(saved["audit"]["number_hit"])
        self.assertIsNone(saved["audit"]["zodiac_hit"])

    def test_prediction_service_requires_real_date_on_latest_draw(self):
        engine.save_history([self._draw(2026363, "", 7)])
        result = service.generate_next_prediction()
        self.assertFalse(result["ok"])
        self.assertFalse(result["generated"])
        self.assertIn("开奖日期缺失", result["message"])

    def test_prediction_service_preserves_but_rejects_malformed_existing_forecast(self):
        engine.save_history([self._draw(2026363, "2026-12-29", 7)])
        bad = self._prediction(2026364, "2026-12-30", 7)
        bad["numbers"] = [1, 2, 3]
        engine.save_predictions([bad])

        result = service.generate_next_prediction()
        self.assertFalse(result["ok"])
        self.assertTrue(result["existing"])
        self.assertIn("格式校验失败", result["message"])
        self.assertEqual(engine.load_predictions(), [bad])

    def test_sync_audit_failure_blocks_new_prediction_but_reports_sync_success(self):
        sync_result = {
            "added": 0, "total": 1, "latest_issue": 2026363,
            "remote_records": 1, "source_url": "https://example.invalid",
            "source_hash": "a" * 64, "conflicts": [],
            "history_audit": {"overlap_dates": 1, "number_conflict_count": 0,
                              "local_only_date_count": 0, "remote_only_date_count": 0},
        }
        with patch.object(engine, "auto_update_history", return_value=sync_result), \
             patch.object(service, "audit_predictions", side_effect=RuntimeError("audit state invalid")), \
             patch.object(service, "generate_next_prediction") as prediction:
            result = service.sync_remote_data()
        self.assertTrue(result["ok"])
        self.assertFalse(result["audit"]["ok"])
        self.assertFalse(result["prediction"]["ok"])
        prediction.assert_not_called()



    def test_import_rejects_impossible_issue_sequence_without_writing(self):
        row = self._draw(2026366, "2027-01-01")
        result = service.import_payload(json.dumps([row]), "history.json")
        self.assertFalse(result["ok"])
        self.assertEqual([], engine.load_history())
        self.assertIn("期号", result["message"])

    def test_legacy_short_issue_at_year_end_requires_conversion(self):
        rows = [self._draw(365, "2026-12-31")]
        with self.assertRaisesRegex(ValueError, "转换为完整YYYYNNN"):
            engine.next_issue_id(rows)

if __name__ == "__main__":
    unittest.main(verbosity=2)
