# -*- coding: utf-8 -*-
"""Android-facing, read-only service layer for the V3.3.3 engine."""
import json
import os
import lottery_v33_3 as engine

_DATA_DIR = None

def initialize(data_dir):
    """Bind every runtime artifact to Android's app-private files directory."""
    global _DATA_DIR
    path = os.path.abspath(str(data_dir))
    os.makedirs(path, exist_ok=True)
    engine.set_dir(path)
    # Rebind all V3.3.3 runtime paths, including paths omitted by legacy set_dir().
    join = lambda name: os.path.join(path, name)
    engine.BASE_DIR = path
    # Preserve the engine migration rule: prefer legacy V3.2 history when present.
    engine.HISTORY_FILE = join("lottery_history_v33.json")
    engine.PRED_FILE = join("prediction_records_v33.json")
    engine.CONFIG_FILE = join("system_config_v33.json")
    engine.WEIGHTS_FILE = join("weights_official.json")
    engine.REPORT_FILE = join("model_audit_report_v33.json")
    engine.BACKUP_DIR = join("lottery_backup_v33")
    engine.BAYES_REPORT_FILE = join("bayes_research_report_v33.json")
    engine.V3_AUTO_REPORT_FILE = join("auto_learning_report_v33.json")
    engine.AUTO_META_FILE = join("auto_data_source_v333.json")
    engine.AUTO_CONFLICT_FILE = join("auto_data_conflicts_v333.json")
    engine.RESEARCH_FILE = join("weights_research.json")
    engine.CANDIDATE_FILE = join("weights_candidate.json")
    engine.LEDGER = join("blind_ledger.jsonl")
    _DATA_DIR = path
    return get_status()

def _ready():
    if _DATA_DIR is None:
        raise RuntimeError("服务尚未初始化")

def _load():
    _ready()
    return engine.load_history()

def get_status():
    _ready()
    try:
        rows = _load()
        return {"ok": True, "version": "V3.3.3", "records": len(rows),
                "latest_issue": rows[-1]["issue"] if rows else None,
                "message": "历史数据读取正常" if rows else "暂无历史数据，请先导入开奖数据"}
    except Exception as exc:
        return {"ok": False, "version": "V3.3.3", "records": 0,
                "latest_issue": None, "message": str(exc)}

def get_recent_records(limit=30):
    rows = _load()
    count = max(1, min(200, int(limit)))
    return [{"issue": r["issue"], "date": r.get("date", ""),
             "main": [int(n) for n in r["main"]], "special": int(r["special"])}
            for r in rows[-count:]][::-1]

def validate_data():
    try:
        rows = _load()
        missing = []
        if rows:
            present = {r["issue"] for r in rows}
            missing = [n for n in range(min(present), max(present) + 1) if n not in present]
        date_errors = engine.check_dates(rows)
        return {"ok": not date_errors, "records": len(rows),
                "missing_issues": missing[:100], "missing_issue_count": len(missing),
                "date_errors": date_errors[:100], "date_error_count": len(date_errors),
                "message": "数据检查通过" if not date_errors else "发现日期问题，请检查"}
    except Exception as exc:
        return {"ok": False, "records": 0, "missing_issues": [],
                "missing_issue_count": 0, "date_errors": [str(exc)],
                "date_error_count": 1, "message": str(exc)}

def get_statistics():
    rows = _load()
    specials = [int(r["special"]) for r in rows]
    counts = {n: specials.count(n) for n in range(1, 50)}
    gaps = {}
    for n in range(1, 50):
        gap = 0
        for value in reversed(specials):
            if value == n:
                break
            gap += 1
        gaps[n] = gap
    return {"records": len(rows),
            "frequency_top12": [{"number": n, "count": counts[n],
                                 "percent": round(counts[n] / max(1, len(specials)) * 100, 2)}
                                for n in sorted(range(1, 50), key=lambda x: (-counts[x], x))[:12]],
            "omission_top12": [{"number": n, "gap": gaps[n]}
                               for n in sorted(gaps, key=lambda x: (-gaps[x], x))[:12]],
            "random_12_pick_reference_percent": round(engine.RANDOM_BASE * 100, 2)}

def _json_call(method, *args):
    try:
        return json.dumps(globals()[method](*args), ensure_ascii=False)
    except Exception as exc:
        return json.dumps({"ok": False, "message": str(exc)}, ensure_ascii=False)

def status_json(): return _json_call("get_status")
def recent_json(limit=30): return _json_call("get_recent_records", limit)
def validation_json(): return _json_call("validate_data")
def statistics_json(): return _json_call("get_statistics")
