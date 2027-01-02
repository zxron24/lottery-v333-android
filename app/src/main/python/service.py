# -*- coding: utf-8 -*-
"""Android-facing service layer for the V3.3.3 engine."""
import base64
import csv
import hashlib
import io
import json
import math
import os
import shutil
import stat
import tempfile
import threading
import zipfile
from functools import wraps
import lottery_v33_3 as engine

_DATA_DIR = None
_DATA_LOCK = threading.RLock()


def _synchronized(function):
    @wraps(function)
    def wrapped(*args, **kwargs):
        with _DATA_LOCK:
            return function(*args, **kwargs)
    return wrapped


def _write_restore_journal(staging, journal):
    path = os.path.join(staging, "journal.json")
    temporary = path + ".tmp"
    with open(temporary, "w", encoding="utf-8") as stream:
        json.dump(journal, stream, ensure_ascii=False, sort_keys=True)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)
    try:
        fd = os.open(staging, os.O_RDONLY)
        try: os.fsync(fd)
        finally: os.close(fd)
    except OSError:
        pass


def _rollback_restore(data_dir, staging, journal):
    errors = []
    for operation in reversed(journal.get("operations", [])):
        name = operation.get("path")
        if not isinstance(name, str) or not name or name.startswith("/") or "\\" in name or any(
                part in ("", ".", "..") for part in name.split("/")):
            errors.append("恢复日志包含非法路径")
            continue
        destination = os.path.join(data_dir, *name.split("/"))
        if os.path.commonpath([data_dir, os.path.abspath(destination)]) != data_dir:
            errors.append("恢复日志目标路径越界：" + name)
            continue
        try:
            if operation.get("existed") is True:
                old_path = os.path.join(staging, "old", *name.split("/"))
                if not os.path.isfile(old_path):
                    errors.append("回滚副本缺失：" + name)
                    continue
                os.makedirs(os.path.dirname(destination), exist_ok=True)
                # Keep the original recovery copy until every rollback operation
                # has completed; a repeated recovery must remain idempotent.
                temporary = old_path + ".rollback"
                shutil.copy2(old_path, temporary)
                os.replace(temporary, destination)
            elif operation.get("existed") is False:
                if os.path.lexists(destination):
                    if os.path.islink(destination) or not os.path.isfile(destination):
                        errors.append("新文件回滚目标不是普通文件：" + name)
                        continue
                    os.remove(destination)
            else:
                errors.append("恢复日志缺少原文件状态：" + name)
        except Exception as exc:
            errors.append("%s：%s" % (name, exc))
    return errors


def _quarantine_staging(data_dir, staging):
    """Restore missing originals without overwriting, then preserve the whole staging tree."""
    old = os.path.join(staging, "old")
    if os.path.isdir(old):
        for root, _, names in os.walk(old):
            for name in names:
                source = os.path.join(root, name)
                destination = os.path.join(data_dir, os.path.relpath(source, old))
                if not os.path.islink(source) and not os.path.lexists(destination):
                    os.makedirs(os.path.dirname(destination), exist_ok=True)
                    shutil.copy2(source, destination)
    holder = os.path.join(data_dir, "restore_quarantine")
    os.makedirs(holder, exist_ok=True)
    target = os.path.join(holder, os.path.basename(staging).lstrip("."))
    if os.path.lexists(target):
        target += "_" + hashlib.sha256(staging.encode("utf-8")).hexdigest()[:8]
    os.rename(staging, target)


def _recover_incomplete_restores(data_dir):
    for entry in sorted(os.listdir(data_dir)):
        if not entry.startswith(".lottery_restore_"):
            continue
        staging = os.path.join(data_dir, entry)
        if os.path.islink(staging) or not os.path.isdir(staging):
            raise RuntimeError("发现异常恢复暂存路径，已停止启动：" + staging)
        journal_path = os.path.join(staging, "journal.json")
        if not os.path.isfile(journal_path):
            # A crash before journal creation cannot have replaced live files.
            # Preserve the staging tree in quarantine and allow normal startup.
            _quarantine_staging(data_dir, staging)
            continue
        try:
            with open(journal_path, "r", encoding="utf-8") as stream:
                journal = json.load(stream)
        except Exception as exc:
            raise RuntimeError("恢复日志无法读取，暂存目录已保留：" + staging) from exc
        if not isinstance(journal, dict) or not isinstance(journal.get("operations"), list):
            raise RuntimeError("恢复日志格式异常，暂存目录已保留：" + staging)
        if journal.get("state") == "committed":
            shutil.rmtree(staging)
            continue
        if journal.get("state") != "applying":
            raise RuntimeError("恢复日志状态未知，暂存目录已保留：" + staging)
        errors = _rollback_restore(data_dir, staging, journal)
        if errors:
            raise RuntimeError("检测到未完成恢复且自动回滚失败；暂存目录已保留：" +
                               staging + "；" + " | ".join(errors))
        shutil.rmtree(staging)


