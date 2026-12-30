# -*- coding: utf-8 -*-
"""Android-facing service layer for the V3.3.3 engine."""
import csv
import io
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
    join = lambda name: os.path.join(path, name)
    engine.BASE_DIR = path
    # Preserve the engine's legacy V3.2 history migration path.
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
    """Validate dates and issue sequences within each YYYYNNN year; never compare raw 7-digit IDs."""
    try:
        rows = _load()
        by_year = {}
        format_errors = []
        for row in rows:
            issue = int(row["issue"])
            date = engine.parse_date(row.get("date"))
            if issue >= 1000000:
                year, seq = divmod(issue, 1000)
                by_year.setdefault(year, set()).add(seq)
                if date and date.year != year:
                    format_errors.append("%s期号年份与开奖日期年份不一致" % issue)
            else:
                # Legacy short issue IDs cannot safely be compared with YYYYNNN sequences.
                continue
        missing = []
        for year, seqs in sorted(by_year.items()):
            if seqs:
                missing.extend(year * 1000 + n for n in range(min(seqs), max(seqs) + 1)
                               if n not in seqs)
        date_errors = engine.check_dates(rows)
        errors = date_errors + format_errors
        return {"ok": not errors and not missing, "records": len(rows),
                "missing_issues": missing[:100], "missing_issue_count": len(missing),
                "date_errors": errors[:100], "date_error_count": len(errors),
                "checked_rule": "按年份拆分YYYYNNN期号，只检查该年已有记录范围内的中间缺号；不把跨年数字差当作缺期",
                "message": ("数据检查通过：未发现日期/期号异常或中间缺号" if not errors and not missing else ("发现中间缺号，请对照官方历史开奖核实" if missing and not errors else "发现日期或期号异常，请核对原始开奖来源"))}
    except Exception as exc:
        return {"ok": False, "records": 0, "missing_issues": [],
                "missing_issue_count": 0, "date_errors": [str(exc)],
                "date_error_count": 1, "message": str(exc)}

def get_statistics():
    rows = _load()
    specials = [int(r["special"]) for r in rows]
    total = len(specials)
    counts = {n: specials.count(n) for n in range(1, 50)}
    gaps = {}
    for n in range(1, 50):
        gap = 0
        for value in reversed(specials):
            if value == n:
                break
            gap += 1
        gaps[n] = gap
    expected = total / 49.0 if total else 0.0
    freq = [{"number": n, "count": counts[n],
             "percent": round(counts[n] / max(1, total) * 100, 2),
             "expected_count": round(expected, 2),
             "difference_from_expected": round(counts[n] - expected, 2)}
            for n in range(1, 50)]
    top = sorted(freq, key=lambda x: (-x["count"], x["number"]))[:12]
    cold = sorted(freq, key=lambda x: (x["count"], x["number"]))[:12]
    omission = [{"number": n, "gap": gaps[n]} for n in
                sorted(gaps, key=lambda x: (-gaps[x], x))[:12]]
    return {"records": total, "scope": "仅统计每期开奖的特码；不包含6个平码",
            "theoretical_model": "假设49个特码等概率，单个号码理论概率为1/49=2.04%",
            "expected_count_per_number": round(expected, 2),
            "frequency_top12": top, "frequency_bottom12": cold,
            "omission_top12": omission,
            "random_12_pick_reference_percent": round(engine.RANDOM_BASE * 100, 2),
            "interpretation": [
                "出现次数=该号码作为特码出现的历史次数；频率%=次数÷样本期数。",
                "理论期望次数=样本期数÷49；差值为实际次数减理论期望，不是预测分数。",
                "当前遗漏=从最新一期往回数，该号码连续多少期没有作为特码出现；刚开出则为0。",
                "频率高低和当前遗漏只描述历史，不代表下一期更容易或更不容易开出。",
                "12码随机参考约24.49%，仅用于比较随机选12个号码命中特码的理论基准。"
            ]}

