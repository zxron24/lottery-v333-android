# -*- coding: utf-8 -*-
"""Create a V3.3.3-compatible migration ZIP from a Pydroid data directory.

This module uses only the Python standard library and never modifies source files.
"""
import argparse
import hashlib
import io
import json
import math
import os
import stat
import tempfile
import zipfile

BACKUP_FORMAT = "lottery-v3333-legacy-archive"
MAX_BYTES = 100 * 1024 * 1024

# Canonical target name -> accepted source names, in preference order.
FILE_ALIASES = {
    "lottery_history_v33.json": (
        "lottery_history_v33.json", "lottery_history_v32.json", "lottery_history.json",
    ),
    "prediction_records_v33.json": (
        "prediction_records_v33.json", "prediction_records_v32.json", "prediction_records.json",
    ),
    "system_config_v33.json": (
        "system_config_v33.json", "system_config_v32.json",
    ),
    "weights_official.json": ("weights_official.json", "model_weights_v32.json"),
    "model_audit_report_v33.json": (
        "model_audit_report_v33.json", "model_audit_report_v32.json",
    ),
    "bayes_research_report_v33.json": (
        "bayes_research_report_v33.json", "bayes_research_report_v32.json",
    ),
    "auto_learning_report_v33.json": (
        "auto_learning_report_v33.json", "auto_learning_report_v32.json", "auto_learning_report_v3.json",
    ),
    "auto_data_source_v333.json": (
        "auto_data_source_v333.json", "auto_data_source_v332.json",
    ),
    "auto_data_conflicts_v333.json": (
        "auto_data_conflicts_v333.json", "auto_data_conflicts_v332.json",
    ),
    "weights_research.json": ("weights_research.json",),
    "weights_candidate.json": ("weights_candidate.json",),
    "candidate_evaluation_v33.json": ("candidate_evaluation_v33.json",),
    "blind_ledger.jsonl": ("blind_ledger.jsonl",),
    "blind_ledger.jsonl.head": ("blind_ledger.jsonl.head",),
}
BACKUP_DIR_ALIASES = ("lottery_backup", "lottery_backup_v33", "lottery_backup_v32")


def _safe_regular_file(path):
    try:
        mode = os.lstat(path).st_mode
    except OSError:
        return False
    return stat.S_ISREG(mode) and not stat.S_ISLNK(mode)


def _validate_json_source(path, target_name):
    """Reject malformed JSON and invalid history before a migration ZIP is created."""
    try:
        with open(path, "r", encoding="utf-8-sig") as stream:
            value = json.load(stream)
    except Exception as exc:
        raise ValueError("旧数据文件JSON无法解析：" + os.path.basename(path)) from exc

    if target_name == "lottery_history_v33.json":
        rows = value
        if isinstance(rows, dict):
            rows = rows["records"] if isinstance(rows.get("records"), list) else list(rows.values())
        if not isinstance(rows, list) or not rows:
            raise ValueError("旧版历史开奖必须是非空记录列表")
        seen_issues = set()
        for index, row in enumerate(rows, 1):
            if not isinstance(row, dict):
                raise ValueError("历史开奖第%s条不是对象" % index)
            try:
                issue = int(str(row.get("issue", row.get("期号", ""))).replace("第", "").replace("期", "").strip())
                main_raw = row.get("main", row.get("numbers", row.get("平码", [])))
                special_raw = row.get("special", row.get("特码"))
                if isinstance(special_raw, bool):
                    raise ValueError("特码不是整数")
                if isinstance(special_raw, float):
                    if not math.isfinite(special_raw) or not special_raw.is_integer():
                        raise ValueError("特码包含小数")
                    special_raw = int(special_raw)
                if isinstance(main_raw, str):
                    main_raw = [x for x in main_raw.replace("，", ",").replace(" ", ",").split(",") if x]
                elif not isinstance(main_raw, list):
                    raise ValueError("平码不是列表")
                if any(isinstance(n, bool) for n in main_raw):
                    raise ValueError("平码包含布尔值")
                if any(isinstance(n, float) and (
                        not math.isfinite(n) or not n.is_integer()) for n in main_raw):
                    raise ValueError("平码包含小数")
                main = [int(x) for x in main_raw]
                special = int(special_raw)
            except Exception as exc:
                raise ValueError("历史开奖第%s条字段无效：%s" % (index, exc)) from exc
            all_numbers = main + [special]
            if len(main) != 6 or any(n < 1 or n > 49 for n in all_numbers) or len(set(all_numbers)) != 7:
                raise ValueError("历史开奖第%s条号码格式错误" % index)
            if issue in seen_issues:
                raise ValueError("历史开奖存在重复期号：%s" % issue)
            seen_issues.add(issue)
    elif target_name == "weights_official.json":
        if not isinstance(value, dict):
            raise ValueError("旧版正式权重文件必须是JSON对象")
        weights = value.get("weights", value)
        if not isinstance(weights, dict):
            raise ValueError("旧版正式权重缺少有效weights对象")
    elif target_name in ("prediction_records_v33.json", "system_config_v33.json",
                         "model_audit_report_v33.json", "bayes_research_report_v33.json",
                         "auto_learning_report_v33.json", "auto_data_source_v333.json",
                         "auto_data_conflicts_v333.json", "weights_research.json",
                         "weights_candidate.json", "candidate_evaluation_v33.json"):
        if not isinstance(value, (dict, list)):
            raise ValueError("旧数据文件JSON顶层结构不受支持：" + os.path.basename(path))
    return value