def _validate_staged_payloads(stage_files, entries):
    for name in entries:
        if name.startswith("legacy_archive/"):
            continue  # Preserved legacy source files are hash/size checked, not interpreted.
        base = os.path.basename(name)
        full = os.path.join(stage_files, *name.split("/"))
        if base in ("lottery_history_v33.json", "lottery_history_v32.json", "lottery_history.json"):
            try:
                with open(full, "r", encoding="utf-8-sig") as stream:
                    raw = json.load(stream)
                rows = raw.get("records") if isinstance(raw, dict) and isinstance(raw.get("records"), list) else (
                    list(raw.values()) if isinstance(raw, dict) else raw)
                if not isinstance(rows, list):
                    raise ValueError("历史必须是记录列表")
                seen_issues = set()
                for index, item in enumerate(rows, 1):
                    record = engine.normalize_record(item)
                    if record is None:
                        raise ValueError("第%s条记录无法解析" % index)
                    engine.validate_record(record)
                    problem = engine.issue_problem(record)
                    if not problem and record["issue"] >= 1000000 and not engine.parse_date(record.get("date")):
                        problem = "完整期号缺少有效开奖日期"
                    if problem:
                        raise ValueError("第%s条期号无效：%s" % (index, problem))
                    if record["issue"] in seen_issues:
                        raise ValueError("历史存在重复期号：%s" % record["issue"])
                    seen_issues.add(record["issue"])
            except Exception as exc:
                raise ValueError("备份历史内容无效：" + name + "；" + str(exc)) from exc
        elif base in ("weights_official.json", "model_weights_v32.json"):
            try:
                with open(full, "r", encoding="utf-8-sig") as stream:
                    raw = json.load(stream)
                if not isinstance(raw, dict):
                    raise ValueError("权重必须是JSON对象")
                weights = raw.get("weights", raw)
                if not isinstance(weights, dict):
                    raise ValueError("缺少weights对象")
                effective = []
                for key in engine.DEFAULT_WEIGHTS:
                    value = weights.get(key, engine.DEFAULT_WEIGHTS[key])
                    if isinstance(value, bool) or not isinstance(value, (int, float)):
                        raise ValueError("权重%s不是数值" % key)
                    if not math.isfinite(float(value)) or float(value) < 0:
                        raise ValueError("权重%s无效" % key)
                    effective.append(float(value))
                if not any(effective):
                    raise ValueError("权重总和必须大于0")
            except Exception as exc:
                raise ValueError("备份权重内容无效：" + name + "；" + str(exc)) from exc
        elif base in ("prediction_records_v33.json", "prediction_records_v32.json"):
            try:
                with open(full, "r", encoding="utf-8-sig") as stream:
                    predictions = json.load(stream)
                if isinstance(predictions, dict) and isinstance(predictions.get("records"), list):
                    predictions = predictions["records"]
                elif isinstance(predictions, dict):
                    predictions = list(predictions.values())
                if not isinstance(predictions, list):
                    raise ValueError("预测记录必须是列表或记录对象")
                if any(not isinstance(item, dict) for item in predictions):
                    raise ValueError("预测记录包含非对象项目")
            except Exception as exc:
                raise ValueError("备份预测记录内容无效：" + name + "；" + str(exc)) from exc
        elif base == "blind_ledger.jsonl":
            try:
                previous = ""
                with open(full, "r", encoding="utf-8") as stream:
                    for index, line in enumerate(stream, 1):
                        item = json.loads(line)
                        if (not isinstance(item, dict) or not isinstance(item.get("rec"), dict)
                                or item.get("prev") != previous
                                or item.get("hash") != engine._digest(previous, item["rec"])):
                            raise ValueError("第%s行哈希链无效" % index)
                        previous = item["hash"]
                head_name = name + ".head"
                if previous:
                    if head_name not in entries:
                        raise ValueError("非空台账缺少末端锚点")
                    head_path = os.path.join(stage_files, *head_name.split("/"))
                    with open(head_path, "r", encoding="utf-8") as stream:
                        if stream.read().strip() != previous:
                            raise ValueError("台账末端锚点不匹配")
                elif head_name in entries:
                    raise ValueError("空台账不应存在末端锚点")
            except Exception as exc:
                raise ValueError("备份盲测台账内容无效：" + name + "；" + str(exc)) from exc


def initialize(data_dir):
    """Bind every runtime artifact to Android's app-private files directory."""
    global _DATA_DIR
    path = os.path.abspath(str(data_dir))
    os.makedirs(path, exist_ok=True)
    _recover_incomplete_restores(path)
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

@_synchronized
def get_status():
    _ready()
    try:
        rows = _load()
        return {"ok": True, "version": engine.VERSION, "records": len(rows),
                "latest_issue": rows[-1]["issue"] if rows else None,
                "message": "历史数据读取正常" if rows else "暂无历史数据，请先导入开奖数据"}
    except Exception as exc:
        return {"ok": False, "version": engine.VERSION, "records": 0,
                "latest_issue": None, "message": str(exc)}

@_synchronized
def get_recent_records(limit=30):
    rows = _load()
    count = max(1, min(200, int(limit)))
    return [{"issue": r["issue"], "date": r.get("date", ""),
             "main": [int(n) for n in r["main"]], "special": int(r["special"])}
            for r in rows[-count:]][::-1]

@_synchronized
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
                problem = engine.issue_problem(row)
                if problem:
                    format_errors.append("%s期号异常：%s" % (issue, problem))
            else:
                # Legacy short issue IDs cannot safely be compared with YYYYNNN sequences.
                continue
        missing = []
        for year, seqs in sorted(by_year.items()):
            if seqs:
                missing.extend(year * 1000 + n for n in range(min(seqs), max(seqs) + 1)
                               if n not in seqs)
        try:
            _check_import_dates(rows)
            date_errors = []
        except Exception as exc:
            date_errors = [str(exc)]
        errors = date_errors + format_errors
        missing_date_count = sum(1 for row in rows if not row.get("date"))
        ok = not errors and not missing
        message = ("数据检查通过" if ok else
                   ("发现中间缺号，请对照官方历史开奖核实" if missing and not errors
                    else "发现日期或期号异常，请核对原始开奖来源"))
        if ok and missing_date_count:
            message += "；另有%s期原始记录未提供开奖日期，未伪造日期" % missing_date_count
        return {"ok": ok, "records": len(rows),
                "missing_issues": missing[:100], "missing_issue_count": len(missing),
                "missing_date_count": missing_date_count,
                "date_errors": errors[:100], "date_error_count": len(errors),
                "checked_rule": "按年份拆分YYYYNNN期号，只检查该年已有记录范围内的中间缺号；只校验已提供的日期，空日期作为信息缺失单独统计",
                "message": message}
    except Exception as exc:
        return {"ok": False, "records": 0, "missing_issues": [],
                "missing_issue_count": 0, "date_errors": [str(exc)],
                "date_error_count": 1, "message": str(exc)}