def _canonical_import_row(item, index):
    if not isinstance(item, dict):
        raise ValueError("第%s行不是有效记录" % index)
    # Accept the engine's native JSON keys and common CSV/Chinese headings.
    src = {str(k).strip().lower().replace(" ", ""): v for k, v in item.items()}
    def pick(*keys):
        for key in keys:
            k = key.lower().replace(" ", "")
            if k in src and src[k] not in (None, ""):
                return src[k]
        return None
    issue = pick("issue", "期号", "开奖期号")
    date = pick("date", "开奖日期", "日期")
    special = pick("special", "特码", "特别号码")
    main = pick("main", "numbers", "平码", "正码")
    if main is None:
        main = [pick("main%s" % n, "平码%s" % n, "正码%s" % n) for n in range(1, 7)]
    if any(x is None for x in main) if isinstance(main, (list, tuple)) else False:
        raise ValueError("第%s行缺少6个平码" % index)
    normalized = engine.normalize_record({"issue": issue, "date": date,
                                          "main": main, "special": special})
    if normalized is None:
        raise ValueError("第%s行期号或号码无法解析" % index)
    if not engine.parse_date(normalized.get("date")):
        raise ValueError("第%s行开奖日期格式错误或缺失" % index)
    engine.validate_record(normalized)
    return normalized

def _parse_import_payload(payload, filename):
    text = str(payload)
    if not text.strip():
        raise ValueError("文件内容为空")
    if len(text.encode("utf-8")) > 10 * 1024 * 1024:
        raise ValueError("文件超过10MB，请拆分后导入")
    name = str(filename or "").lower()
    if name.endswith(".json") or text.lstrip().startswith(("[", "{")):
        raw = json.loads(text)
        if isinstance(raw, dict):
            raw = raw.get("records", raw.get("data", raw))
            if isinstance(raw, dict):
                raw = list(raw.values())
        if not isinstance(raw, list):
            raise ValueError("JSON必须是记录数组，或包含records/data数组")
        source_rows = raw
    else:
        reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
        if not reader.fieldnames:
            raise ValueError("CSV缺少表头")
        source_rows = list(reader)
    if not source_rows:
        raise ValueError("文件中没有可导入的记录")
    if len(source_rows) > 20000:
        raise ValueError("单次最多导入20000期")
    return [_canonical_import_row(row, i) for i, row in enumerate(source_rows, 1)]

def import_payload(payload, filename=""):
    """Validate all rows first, then merge atomically without overwriting conflicts."""
    _ready()
    try:
        incoming = _parse_import_payload(payload, filename)
        incoming.sort(key=lambda r: r["issue"])
        incoming_issues = [r["issue"] for r in incoming]
        if len(incoming_issues) != len(set(incoming_issues)):
            raise ValueError("导入文件内部存在重复期号，已取消整批导入")
        existing = _load()
        merged = {int(r["issue"]): dict(r) for r in existing}
        added = 0
        skipped = 0
        for row in incoming:
            issue = int(row["issue"])
            if issue in merged:
                old = merged[issue]
                same = (old["main"] == row["main"] and int(old["special"]) == int(row["special"])
                        and str(old.get("date", "")) == str(row.get("date", "")))
                if not same:
                    raise ValueError("第%s期与本地记录冲突；未写入任何新数据" % issue)
                skipped += 1
            else:
                merged[issue] = row
                added += 1
        result = sorted(merged.values(), key=lambda r: r["issue"])
        date_errors = engine.check_dates(result)
        if date_errors:
            raise ValueError("合并后日期检查未通过：" + "；".join(date_errors[:5]) + "；整批未写入")
        if added:
            engine.save_history(result)
        return {"ok": True, "added": added, "skipped": skipped,
                "total": len(result), "latest_issue": result[-1]["issue"] if result else None,
                "message": "导入完成：新增%s期，重复跳过%s期" % (added, skipped)}
    except Exception as exc:
        return {"ok": False, "added": 0, "skipped": 0,
                "message": str(exc) + "；原有历史数据未被覆盖"}