def _validate_archive_limits(path):
    with zipfile.ZipFile(path, "r") as archive:
        infos = archive.infolist()
        if len(infos) > 5000:  # restore permits at most 5000 entries including manifest
            raise ValueError("旧版迁移包文件数量超过恢复上限（4999个数据文件）")
        for info in infos:
            if info.filename == "manifest.json" and info.file_size > 5 * 1024 * 1024:
                raise ValueError("旧版迁移清单超过5MB恢复限制")
            if info.file_size > MAX_BYTES:
                raise ValueError("旧版迁移文件超过100MB恢复限制：" + info.filename)
            if info.file_size and (
                    info.compress_size == 0
                    or info.file_size > max(1, info.compress_size) * 200):
                raise ValueError("旧版迁移文件压缩比超过恢复安全限制：" + info.filename)


def export_pydroid_backup(source_dir, output_path):
    """Export recognized engine files; source remains untouched."""
    source_dir = os.path.realpath(os.path.abspath(source_dir))
    output_path = os.path.abspath(output_path)
    output_path = os.path.join(
        os.path.realpath(os.path.dirname(output_path)), os.path.basename(output_path)
    )
    if not os.path.isdir(source_dir):
        raise ValueError("Pydroid数据目录不存在")
    if os.path.commonpath([source_dir, output_path]) == source_dir:
        raise ValueError("备份文件不能写入源数据目录")
    if os.path.lexists(output_path):
        raise ValueError("备份输出文件已存在，为保护原文件拒绝覆盖")
    selected = {}
    unselected_aliases = []
    for target, aliases in FILE_ALIASES.items():
        candidates = [
            (alias, os.path.join(source_dir, alias))
            for alias in aliases
            if _safe_regular_file(os.path.join(source_dir, alias))
        ]
        if candidates:
            # Prefer a non-empty, parseable candidate over an empty placeholder.
            # Keep every alternate source in the archive as well; never silently
            # discard a populated V3.2 file merely because an empty V3.3 file exists.
            chosen = None
            for alias, candidate in candidates:
                try:
                    if os.path.getsize(candidate) == 0:
                        continue
                    if target.endswith(".json"):
                        value = _validate_json_source(candidate, target)
                        if value in ([], {}):
                            continue
                    chosen = (alias, candidate)
                    break
                except Exception:
                    # Preserve malformed/unknown alternates in the archive and
                    # report them; validation of the selected primary remains strict.
                    unselected_aliases.append({"path": alias, "reason": "alternate_not_selected_or_invalid"})
            if chosen is None:
                chosen = candidates[0]
            selected[target] = chosen[1]
            already_reported = {item["path"] for item in unselected_aliases}
            for alias, candidate in candidates:
                if (os.path.realpath(candidate) != os.path.realpath(chosen[1])
                        and alias not in already_reported):
                    unselected_aliases.append({"path": alias, "reason": "alternate_source_preserved"})
    if "lottery_history_v33.json" not in selected:
        raise ValueError("未找到历史开奖文件（lottery_history_v33.json / v32.json / lottery_history.json）")

    # Preserve malformed non-critical files as evidence instead of aborting the
    # whole migration. History remains mandatory and must be valid.
    flagged = []
    for target, source_path in list(selected.items()):
        if target.endswith(".json"):
            try:
                _validate_json_source(source_path, target)
            except ValueError as exc:
                if target == "lottery_history_v33.json":
                    raise
                flagged.append({"path": os.path.basename(source_path),
                                "reason": "invalid_preserved: %s" % exc})

    entries = dict(selected)
    # Preserve alternate versioned files under their original basename so an
    # archive remains a complete historical record, even where aliases collide.
    for item in unselected_aliases:
        candidate = os.path.join(source_dir, item["path"])
        if _safe_regular_file(candidate):
            entries.setdefault("legacy_sources/" + item["path"], candidate)
    skipped_items = list(unselected_aliases) + flagged
    # Report links and non-regular files that use known alias names.
    for aliases in FILE_ALIASES.values():
        for alias in aliases:
            full = os.path.join(source_dir, alias)
            if os.path.lexists(full) and not _safe_regular_file(full):
                skipped_items.append({"path": alias, "reason": "link_or_non_regular_not_archived"})
    for directory in BACKUP_DIR_ALIASES:
        base = os.path.join(source_dir, directory)
        if os.path.islink(base):
            skipped_items.append({"path": directory, "reason": "symbolic_link_not_followed"})
            continue
        if not os.path.isdir(base):
            continue
        for root, dirs, names in os.walk(base, followlinks=False):
            kept_dirs = []
            for dirname in sorted(dirs):
                child_dir = os.path.join(root, dirname)
                if os.path.islink(child_dir):
                    skipped_items.append({
                        "path": os.path.relpath(child_dir, source_dir).replace(os.sep, "/"),
                        "reason": "symbolic_link_not_followed",
                    })
                else:
                    kept_dirs.append(dirname)
            dirs[:] = kept_dirs
            for filename in sorted(names):
                full = os.path.join(root, filename)
                if os.path.islink(full):
                    skipped_items.append({
                        "path": os.path.relpath(full, source_dir).replace(os.sep, "/"),
                        "reason": "symbolic_link_not_followed",
                    })
                    continue
                if not _safe_regular_file(full):
                    skipped_items.append({
                        "path": os.path.relpath(full, source_dir).replace(os.sep, "/"),
                        "reason": "non_regular_file_not_followed",
                    })
                    continue
                rel = os.path.relpath(full, source_dir).replace(os.sep, "/")
                if rel.startswith("../") or rel.startswith("/") or "\\" in rel:
                    raise ValueError("发现不安全的备份目录路径")
                entries[rel] = full

    # Archive other data-like files without importing them into live app paths.
    # Report every top-level item that is intentionally not included.
    known_names = {alias for aliases in FILE_ALIASES.values() for alias in aliases}
    known_names.update(BACKUP_DIR_ALIASES)
    archived_paths = {os.path.realpath(path) for path in entries.values()}
    data_extensions = {
        ".bak", ".json", ".jsonl", ".csv", ".db", ".sqlite", ".sqlite3",
        ".zip", ".pkl", ".pickle", ".joblib", ".dat", ".txt",
    }
    for name in sorted(os.listdir(source_dir)):
        if name in known_names or name.startswith(".lottery-migration-"):
            continue
        full = os.path.join(source_dir, name)
        if os.path.islink(full):
            skipped_items.append({"path": name, "reason": "symbolic_link_not_followed"})
            continue
        if os.path.isfile(full):
            if os.path.splitext(name)[1].lower() in data_extensions or "备份" in name or "修正前" in name:
                if os.path.realpath(full) not in archived_paths:
                    entries.setdefault("legacy_unclassified/" + name, full)
                    archived_paths.add(os.path.realpath(full))
            else:
                skipped_items.append({"path": name, "reason": "unsupported_file_type"})
        elif os.path.isdir(full) and any(k in name.lower() for k in ("盲测", "研究", "报告", "backup", "备份")):
            for root, dirs, names in os.walk(full, followlinks=False):
                for child in dirs + names:
                    item = os.path.join(root, child)
                    rel = os.path.relpath(item, source_dir).replace(os.sep, "/")
                    if os.path.islink(item) or (child in names and not _safe_regular_file(item)):
                        skipped_items.append({"path": rel, "reason": "link_or_non_regular_not_archived"})
                    elif child in names:
                        entries.setdefault("legacy_unclassified/" + rel, item)
        elif os.path.isdir(full):
            skipped_items.append({"path": name, "reason": "directory_not_in_backup_alias_list"})

    total = sum(os.path.getsize(p) for p in entries.values())
    if total > MAX_BYTES:
        raise ValueError("可迁移数据超过100MB限制")
    files = []
    written = 0
    temporary_path = None
    try:
        parent = os.path.dirname(output_path)
        if not os.path.isdir(parent):
            raise ValueError("备份输出目录不存在")
        fd, temporary_path = tempfile.mkstemp(
            prefix=".lottery-migration-", suffix=".tmp", dir=parent
        )
        os.close(fd)
        with zipfile.ZipFile(temporary_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for rel, full in sorted(entries.items()):
                digest = hashlib.sha256()
                size = 0
                info = zipfile.ZipInfo(rel)
                info.compress_type = zipfile.ZIP_DEFLATED
                original_size = os.path.getsize(full)
                with open(full, "rb") as source_file:
                    transformed = (
                        rel == "weights_official.json"
                        and os.path.basename(full) == "model_weights_v32.json"
                    )
                    if transformed:
                        original_payload = source_file.read(MAX_BYTES + 1)
                        if len(original_payload) > MAX_BYTES:
                            raise ValueError("旧版正式权重文件超过100MB限制")
                        try:
                            legacy_weights = json.loads(original_payload.decode("utf-8"))
                        except Exception as exc:
                            raise ValueError("旧版正式权重JSON无法解析") from exc
                        if not isinstance(legacy_weights, dict):
                            raise ValueError("旧版正式权重格式错误")
                        if "weights" not in legacy_weights:
                            legacy_weights = {"weights": legacy_weights}
                        if not isinstance(legacy_weights.get("weights"), dict):
                            raise ValueError("旧版正式权重缺少有效weights对象")
                        stream = io.BytesIO(json.dumps(
                            legacy_weights, ensure_ascii=False, sort_keys=True
                        ).encode("utf-8"))
                    else:
                        stream = source_file
                    with archive.open(info, "w") as target:
                        while True:
                            chunk = stream.read(64 * 1024)
                            if not chunk:
                                break
                            size += len(chunk)
                            written += len(chunk)
                            if written > MAX_BYTES:
                                raise ValueError("源数据在导出期间增长，超过100MB限制")
                            digest.update(chunk)
                            target.write(chunk)
                    if os.path.getsize(full) != original_size:
                        raise ValueError("源文件在导出期间发生变化：" + rel)
                files.append({"path": rel, "size": size, "sha256": digest.hexdigest()})
            manifest = {
                "format": BACKUP_FORMAT, "version": 1,
                "file_count": len(files), "total_bytes": written, "files": files,
                "unrecognized_or_skipped": skipped_items,
            }
            archive.writestr("manifest.json", json.dumps(
                manifest, ensure_ascii=False, sort_keys=True
            ).encode("utf-8"))
        _validate_archive_limits(temporary_path)
        if os.path.getsize(temporary_path) > MAX_BYTES:
            raise ValueError("压缩备份文件超过100MB限制")
        # Never replace a pre-existing backup, including a symlink at the target.
        if os.path.lexists(output_path):
            raise ValueError("备份输出文件已存在，为保护原文件拒绝覆盖")
        os.replace(temporary_path, output_path)
        temporary_path = None
        return {"ok": True, "file_count": len(files),
                "total_bytes": written, "output": output_path,
                "unrecognized_or_skipped": skipped_items}
    except Exception:
        if temporary_path:
            try:
                os.remove(temporary_path)
            except OSError:
                pass
        raise


def main():
    parser = argparse.ArgumentParser(
        description="只读导出Pydroid数据，生成V3.3.3 Android版可识别的旧版归档ZIP；导入后仅独立归档保存，不覆盖现用历史、预测记录或正式权重。"
    )
    parser.add_argument(
        "--source",
        default="/data/user/0/ru.iiec.pydroid3/files",
        help="Pydroid数据目录（默认使用Pydroid应用私有files目录）",
    )
    parser.add_argument(
        "--output",
        default="/storage/emulated/0/Download/lottery-v3333-migration.zip",
        help="旧版迁移归档ZIP输出路径（导入新版后仅归档，不覆盖现用数据）",
    )
    args = parser.parse_args()
    result = export_pydroid_backup(args.source, args.output)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