@_synchronized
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
    special = pick("special", "特码", "特别号", "特别号码")
    main = pick("main", "numbers", "平码", "正码")
    if main is None:
        main = [pick("main%s" % n, "平码%s" % n, "正码%s" % n,
                     "号码%s" % n, "正码号码%s" % n) for n in range(1, 7)]
    if any(x is None for x in main) if isinstance(main, (list, tuple)) else False:
        raise ValueError("第%s行缺少6个平码" % index)
    normalized = engine.normalize_record({"issue": issue, "date": date,
                                          "main": main, "special": special})
    if normalized is None:
        raise ValueError("第%s行期号或号码无法解析" % index)
    date_value = normalized.get("date", "")
    if date_value and not engine.parse_date(date_value):
        raise ValueError("第%s行开奖日期格式错误" % index)
    engine.validate_record(normalized)
    issue_problem = engine.issue_problem(normalized)
    if issue_problem:
        raise ValueError("第%s行期号无效：%s" % (index, issue_problem))
    if normalized["issue"] >= 1000000 and not engine.parse_date(normalized.get("date")):
        raise ValueError("第%s行完整期号缺少有效开奖日期" % index)
    return normalized


def _check_import_dates(rows):
    """Validate supplied dates only; historical imports may legitimately omit dates."""
    last_date = None
    for row in sorted(rows, key=lambda item: item["issue"]):
        value = row.get("date", "")
        if not value:
            continue
        parsed = engine.parse_date(value)
        if parsed is None:
            raise ValueError("第%s期开奖日期格式错误" % row["issue"])
        if last_date is not None and parsed.date() <= last_date:
            raise ValueError("合并后已填写的开奖日期重复或倒序；整批未写入")
        last_date = parsed.date()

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

@_synchronized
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
        _check_import_dates(result)
        if added:
            engine.save_history(result)
        return {"ok": True, "added": added, "skipped": skipped,
                "total": len(result), "latest_issue": result[-1]["issue"] if result else None,
                "message": "导入完成：新增%s期，重复跳过%s期" % (added, skipped)}
    except Exception as exc:
        return {"ok": False, "added": 0, "skipped": 0,
                "message": str(exc) + "；原有历史数据未被覆盖"}

_BACKUP_FORMAT = "lottery-v3333-full-backup"
_LEGACY_ARCHIVE_FORMAT = "lottery-v3333-legacy-archive"
_BACKUP_MAX_BYTES = 100 * 1024 * 1024
_BACKUP_MAX_FILES = 4999


def _validate_export_archive_limits(archive):
    """Keep every generated backup within the exact limits accepted by restore."""
    infos = archive.infolist()
    if len(infos) > _BACKUP_MAX_FILES + 1:  # plus manifest.json
        raise ValueError("应用数据文件数量超过恢复上限（4999个）")
    for info in infos:
        if info.filename == "manifest.json" and info.file_size > 5 * 1024 * 1024:
            raise ValueError("备份清单超过5MB恢复限制")
        if info.file_size > _BACKUP_MAX_BYTES:
            raise ValueError("单个应用数据文件超过100MB恢复限制：" + info.filename)
        if info.file_size and (
                info.compress_size == 0
                or info.file_size > max(1, info.compress_size) * 200):
            raise ValueError("应用数据文件压缩比超过恢复安全限制：" + info.filename)


@_synchronized
def export_backup_base64():
    """Export all app-private regular files with a SHA-256 manifest."""
    _ready()
    buffer = io.BytesIO()
    files = []
    total = 0
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for root, dirs, names in os.walk(_DATA_DIR):
            dirs[:] = [d for d in dirs if not d.startswith(".lottery_restore_") and d != "restore_quarantine"]
            for name in sorted(names):
                if name.endswith(".tmp"):
                    continue
                path = os.path.join(root, name)
                if os.path.islink(path) or not os.path.isfile(path):
                    continue
                rel = os.path.relpath(path, _DATA_DIR).replace(os.sep, "/")
                if rel == "manifest.json":
                    raise ValueError("应用数据中存在保留的备份清单文件名，停止导出")
                if rel.startswith("../") or rel.startswith("/"):
                    raise ValueError("备份路径越界")
                size = os.path.getsize(path)
                total += size
                if total > _BACKUP_MAX_BYTES:
                    raise ValueError("应用数据超过100MB，暂不支持一次性完整备份")
                with open(path, "rb") as stream:
                    payload = stream.read()
                files.append({
                    "path": rel, "size": len(payload),
                    "sha256": hashlib.sha256(payload).hexdigest(),
                })
                archive.writestr(rel, payload)
        manifest = {
            "format": _BACKUP_FORMAT, "version": 1,
            "file_count": len(files), "total_bytes": total, "files": files,
        }
        archive.writestr("manifest.json", json.dumps(
            manifest, ensure_ascii=False, sort_keys=True
        ).encode("utf-8"))
    with zipfile.ZipFile(buffer, "r") as check_archive:
        _validate_export_archive_limits(check_archive)
    _validate_staged_payloads(_DATA_DIR, [item["path"] for item in files])
    raw = buffer.getvalue()
    if len(raw) > _BACKUP_MAX_BYTES:
        raise ValueError("压缩备份文件超过100MB")
    return base64.b64encode(raw).decode("ascii")