def _json_call(method, *args):
    try:
        return json.dumps(globals()[method](*args), ensure_ascii=False)
    except Exception as exc:
        return json.dumps({"ok": False, "message": str(exc)}, ensure_ascii=False)

def status_json(): return _json_call("get_status")
def recent_json(limit=30): return _json_call("get_recent_records", limit)
def validation_json(): return _json_call("validate_data")
def statistics_json(): return _json_call("get_statistics")
def import_json(payload, filename=""): return _json_call("import_payload", payload, filename)


def sync_remote_data():
    """Fetch official source and merge verified draws; never auto-create a prediction."""
    _ready()
    result = engine.auto_update_history(_load())
    audit = audit_predictions()
    prediction = generate_next_prediction()
    history_audit = result.get("history_audit", {})
    return {"ok": True, "added": result["added"], "total": result["total"],
            "latest_issue": result["latest_issue"],
            "remote_records": result.get("remote_records", 0),
            "source": engine.AUTO_SOURCE_NAME, "source_url": result.get("source_url"),
            "source_sha256": result.get("source_hash"),
            "conflicts": len(result.get("conflicts", [])),
            "history_audit": history_audit,
            "audit": audit, "prediction": prediction,
            "message": "联网读取成功；新增%s期；历史重叠核对%s条，号码冲突%s条；本地单边日期%s条、远程单边日期%s条（需结合数据源覆盖范围判断）" %
                       (result["added"], history_audit.get("overlap_dates", 0),
                        history_audit.get("number_conflict_count", 0),
                        history_audit.get("local_only_date_count", 0),
                        history_audit.get("remote_only_date_count", 0))}

def get_model_status():
    rows = _load()
    if len(rows) < 70:
        return {"ok": True, "records": len(rows), "trained": [],
                "models": ["RandomForest", "ExtraTrees", "GradientBoosting", "LogisticRegression"],
                "message": "历史样本不足70期，尚未运行机器学习训练"}
    detail, message = engine.ml_component_scores(rows)
    names = ["RandomForest", "ExtraTrees", "GradientBoosting", "LogisticRegression"]
    return {"ok": True, "records": len(rows), "trained": list(detail.keys()),
            "models": [{"name": n, "status": "训练成功" if n in detail else "未成功"}
                       for n in names], "message": message}

def get_learning_status():
    _ready()
    candidate = os.path.isfile(engine.CANDIDATE_FILE)
    research = os.path.isfile(engine.RESEARCH_FILE)
    evaluation_path = os.path.join(_DATA_DIR, "candidate_evaluation_v33.json")
    evaluation = os.path.isfile(evaluation_path)
    meta = {}
    if os.path.isfile(engine.AUTO_META_FILE):
        try:
            with open(engine.AUTO_META_FILE, "r", encoding="utf-8") as f:
                meta = json.load(f)
        except Exception:
            meta = {}
    return {"ok": True, "candidate_ready": candidate, "research_report": research,
            "candidate_evaluated": evaluation,
            "last_sync": meta.get("synced_at"), "latest_remote_issue": meta.get("latest_issue"),
            "message": "学习模块可用；候选权重必须经评估和人工批准才可生效"}

def sync_json(): return _json_call("sync_remote_data")
def model_status_json(): return _json_call("get_model_status")
def learning_status_json(): return _json_call("get_learning_status")