@_synchronized
def export_backup_file(path):
    """Stream a verified app-private backup ZIP via a sibling temporary file."""
    _ready()
    requested = os.path.abspath(str(path or ""))
    if not requested:
        raise ValueError("备份临时文件路径无效")
    parent = os.path.realpath(os.path.dirname(requested))
    path = os.path.join(parent, os.path.basename(requested))
    if os.path.islink(requested) or not os.path.isdir(parent):
        raise ValueError("备份临时文件路径无效或目录不存在")
    try:
        if os.path.commonpath([os.path.realpath(_DATA_DIR), path]) == os.path.realpath(_DATA_DIR):
            raise ValueError("备份临时文件必须位于应用数据目录之外")
    except ValueError as exc:
        if str(exc).startswith("备份临时文件"):
            raise
    # Android creates an empty cache file with File.createTempFile before
    # calling this method. Accept only that empty placeholder; never truncate
    # or delete a pre-existing non-empty file.
    placeholder_exists = os.path.lexists(path)
    if placeholder_exists:
        if os.path.islink(path) or not os.path.isfile(path) or os.path.getsize(path) != 0:
            raise ValueError("备份目标已存在且非空，为保护原文件拒绝覆盖")
    files = []
    total = 0
    temporary_path = None
    try:
        fd, temporary_path = tempfile.mkstemp(
            prefix=".lottery-export-", suffix=".tmp", dir=parent
        )
        os.close(fd)
        with zipfile.ZipFile(temporary_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for root, dirs, names in os.walk(_DATA_DIR):
                dirs[:] = [d for d in dirs if not d.startswith(".lottery_restore_") and d != "restore_quarantine"]
                for name in sorted(names):
                    if name.endswith(".tmp"):
                        continue
                    source_path = os.path.join(root, name)
                    if os.path.islink(source_path) or not os.path.isfile(source_path):
                        continue
                    rel = os.path.relpath(source_path, _DATA_DIR).replace(os.sep, "/")
                    if (rel == "manifest.json" or rel.startswith("../")
                            or rel.startswith("/") or "\\" in rel):
                        raise ValueError("备份路径非法或包含保留文件名")
                    expected_size = os.path.getsize(source_path)
                    if total + expected_size > _BACKUP_MAX_BYTES:
                        raise ValueError("应用数据超过100MB，暂不支持一次性完整备份")
                    digest = hashlib.sha256()
                    actual_size = 0
                    info = zipfile.ZipInfo(rel)
                    info.compress_type = zipfile.ZIP_DEFLATED
                    with open(source_path, "rb") as source, archive.open(info, "w") as target:
                        while True:
                            chunk = source.read(64 * 1024)
                            if not chunk:
                                break
                            actual_size += len(chunk)
                            if total + actual_size > _BACKUP_MAX_BYTES:
                                raise ValueError("应用数据超过100MB，暂不支持一次性完整备份")
                            digest.update(chunk)
                            target.write(chunk)
                    if actual_size != expected_size:
                        raise ValueError("备份期间文件发生变化，已停止导出：" + rel)
                    total += actual_size
                    files.append({
                        "path": rel, "size": actual_size,
                        "sha256": digest.hexdigest(),
                    })
            manifest = {
                "format": _BACKUP_FORMAT, "version": 1,
                "file_count": len(files), "total_bytes": total, "files": files,
            }
            archive.writestr("manifest.json", json.dumps(
                manifest, ensure_ascii=False, sort_keys=True
            ).encode("utf-8"))
        with zipfile.ZipFile(temporary_path, "r") as check_archive:
            _validate_export_archive_limits(check_archive)
        _validate_staged_payloads(_DATA_DIR, [item["path"] for item in files])
        archive_size = os.path.getsize(temporary_path)
        if archive_size > _BACKUP_MAX_BYTES:
            raise ValueError("压缩备份文件超过100MB")
        # Re-check the target immediately before publication. The only allowed
        # pre-existing target is the empty placeholder created by Android.
        if placeholder_exists:
            if os.path.islink(path) or not os.path.isfile(path) or os.path.getsize(path) != 0:
                raise ValueError("备份目标在导出期间发生变化，拒绝覆盖")
        elif os.path.lexists(path):
            raise ValueError("备份目标在导出期间出现，拒绝覆盖")
        os.replace(temporary_path, path)
        temporary_path = None
        return {"ok": True, "bytes": archive_size, "file_count": len(files)}
    except Exception:
        if temporary_path:
            try:
                os.remove(temporary_path)
            except OSError:
                pass
        raise

def restore_backup_base64(encoded):
    """Restore a verified backup supplied as base64 (legacy/API compatibility)."""
    try:
        encoded = str(encoded or "")
        if not encoded or len(encoded) > (_BACKUP_MAX_BYTES * 4 // 3 + 16):
            raise ValueError("备份文件为空或超过100MB限制")
        raw = base64.b64decode(encoded, validate=True)
        if len(raw) > _BACKUP_MAX_BYTES:
            raise ValueError("备份文件超过100MB限制")
        return _restore_backup_source(io.BytesIO(raw))
    except Exception as exc:
        return {"ok": False, "restored_files": 0, "message": str(exc)}


def restore_backup_file(path):
    """Restore directly from a bounded private temporary ZIP file."""
    try:
        path = os.path.abspath(str(path or ""))
        if not path or not os.path.isfile(path):
            raise ValueError("备份临时文件不存在")
        if os.path.getsize(path) > _BACKUP_MAX_BYTES:
            raise ValueError("备份文件超过100MB限制")
        with open(path, "rb") as source:
            return _restore_backup_source(source)
    except Exception as exc:
        return {"ok": False, "restored_files": 0, "message": str(exc)}


@_synchronized
def _restore_backup_source(source):
    """Verify the entire archive before replacing files; roll back on write failure."""
    _ready()
    staging = None
    replaced = []
    rollback_errors = []
    try:
        if not zipfile.is_zipfile(source):
            raise ValueError("文件不是有效的ZIP备份")
        source.seek(0)
        staging = tempfile.mkdtemp(prefix=".lottery_restore_", dir=_DATA_DIR)
        stage_files = os.path.join(staging, "new")
        rollback_dir = os.path.join(staging, "old")
        os.makedirs(stage_files)
        os.makedirs(rollback_dir)
        manifest = None
        seen = set()
        extracted_total = 0
        entries = {}
        with zipfile.ZipFile(source, "r") as archive:
            infos = archive.infolist()
            if len(infos) > 5000:
                raise ValueError("备份包含过多文件")
            for info in infos:
                name = info.filename
                if name in seen:
                    raise ValueError("备份包含重复文件路径")
                seen.add(name)
                if name == "manifest.json":
                    mode = (info.external_attr >> 16) & 0xFFFF
                    if (info.is_dir() or stat.S_ISLNK(mode)
                            or stat.S_IFMT(mode) not in (0, stat.S_IFREG)
                            or info.flag_bits & 0x1):
                        raise ValueError("备份清单格式错误")
                    if info.file_size > 5 * 1024 * 1024:
                        raise ValueError("备份清单超过5MB限制")
                    if info.file_size and (
                            info.compress_size == 0
                            or info.file_size > max(1, info.compress_size) * 200):
                        raise ValueError("备份清单压缩比异常")
                    manifest = json.loads(archive.read(info).decode("utf-8"))
                    continue
                if (not name or name.startswith("/") or "\\" in name or "\x00" in name
                        or ":" in name.split("/")[0]
                        or any(part in ("", ".", "..") for part in name.split("/"))
                        or name.startswith(".lottery_restore_")):
                    raise ValueError("备份包含不安全路径")
                mode = (info.external_attr >> 16) & 0xFFFF
                if stat.S_ISLNK(mode) or info.is_dir() or (stat.S_IFMT(mode) not in (0, stat.S_IFREG)):
                    raise ValueError("备份不允许目录链接或特殊文件")
                if info.flag_bits & 0x1:
                    raise ValueError("不支持加密备份条目")
                if info.file_size > _BACKUP_MAX_BYTES:
                    raise ValueError("单个备份文件超过100MB限制")
                if info.file_size and (info.compress_size == 0 or info.file_size > max(1, info.compress_size) * 200):
                    raise ValueError("备份压缩比异常，疑似压缩炸弹")
                extracted_total += info.file_size
                if extracted_total > _BACKUP_MAX_BYTES:
                    raise ValueError("备份解压后超过100MB限制")
                entries[name] = info
            if (not isinstance(manifest, dict) or manifest.get("format") not in (_BACKUP_FORMAT, _LEGACY_ARCHIVE_FORMAT)
                    or type(manifest.get("version")) is not int or manifest.get("version") != 1):
                raise ValueError("备份版本或格式不受支持")
            declared = manifest.get("files")
            file_count = manifest.get("file_count")
            total_bytes = manifest.get("total_bytes")
            if (not isinstance(declared, list)
                    or type(file_count) is not int or file_count != len(entries)
                    or type(total_bytes) is not int or total_bytes != extracted_total
                    or len(declared) != len(entries)):
                raise ValueError("备份清单文件数量或总字节数不一致")
            declared_paths = set()
            declared_total = 0
            for item in declared:
                if not isinstance(item, dict):
                    raise ValueError("备份清单项目格式错误")
                name = item.get("path")
                size = item.get("size")
                digest = item.get("sha256")
                if (not isinstance(name, str) or name in declared_paths or name not in entries
                        or name.startswith("/") or "\\" in name or "\x00" in name
                        or ":" in name.split("/")[0]
                        or any(part in ("", ".", "..") for part in name.split("/"))):
                    raise ValueError("备份清单路径重复、非法或缺失")
                if type(size) is not int or size < 0:
                    raise ValueError("备份清单文件大小格式错误")
                if (not isinstance(digest, str) or len(digest) != 64
                        or any(ch not in "0123456789abcdef" for ch in digest)):
                    raise ValueError("备份清单SHA-256格式错误")
                declared_paths.add(name)
                declared_total += size
                target = os.path.join(stage_files, *name.split("/"))
                os.makedirs(os.path.dirname(target), exist_ok=True)
                actual_size = 0
                actual_digest = hashlib.sha256()
                with archive.open(entries[name], "r") as source, open(target, "wb") as stream:
                    while True:
                        chunk = source.read(64 * 1024)
                        if not chunk:
                            break
                        actual_size += len(chunk)
                        if actual_size > size or actual_size > _BACKUP_MAX_BYTES:
                            raise ValueError("备份文件实际大小超过清单限制：" + name)
                        actual_digest.update(chunk)
                        stream.write(chunk)
                if actual_size != size or actual_digest.hexdigest() != digest:
                    raise ValueError("备份校验失败：" + name)
            if declared_paths != set(entries) or declared_total != extracted_total:
                raise ValueError("备份清单未覆盖全部文件或总大小不一致")

        if manifest.get("format") == _LEGACY_ARCHIVE_FORMAT:
            archive_root = os.path.join(_DATA_DIR, "legacy_archive")
            os.makedirs(archive_root, exist_ok=True)
            archive_id = hashlib.sha256(json.dumps(
                manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")
            ).encode("utf-8")).hexdigest()
            archive_destination = os.path.join(archive_root, archive_id)
            if os.path.lexists(archive_destination):
                shutil.rmtree(staging, ignore_errors=True)
                staging = None
                return {"ok": True, "legacy": True, "restored_files": len(entries),
                        "message": "该旧版迁移包已归档；现用历史、预测和权重均未改动。"}
            with open(os.path.join(stage_files, "manifest.json"), "w", encoding="utf-8") as stream:
                json.dump(manifest, stream, ensure_ascii=False, sort_keys=True, indent=2)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(stage_files, archive_destination)
            shutil.rmtree(staging, ignore_errors=True)
            staging = None
            return {"ok": True, "legacy": True, "restored_files": len(entries),
                    "message": "旧版数据已独立归档；未覆盖现用历史、预测记录或正式权重。"}

        _validate_staged_payloads(stage_files, entries)

        live_ledger_path = os.path.join(_DATA_DIR, "blind_ledger.jsonl")
        has_incoming_ledger = "blind_ledger.jsonl" in entries
        has_incoming_head = "blind_ledger.jsonl.head" in entries
        if has_incoming_ledger != has_incoming_head:
            raise ValueError("备份盲测台账与末端锚点必须同时存在或同时缺失")
        if has_incoming_ledger and os.path.isfile(live_ledger_path):
            with open(live_ledger_path, "rb") as stream:
                live = stream.read()
            with open(os.path.join(stage_files, "blind_ledger.jsonl"), "rb") as stream:
                incoming = stream.read()
            # Only an identical ledger or a strict append-only extension is safe.
            if len(incoming) < len(live) or not incoming.startswith(live):
                raise ValueError("备份中的盲测台账比现有台账旧或内容分叉，已拒绝恢复，现有文件未改动")

        # Reject file/parent collisions before modifying live data.
        for name in entries:
            parent = os.path.dirname(name)
            while parent:
                if parent in entries:
                    raise ValueError("备份路径存在文件与目录冲突")
                parent = os.path.dirname(parent)

        operations = []
        for name in sorted(entries):
            destination = os.path.join(_DATA_DIR, *name.split("/"))
            if os.path.commonpath([_DATA_DIR, os.path.abspath(destination)]) != _DATA_DIR:
                raise ValueError("备份目标路径越界")
            relative_parent = os.path.dirname(name)
            current = _DATA_DIR
            if relative_parent:
                for part in relative_parent.split("/"):
                    current = os.path.join(current, part)
                    if os.path.islink(current):
                        raise ValueError("恢复目标路径包含符号链接")
                    if os.path.exists(current) and not os.path.isdir(current):
                        raise ValueError("恢复目标父路径不是目录")
            if os.path.islink(destination) or (os.path.exists(destination) and not os.path.isfile(destination)):
                raise ValueError("恢复目标不是普通文件")
            existed = os.path.isfile(destination)
            old_path = os.path.join(rollback_dir, *name.split("/"))
            if existed:
                os.makedirs(os.path.dirname(old_path), exist_ok=True)
                shutil.copy2(destination, old_path)
                with open(old_path, "rb") as saved:
                    os.fsync(saved.fileno())
            operations.append({"path": name, "existed": existed})

        journal = {"version": 1, "state": "applying", "operations": operations}
        _write_restore_journal(staging, journal)
        try:
            for name in sorted(entries):
                staged_path = os.path.join(stage_files, *name.split("/"))
                destination = os.path.join(_DATA_DIR, *name.split("/"))
                os.makedirs(os.path.dirname(destination), exist_ok=True)
                os.replace(staged_path, destination)
            journal["state"] = "committed"
            _write_restore_journal(staging, journal)
        except BaseException:
            errors = _rollback_restore(_DATA_DIR, staging, journal)
            if errors:
                rollback_errors.extend(errors)
            else:
                shutil.rmtree(staging, ignore_errors=True)
                staging = None
            raise

        return {"ok": True, "restored_files": len(entries),
                "restored_bytes": extracted_total,
                "message": "完整备份内容校验通过并恢复成功；恢复日志已提交。"}
    except BaseException as exc:
        if isinstance(exc, Exception):
            message = str(exc)
            if rollback_errors:
                message += "；恢复未完整回滚，暂存目录已保留：" + str(staging)
                message += "；回滚错误：" + " | ".join(rollback_errors)
            return {"ok": False, "restored_files": 0, "message": message}
        raise
    finally:
        if staging and os.path.isdir(staging) and not rollback_errors:
            journal_path = os.path.join(staging, "journal.json")
            if not os.path.exists(journal_path):
                # No journal means live-file replacement had not started.
                shutil.rmtree(staging, ignore_errors=True)
            else:
                try:
                    with open(journal_path, "r", encoding="utf-8") as stream:
                        state = json.load(stream).get("state")
                    # An applying journal may still be the only copy of the
                    # pre-restore files. Never delete it from finally: rollback
                    # itself may have been interrupted by BaseException.
                    if state == "committed":
                        shutil.rmtree(staging, ignore_errors=True)
                except Exception:
                    pass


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
def export_backup_file_json(path): return _json_call("export_backup_file", path)
def restore_backup_file_json(path): return _json_call("restore_backup_file", path)


@_synchronized
def sync_remote_data():
    """Sync verified draws, settle prior forecasts, and ensure the next forecast exists."""
    _ready()
    result = engine.auto_update_history(_load())
    try:
        audit = audit_predictions()
    except Exception as exc:
        audit = {"ok": False, "message": "预测核对失败：" + str(exc),
                 "checked": 0, "number_hit_count": 0, "zodiac_hit_count": 0}
    if audit.get("ok", True):
        try:
            prediction = generate_next_prediction()
        except Exception as exc:
            prediction = {"ok": False, "generated": False,
                          "message": "下一期预测生成异常：" + str(exc)}
    else:
        prediction = {"ok": False, "generated": False,
                      "message": "预测核对未完成，本次停止自动生成新预测以避免审计状态不明"}
    history_audit = result.get("history_audit", {})
    issue_gaps = result.get("issue_gaps", [])
    if issue_gaps:
        gap_message = "；全部历史中有%s处期号缺口或异常，请核对数据" % len(issue_gaps)
    elif result.get("total"):
        gap_message = "；期号连续性检查通过"
    else:
        gap_message = "；无历史记录，未检查期号连续性"
    return {"ok": True, "added": result["added"], "total": result["total"],
            "latest_issue": result["latest_issue"],
            "remote_records": result.get("remote_records", 0),
            "source": engine.AUTO_SOURCE_NAME, "source_url": result.get("source_url"),
            "source_sha256": result.get("source_hash"),
            "conflicts": len(result.get("conflicts", [])),
            "history_audit": history_audit, "issue_gaps": issue_gaps,
            "audit": audit, "prediction": prediction,
            "message": "联网读取成功；新增%s期；历史重叠核对%s条，号码冲突%s条；本地单边日期%s条、远程单边日期%s条（需结合数据源覆盖范围判断）%s" %
                       (result["added"], history_audit.get("overlap_dates", 0),
                        history_audit.get("number_conflict_count", 0),
                        history_audit.get("local_only_date_count", 0),
                        history_audit.get("remote_only_date_count", 0), gap_message)}

@_synchronized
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

@_synchronized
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
    blind_status = {
        "active": False, "compatible": None, "samples": 0, "planned": None,
        "message": "当前没有进行中的独立盲测实验",
    }
    try:
        experiment, ledger_records = engine.experiment()
        if experiment:
            code_compatible = experiment.get("code") == engine.code_hash()
            environment_compatible = experiment.get("env") == engine.env_versions()
            blind_status = {
                "active": True,
                "compatible": bool(code_compatible and environment_compatible),
                "code_compatible": code_compatible,
                "environment_compatible": environment_compatible,
                "samples": engine.blind_sample_count(ledger_records),
                "planned": experiment.get("n"),
                "experiment_id": experiment.get("id"),
                "message": (
                    "盲测实验与当前代码及依赖兼容，可以继续。"
                    if code_compatible and environment_compatible else
                    "旧盲测台账已保留，但冻结代码或依赖版本与当前版本不同，不能继续该实验。"
                    "请先单独导出台账归档；不要用旧备份覆盖当前历史或台账。"
                ),
            }
    except Exception as exc:
        blind_status = {
            "active": None, "compatible": False, "samples": None, "planned": None,
            "message": "盲测台账无法通过完整性检查，已停止读取；原文件未改动：" + str(exc),
        }
    return {"ok": True, "candidate_ready": candidate, "research_report": research,
            "candidate_evaluated": evaluation,
            "blind_experiment": blind_status,
            "last_sync": meta.get("synced_at"), "latest_remote_issue": meta.get("latest_issue"),
            "message": "学习模块可用；候选权重必须经评估和人工批准才可生效"}

def sync_json(): return _json_call("sync_remote_data")
def model_status_json(): return _json_call("get_model_status")
def learning_status_json(): return _json_call("get_learning_status")


@_synchronized
def audit_predictions():
    """Settle one valid saved forecast per issue against verified special numbers."""
    _ready()
    rows = _load()
    by_issue = {int(row["issue"]): row for row in rows}
    predictions = engine.load_predictions()
    matched = {}
    invalid_count = 0
    for pred in predictions:
        if not isinstance(pred, dict):
            invalid_count += 1
            continue
        issue = engine.pred_issue(pred)
        if issue is None:
            invalid_count += 1
            continue
        if issue in by_issue:
            matched.setdefault(issue, []).append(pred)

    duplicate_issues = sorted(issue for issue, items in matched.items() if len(items) > 1)
    updated_records = 0
    results = []
    zodiac_set = set(engine.ZODIAC_ORDER)
    for issue in sorted(matched):
        items = matched[issue]
        if len(items) != 1:
            continue
        pred = items[0]
        numbers = pred.get("numbers", pred.get("12码"))
        zodiacs = pred.get("zodiacs", pred.get("6特肖"))
        valid_numbers = (
            isinstance(numbers, list) and len(numbers) == 12
            and all(type(n) is int and 1 <= n <= 49 for n in numbers)
            and len(set(numbers)) == 12
        )
        valid_zodiacs = (
            isinstance(zodiacs, list) and len(zodiacs) == 6
            and all(isinstance(z, str) and z in zodiac_set for z in zodiacs)
            and len(set(zodiacs)) == 6
        )
        if not valid_numbers or not valid_zodiacs:
            invalid_count += 1
            continue

        actual = by_issue[issue]
        actual_special = int(actual["special"])
        hits = [actual_special] if actual_special in numbers else []
        # Number settlement remains possible when an imported historical row
        # has no draw date; zodiac settlement must stay explicitly unknown.
        try:
            actual_zodiac = engine.zodiac_for_number(actual_special, actual.get("date"))
        except (TypeError, ValueError):
            actual_zodiac = None
        zodiac_hit = (actual_zodiac in zodiacs) if actual_zodiac is not None else None
        audit = {
            "checked": True, "actual_special": actual_special,
            "number_hit": bool(hits), "hit_numbers": hits,
            "actual_zodiac": actual_zodiac, "zodiac_hit": zodiac_hit,
        }
        expected_fields = {
            "audit": audit, "checked": True,
            "actual_special": actual_special, "hit": bool(hits),
        }
        record_changed = False
        for key, value in expected_fields.items():
            if pred.get(key) != value:
                pred[key] = value
                record_changed = True
        if record_changed:
            updated_records += 1
        results.append({
            "issue": issue, "actual_special": actual_special,
            "hit_numbers": hits, "number_hit": bool(hits),
            "predicted_zodiacs": zodiacs, "actual_zodiac": actual_zodiac,
            "zodiac_hit": zodiac_hit,
        })

    if updated_records:
        engine.save_predictions(predictions)
    results.sort(key=lambda item: item["issue"], reverse=True)
    total = len(results)
    number_hits = sum(1 for item in results if item["number_hit"])
    zodiac_checked = sum(1 for item in results if item["zodiac_hit"] is not None)
    zodiac_hits = sum(1 for item in results if item["zodiac_hit"] is True)
    zodiac_unavailable = total - zodiac_checked
    return {
        "ok": True, "checked": total, "updated": updated_records,
        "invalid_prediction_count": invalid_count,
        "duplicate_issue_count": len(duplicate_issues),
        "duplicate_issues": duplicate_issues,
        "number_hit_count": number_hits,
        "number_hit_rate": round(number_hits / total * 100, 2) if total else None,
        "zodiac_checked_count": zodiac_checked,
        "zodiac_unavailable_count": zodiac_unavailable,
        "zodiac_hit_count": zodiac_hits,
        "zodiac_hit_rate": round(zodiac_hits / zodiac_checked * 100, 2) if zodiac_checked else None,
        "latest": results[:10],
        "message": (
            "已按真实开奖核对有效预测；无效记录%s条，重复期号%s期已排除"
            % (invalid_count, len(duplicate_issues))
            if total else "尚无可核对的有效已开奖预测"
        ),
    }

@_synchronized
def generate_next_prediction():
    """Create the next forecast once and verify that it was persisted."""
    _ready()
    rows = _load()
    if not rows:
        return {"ok": False, "generated": False,
                "message": "没有历史开奖数据，不能生成预测"}
    if not engine.parse_date(rows[-1].get("date")):
        return {"ok": False, "generated": False,
                "message": "最新一期开奖日期缺失，无法可靠确定下一期预测日期及生肖；请先补齐真实开奖日期"}
    try:
        active, _ = engine.experiment()
    except Exception as exc:
        return {"ok": False, "generated": False,
                "message": "盲测台账检查异常，已停止生成预测：" + str(exc)}
    if active:
        return {"ok": False, "generated": False,
                "message": "检测到进行中的盲测；为保护盲测记录，普通预测暂不自动生成"}

    target_issue = engine.next_issue_id(rows)
    saved = engine.load_predictions()
    existing_items = [p for p in saved if engine.pred_issue(p) == target_issue]
    if len(existing_items) > 1:
        return {
            "ok": False, "generated": False, "existing": True,
            "issue": target_issue, "duplicate_count": len(existing_items),
            "message": "发现同一期存在多条预测记录；为保护审计历史，本次不选择、不覆盖也不重新生成",
        }
    if existing_items:
        existing = existing_items[0]
        existing_numbers = existing.get("numbers", existing.get("12码"))
        existing_zodiacs = existing.get("zodiacs", existing.get("6特肖"))
        valid_existing_numbers = (
            isinstance(existing_numbers, list) and len(existing_numbers) == 12
            and all(type(n) is int and 1 <= n <= 49 for n in existing_numbers)
            and len(set(existing_numbers)) == 12
        )
        valid_existing_zodiacs = (
            isinstance(existing_zodiacs, list) and len(existing_zodiacs) == 6
            and all(isinstance(z, str) and z in engine.ZODIAC_ORDER for z in existing_zodiacs)
            and len(set(existing_zodiacs)) == 6
        )
        if not valid_existing_numbers or not valid_existing_zodiacs:
            return {
                "ok": False, "generated": False, "existing": True,
                "issue": target_issue,
                "message": "下一期已有预测记录但格式校验失败；原记录已保留，不自动覆盖或重算",
            }
        return {
            "ok": True, "generated": False, "existing": True,
            "issue": engine.pred_issue(existing), "date": existing.get("date"),
            "numbers": existing_numbers, "zodiacs": existing_zodiacs,
            "model": existing.get("model"),
            "message": "下一期已有有效预测记录，本次保留原记录，没有重新生成或覆盖",
        }

    import contextlib
    import io as _io
    captured = _io.StringIO()
    try:
        with contextlib.redirect_stdout(captured):
            rec = engine.make_auto_prediction(rows)
    except Exception as exc:
        return {"ok": False, "generated": False,
                "message": "预测引擎运行失败：" + str(exc)}
    if not rec:
        return {"ok": True, "generated": False, "existing": False,
                "message": "当前不在下一期开奖预测窗口，未生成过期预测"}
    if not isinstance(rec, dict) or engine.pred_issue(rec) != target_issue:
        return {"ok": False, "generated": False,
                "message": "预测引擎返回记录格式或目标期号异常，未确认生成成功"}

    numbers = rec.get("numbers", rec.get("12码", []))
    zodiacs = rec.get("zodiacs", rec.get("6特肖", []))
    valid_numbers = (
        isinstance(numbers, list) and len(numbers) == 12
        and all(type(n) is int and 1 <= n <= 49 for n in numbers)
        and len(set(numbers)) == 12
    )
    valid_zodiacs = (
        isinstance(zodiacs, list) and len(zodiacs) == 6
        and all(isinstance(z, str) and z in engine.ZODIAC_ORDER for z in zodiacs)
        and len(set(zodiacs)) == 6
    )
    if not valid_numbers or not valid_zodiacs:
        return {"ok": False, "generated": False,
                "message": "预测引擎返回的六肖十二码格式不合格，停止确认"}
    saved_after = engine.load_predictions()
    persisted_items = [p for p in saved_after if engine.pred_issue(p) == target_issue]
    if len(persisted_items) != 1:
        return {"ok": False, "generated": False,
                "message": "预测结果未能以唯一记录形式保存，停止确认生成成功"}
    persisted_record = persisted_items[0]
    persisted_numbers = persisted_record.get("numbers", persisted_record.get("12码"))
    persisted_zodiacs = persisted_record.get("zodiacs", persisted_record.get("6特肖"))
    if persisted_numbers != numbers or persisted_zodiacs != zodiacs:
        return {"ok": False, "generated": False,
                "message": "本地已保存预测与本次计算结果不一致，未确认生成成功"}
    return {
        "ok": True, "generated": True, "existing": False,
        "issue": target_issue, "date": rec.get("date"),
        "numbers": numbers, "zodiacs": zodiacs, "model": rec.get("model"),
        "message": "已生成并确认保存下一期六肖十二码",
    }


def prediction_json(): return _json_call('generate_next_prediction')
def audit_predictions_json(): return _json_call('audit_predictions')

def export_backup_json(): return _json_call("export_backup_base64")
def restore_backup_json(encoded): return _json_call("restore_backup_base64", encoded)