def audit_predictions():
    """Settle saved forecasts against verified draws, without trusting cached hit flags."""
    _ready()
    rows = _load()
    by_issue = {int(row['issue']): row for row in rows}
    predictions = engine.load_predictions()
    changed, results = 0, []
    for pred in predictions:
        issue = engine.pred_issue(pred)
        if issue is None or issue not in by_issue:
            continue
        actual = by_issue[issue]
        numbers = pred.get('numbers', pred.get('12码', []))
        zodiacs = pred.get('zodiacs', pred.get('6特肖', []))
        if not isinstance(numbers, list) or not numbers:
            continue
        hits = sorted(set(int(n) for n in numbers) & {int(actual['special'])})
        actual_zodiac = engine.zodiac_for_number(int(actual['special']), actual.get('date'))
        zodiac_hit = actual_zodiac in zodiacs if isinstance(zodiacs, list) else False
        audit = {'checked': True, 'actual_special': int(actual['special']),
                 'number_hit': bool(hits), 'hit_numbers': hits,
                 'actual_zodiac': actual_zodiac, 'zodiac_hit': bool(zodiac_hit)}
        if pred.get('audit') != audit:
            pred['audit'] = audit
            pred['checked'] = True
            pred['actual_special'] = int(actual['special'])
            pred['hit'] = bool(hits)
            changed += 1
        results.append({'issue': issue, 'actual_special': int(actual['special']),
                        'hit_numbers': hits, 'number_hit': bool(hits),
                        'predicted_zodiacs': zodiacs, 'actual_zodiac': actual_zodiac,
                        'zodiac_hit': bool(zodiac_hit)})
    if changed:
        engine.save_predictions(predictions)
    total = len(results)
    nh = sum(1 for x in results if x['number_hit'])
    zh = sum(1 for x in results if x['zodiac_hit'])
    return {'ok': True, 'checked': total, 'updated': changed,
            'number_hit_count': nh, 'number_hit_rate': round(nh / total * 100, 2) if total else None,
            'zodiac_hit_count': zh, 'zodiac_hit_rate': round(zh / total * 100, 2) if total else None,
            'latest': results[-10:],
            'message': '已按真实开奖核对历史预测' if total else '尚无可核对的已开奖预测'}

def generate_next_prediction():
    """Create the next forecast once; distinguish a new record from an existing one."""
    _ready()
    rows = _load()
    if not rows:
        return {'ok': False, 'generated': False, 'message': '没有历史开奖数据，不能生成预测'}
    try:
        active, _ = engine.experiment()
    except Exception as exc:
        return {'ok': False, 'generated': False,
                'message': '盲测台账检查异常，已停止生成预测：' + str(exc)}
    if active:
        return {'ok': False, 'generated': False,
                'message': '检测到进行中的盲测；为保护盲测记录，普通预测暂不自动生成'}

    target_issue = max(int(row['issue']) for row in rows) + 1
    saved = engine.load_predictions()
    existing = next((p for p in reversed(saved)
                     if engine.pred_issue(p) == target_issue), None)
    if existing is not None:
        return {'ok': True, 'generated': False, 'existing': True,
                'issue': engine.pred_issue(existing), 'date': existing.get('date'),
                'numbers': existing.get('numbers', existing.get('12码', [])),
                'zodiacs': existing.get('zodiacs', existing.get('6特肖', [])),
                'model': existing.get('model'),
                'message': '下一期已有预测记录，本次保留原记录，没有重新生成或覆盖'}

    import contextlib, io
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        rec = engine.make_auto_prediction(rows)
    if not rec:
        return {'ok': True, 'generated': False, 'existing': False,
                'message': '当前不在下一期开奖预测窗口，未生成过期预测'}
    if not isinstance(rec, dict) or engine.pred_issue(rec) != target_issue:
        return {'ok': False, 'generated': False,
                'message': '预测引擎返回记录格式或目标期号异常，未确认生成成功'}

    saved_after = engine.load_predictions()
    persisted = any(engine.pred_issue(p) == target_issue for p in saved_after)
    if not persisted:
        return {'ok': False, 'generated': False,
                'message': '预测引擎返回了结果，但本地预测记录未确认保存成功'}
    return {'ok': True, 'generated': True, 'existing': False,
            'issue': target_issue, 'date': rec.get('date'),
            'numbers': rec.get('numbers', rec.get('12码', [])),
            'zodiacs': rec.get('zodiacs', rec.get('6特肖', [])),
            'model': rec.get('model'),
            'message': '已生成并确认保存下一期六肖十二码'}

def prediction_json(): return _json_call('generate_next_prediction')
def audit_predictions_json(): return _json_call('audit_predictions')
