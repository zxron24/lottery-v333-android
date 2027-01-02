# -*- coding: utf-8 -*-
"""
新澳门六合彩智能分析系统 V3.3 独立盲测版
独立研究型 / Android Pydroid 3 优先 / 预留服务器迁移

兼容并保留 V1.6 数据文件：
  lottery_history.json
  prediction_records.json
  system_config.json

V3.2功能：
  读取V3.1历史数据作为只读初始来源；预测、权重、报告和后续历史更新独立保存。
  正式预测与自动学习验证统一使用加权名次融合；每折仅使用此前数据训练。
  新增动态贝叶斯独立概率回测，使用LogLoss/Brier评估，未验证前不加入正式融合。

重要：彩票开奖结果具有随机性。模型分数不是中奖概率保证。
"""

import os
import numbers
import json
import csv
import math
import shutil
import random
import re
import time
from datetime import datetime, timedelta
from collections import Counter, defaultdict

VERSION = "V3.3.3-修复候选版"
APP_TITLE = "新澳门六合彩智能分析系统 V3.3.3 修复候选版"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SOURCE_HISTORY_FILE = os.path.join(BASE_DIR, "lottery_history.json")
HISTORY_FILE = os.path.join(BASE_DIR, "lottery_history_v32.json")
PRED_FILE = os.path.join(BASE_DIR, "prediction_records_v32.json")
CONFIG_FILE = os.path.join(BASE_DIR, "system_config_v32.json")
WEIGHTS_FILE = os.path.join(BASE_DIR, "model_weights_v32.json")
REPORT_FILE = os.path.join(BASE_DIR, "model_audit_report_v32.json")
BACKUP_DIR = os.path.join(BASE_DIR, "lottery_backup_v32")

RANDOM_BASE = 12.0 / 49.0
DEFAULT_WEIGHTS = {"bayes": 0.25, "recent": 0.20, "markov": 0.20, "ml": 0.35}
BACKTEST_FOLDS = 30

BASE_ZODIAC_2026 = {
    "马": [1, 13, 25, 37, 49], "蛇": [2, 14, 26, 38],
    "龙": [3, 15, 27, 39], "兔": [4, 16, 28, 40],
    "虎": [5, 17, 29, 41], "牛": [6, 18, 30, 42],
    "鼠": [7, 19, 31, 43], "猪": [8, 20, 32, 44],
    "狗": [9, 21, 33, 45], "鸡": [10, 22, 34, 46],
    "猴": [11, 23, 35, 47], "羊": [12, 24, 36, 48],
}
ZODIAC_ORDER = ["鼠", "牛", "虎", "兔", "龙", "蛇", "马", "羊", "猴", "鸡", "狗", "猪"]
BASE_NUMBER_ZODIAC = {n: z for z, ns in BASE_ZODIAC_2026.items() for n in ns}


def pause():
    input("\n按回车继续...")


def backup_file(path):
    if not os.path.exists(path):
        return
    os.makedirs(BACKUP_DIR, exist_ok=True)
    basename = os.path.basename(path)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    backup_path = os.path.join(BACKUP_DIR, basename + "." + stamp + ".bak")
    shutil.copy2(path, backup_path)
    # Bound backup growth per exact source filename. The embedded timestamp,
    # not source mtime, determines age; .head files have their own retention set.
    pattern = re.compile(re.escape(basename) + r"\.\d{8}_\d{6}_\d{6}\.bak")
    candidates = []
    for name in os.listdir(BACKUP_DIR):
        if pattern.fullmatch(name):
            candidate = os.path.join(BACKUP_DIR, name)
            if os.path.isfile(candidate) and not os.path.islink(candidate):
                candidates.append(candidate)
    candidates.sort(key=os.path.basename)
    for stale in candidates[:-20]:
        try:
            os.remove(stale)
        except OSError:
            # A cleanup failure must not invalidate the new backup or block save.
            pass


def safe_load(path, default):
    if not os.path.exists(path):
        return default
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except Exception as exc:
        raise RuntimeError("读取失败，为保护原数据已停止写入：" + os.path.basename(path) + "；" + str(exc))


def safe_save(path, data):
    backup_file(path)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def to_int_issue(value):
    s = str(value).strip().replace("第", "").replace("期", "").strip()
    if not s:
        raise ValueError("期号为空")
    return int(s)


def parse_date(value):
    if not value:
        return None
    if isinstance(value, datetime):
        return value
    s = str(value).strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%Y/%m/%d %H:%M:%S",
                "%Y/%m/%d", "%Y年%m月%d日"):
        try:
            d = datetime.strptime(s, fmt)
            if fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y年%m月%d日"):
                d = d.replace(hour=21, minute=30)
            return d
        except ValueError:
            pass
    return None


def normalize_record(obj):
    if not isinstance(obj, dict):
        return None
    try:
        issue_raw = obj.get("issue", obj.get("期号"))
        if isinstance(issue_raw, float) and issue_raw.is_integer():
            issue_raw = int(issue_raw)
        issue = to_int_issue(issue_raw)
        main = obj.get("main", obj.get("numbers", obj.get("平码", [])))
        special_raw = obj.get("special", obj.get("特码"))
        if isinstance(special_raw, bool):
            return None
        if isinstance(special_raw, float):
            if not math.isfinite(special_raw) or not special_raw.is_integer():
                return None
            special_raw = int(special_raw)
        if isinstance(main, str):
            main = [x for x in main.replace("，", ",").replace(" ", ",").split(",") if x]
        else:
            if any(isinstance(x, bool) for x in main):
                return None
            if any(isinstance(x, float) and (
                    not math.isfinite(x) or not x.is_integer()) for x in main):
                return None
            main = [int(x) if isinstance(x, float) else x for x in main]
        main = [int(x) for x in main]
        special = int(special_raw)
    except Exception:
        return None
    date_raw = obj.get("date", obj.get("开奖日期", ""))
    d = parse_date(date_raw)
    return {"issue": issue, "date": d.strftime("%Y-%m-%d %H:%M:%S") if d else str(date_raw or ""),
            "main": main, "special": special}


def validate_record(r):
    if (isinstance(r["special"], bool) or not isinstance(r["special"], numbers.Integral)
            or any(isinstance(n, bool) or not isinstance(n, numbers.Integral) for n in r["main"])):
        raise ValueError("号码必须为整数，布尔值及小数无效")
    vals = list(r["main"]) + [int(r["special"])]
    if len(r["main"]) != 6:
        raise ValueError("必须有6个平码")
    if any(n < 1 or n > 49 for n in vals):
        raise ValueError("号码必须在01—49之间")
    if len(set(vals)) != 7:
        raise ValueError("同一期7个号码不得重复")


def load_history():
    source = HISTORY_FILE if os.path.isfile(HISTORY_FILE) else SOURCE_HISTORY_FILE
    raw = safe_load(source, [])
    if isinstance(raw, dict):
        raw = raw["records"] if isinstance(raw.get("records"), list) else list(raw.values())
    if not isinstance(raw, list):
        raise RuntimeError("历史数据格式异常，未改动原文件。")
    rows = []
    for i, item in enumerate(raw, 1):
        r = normalize_record(item)
        if r is None:
            raise RuntimeError("历史数据第%s条无法解析。为避免丢失记录，程序停止写入。" % i)
        try:
            validate_record(r)
        except Exception as exc:
            raise RuntimeError("历史数据第%s条格式异常：%s。原文件未改动。" % (i, exc))
        rows.append(r)
    rows.sort(key=lambda x: x["issue"])
    issues = [r["issue"] for r in rows]
    if len(issues) != len(set(issues)):
        raise RuntimeError("历史数据存在重复期号。请先执行数据质量检查，程序未改动原文件。")
    return rows


def save_history(rows):
    data = [{"issue": str(r["issue"]), "date": r.get("date", ""),
             "main": [int(x) for x in r["main"]], "special": int(r["special"])}
            for r in sorted(rows, key=lambda x: x["issue"])]
    safe_save(HISTORY_FILE, data)


def load_predictions():
    raw = safe_load(PRED_FILE, [])
    if isinstance(raw, dict):
        raw = raw["records"] if isinstance(raw.get("records"), list) else list(raw.values())
    if not isinstance(raw, list):
        raise RuntimeError("预测记录格式异常，未改动原文件。")
    return raw


def save_predictions(preds):
    safe_save(PRED_FILE, preds)


def pred_issue(p):
    try:
        return to_int_issue(p.get("issue", p.get("target_issue", p.get("目标期号"))))
    except Exception:
        return None


def next_issue_id(rows):
    """Return the next YYYYNNN issue, resetting to 001 on the next calendar year."""
    if not rows:
        raise ValueError("没有历史开奖记录，无法计算下一期号")
    latest = max(rows, key=lambda r: int(r["issue"]))
    issue = int(latest["issue"])
    last_date = parse_date(latest.get("date"))
    if issue >= 1000000:
        issue_year = issue // 1000
        if last_date and last_date.year != issue_year:
            raise ValueError("最新记录的期号年份与开奖日期年份不一致，停止生成预测")
        if last_date and (last_date + timedelta(days=1)).year > issue_year:
            return (issue_year + 1) * 1000 + 1
    elif last_date and (last_date + timedelta(days=1)).year > last_date.year:
        raise ValueError("旧版短期号历史已跨年；请先转换为完整YYYYNNN期号，再生成下一期预测")
    return issue + 1


def next_draw_date(rows, next_issue):
    if not rows:
        return datetime.now().replace(hour=21, minute=30, second=0, microsecond=0)
    latest = max(rows, key=lambda r: int(r["issue"]))
    last_date = parse_date(latest.get("date"))
    if last_date:
        return last_date + timedelta(days=1)
    return datetime.now().replace(hour=21, minute=30, second=0, microsecond=0)


def normalize_scores(scores):
    vals = {n: max(0.0, float(scores.get(n, 0.0))) for n in range(1, 50)}
    total = sum(vals.values())
    if total <= 0:
        return {n: 1.0 / 49 for n in range(1, 50)}
    return {n: vals[n] / total for n in range(1, 50)}


def bayes_scores(rows):
    """Dirichlet平滑：先验均匀，近期样本以较小权重加入，避免零概率。"""
    specials = [r["special"] for r in rows]
    counts = Counter(specials)
    alpha = 1.5
    global_p = {n: (counts[n] + alpha) / (len(specials) + 49 * alpha) for n in range(1, 50)}
    recent = specials[-60:]
    rc = Counter(recent)
    recent_p = {n: (rc[n] + 1.0) / (len(recent) + 49.0) for n in range(1, 50)}
    return normalize_scores({n: 0.70 * global_p[n] + 0.30 * recent_p[n] for n in range(1, 50)})


def bayes_dynamic_scores(rows, half_life=45.0, alpha=1.0):
    """独立动态贝叶斯基线：指数衰减计数 + 对49类均匀Dirichlet先验。"""
    if not rows:
        return {n: 1.0 / 49.0 for n in range(1, 50)}
    last = len(rows) - 1
    weighted = {n: 0.0 for n in range(1, 50)}
    decay = math.log(2.0) / max(1.0, float(half_life))
    for i, row in enumerate(rows):
        age = last - i
        weighted[int(row["special"])] += math.exp(-decay * age)
    den = sum(weighted.values()) + 49.0 * alpha
    return {n: (weighted[n] + alpha) / den for n in range(1, 50)}


def probability_metrics(probabilities, actual):
    """49类单次多分类LogLoss与Brier分数；Brier为49类平方误差总和。"""
    eps = 1e-15
    p = min(1.0 - eps, max(eps, float(probabilities.get(int(actual), 0.0))))
    logloss = -math.log(p)
    brier = sum((float(probabilities.get(n, 0.0)) - (1.0 if n == int(actual) else 0.0)) ** 2
                for n in range(1, 50))
    return logloss, brier


def bayesian_prequential_backtest(rows, min_train=60, max_folds=200, quiet=False):
    """逐期向前测试：每次仅用此前历史，比较均匀基线、现有Bayes和动态Bayes。"""
    start = max(1, int(min_train))
    indices = list(range(start, len(rows)))
    if len(indices) > max_folds:
        indices = indices[-max_folds:]
    if not indices:
        report = {"version": VERSION, "folds": 0, "error": "可用历史不足"}
        if not quiet: print("历史不足，无法进行贝叶斯滚动测试。")
        return report
    methods = {"uniform": {"logloss": 0.0, "brier": 0.0, "top12": 0},
               "existing_dirichlet": {"logloss": 0.0, "brier": 0.0, "top12": 0},
               "dynamic_exponential": {"logloss": 0.0, "brier": 0.0, "top12": 0}}
    done = 0
    for idx in indices:
        hist = rows[:idx]
        actual = int(rows[idx]["special"])
        probs = {
            "uniform": {n: 1.0 / 49.0 for n in range(1, 50)},
            "existing_dirichlet": bayes_scores(hist),
            "dynamic_exponential": bayes_dynamic_scores(hist),
        }
        for name, dist in probs.items():
            ll, br = probability_metrics(dist, actual)
            methods[name]["logloss"] += ll
            methods[name]["brier"] += br
            top = sorted(range(1, 50), key=lambda n: (-dist[n], n))[:12]
            methods[name]["top12"] += int(actual in top)
        done += 1
    for item in methods.values():
        item["logloss_mean"] = item["logloss"] / done
        item["brier_mean"] = item["brier"] / done
        item["top12_rate"] = item["top12"] / done
    report = {"version": VERSION, "method": "strict_prequential_no_future_data",
              "folds": done, "start_issue": rows[indices[0]]["issue"],
              "end_issue": rows[indices[-1]]["issue"], "results": methods,
              "note": "仅研究比较；未自动加入正式融合权重。较低LogLoss/Brier较好。"}
    safe_save(BAYES_REPORT_FILE, report)
    if not quiet:
        print("\n========== V3.3.3 贝叶斯独立滚动盲测 ==========")
        print("有效测试期数：", done, "；期号范围：", report["start_issue"], "—", report["end_issue"])
        for name, item in methods.items():
            print("%s：LogLoss=%.5f；Brier=%.5f；12码命中=%s/%s" %
                  (name, item["logloss_mean"], item["brier_mean"], item["top12"], done))
        print("说明：只比较历史概率拟合表现，不代表未来有稳定优势；动态贝叶斯暂不参与正式融合。")
        print("报告文件：", BAYES_REPORT_FILE)
    return report


def recent_scores(rows):
    specials = [r["special"] for r in rows]
    windows = [(10, 0.30), (20, 0.25), (40, 0.20), (80, 0.15), (160, 0.10)]
    out = {n: 0.0 for n in range(1, 50)}
    for w, weight in windows:
        tail = specials[-w:]
        denom = max(1, len(tail))
        for n in range(1, 50):
            out[n] += weight * (tail.count(n) + 0.35) / (denom + 49 * 0.35)
    return normalize_scores(out)


def number_color(n):
    # 常见六合彩波色表，仅作分类特征；不是开奖机制。
    red = {1,2,7,8,12,13,18,19,23,24,29,30,34,35,40,45,46}
    blue = {3,4,9,10,14,15,20,25,26,31,36,37,41,42,47,48}
    return "红" if n in red else ("蓝" if n in blue else "绿")


def number_state(n, kind):
    if kind == "单双":
        return "单" if n % 2 else "双"
    if kind == "大小":
        return "小" if n <= 24 else "大"
    if kind == "波色":
        return number_color(n)
    if kind == "尾数":
        return str(n % 10)
    return str(n)


def markov_scores(rows):
    """一阶马尔科夫：号码转移强收缩；属性转移再分配到号码，降低稀疏噪声。"""
    specials = [r["special"] for r in rows]
    base = bayes_scores(rows)
    if len(specials) < 2:
        return base
    last = specials[-1]
    successors = [specials[i + 1] for i in range(len(specials) - 1) if specials[i] == last]
    trans_counts = Counter(successors)
    k = 12.0
    exact = {n: (trans_counts[n] + k * base[n]) / (len(successors) + k) for n in range(1, 50)}
    attr_parts = []
    for kind in ("单双", "大小", "波色"):
        prev_state = number_state(last, kind)
        next_states = [number_state(specials[i + 1], kind)
                       for i in range(len(specials) - 1)
                       if number_state(specials[i], kind) == prev_state]
        c = Counter(next_states)
        states = sorted({number_state(n, kind) for n in range(1, 50)})
        denom = len(next_states) + 8.0
        state_prob = {s: (c[s] + 8.0 / len(states)) / denom for s in states}
        raw = {n: base[n] * state_prob[number_state(n, kind)] for n in range(1, 50)}
        attr_parts.append(normalize_scores(raw))
    attr = {n: sum(p[n] for p in attr_parts) / len(attr_parts) for n in range(1, 50)}
    return normalize_scores({n: 0.45 * exact[n] + 0.55 * attr[n] for n in range(1, 50)})


def gamma_q(a, x):
    """Regularized upper incomplete gamma Q(a,x),用于卡方p值，无需SciPy。"""
    if x < 0 or a <= 0:
        return 1.0
    if x == 0:
        return 1.0
    gln = math.lgamma(a)
    if x < a + 1.0:
        ap = a
        summ = 1.0 / a
        delta = summ
        for _ in range(500):
            ap += 1.0
            delta *= x / ap
            summ += delta
            if abs(delta) < abs(summ) * 1e-14:
                break
        p = summ * math.exp(-x + a * math.log(x) - gln)
        return max(0.0, min(1.0, 1.0 - p))
    b = x + 1.0 - a
    c = 1.0 / 1e-300
    d = 1.0 / max(b, 1e-300)
    h = d
    for i in range(1, 500):
        an = -i * (i - a)
        b += 2.0
        d = an * d + b
        if abs(d) < 1e-300:
            d = 1e-300
        c = b + an / c
        if abs(c) < 1e-300:
            c = 1e-300
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 1e-14:
            break
    return max(0.0, min(1.0, math.exp(-x + a * math.log(x) - gln) * h))


def chi_square_expected(values, expected_counts):
    counts = Counter(values)
    categories = len(expected_counts)
    if not values or categories < 2 or any(x <= 0 for x in expected_counts):
        return None
    stat = sum((counts.get(i, 0) - expected_counts[i]) ** 2 / expected_counts[i]
               for i in range(categories))
    p = gamma_q((categories - 1) / 2.0, stat / 2.0)
    return {"n": len(values), "categories": categories, "chi2": stat,
            "df": categories - 1, "p": p, "expected_counts": expected_counts}


def chi_square_uniform(values, categories):
    n = len(values)
    if n == 0:
        return None
    return chi_square_expected(values, [n / float(categories)] * categories)


def chi_square_report(rows):
    specials = [r["special"] for r in rows]
    zodiac_values = [ZODIAC_ORDER.index(zodiac_for_number(r["special"], r.get("date")))
                     for r in rows]
    parity_values = [0 if n % 2 else 1 for n in specials]
    size_values = [0 if n <= 24 else 1 for n in specials]
    color_values = [{"红": 0, "蓝": 1, "绿": 2}[number_color(n)] for n in specials]

    # 生肖、单双、大小、波色的理论期望按各类别实际包含的号码数计算，
    # 避免把49个号码错误地假设成12生肖或2类完全等量。
    zodiac_expected = [0.0] * 12
    parity_expected = [0.0, 0.0]
    size_expected = [0.0, 0.0]
    color_expected = [0.0, 0.0, 0.0]
    for r in rows:
        date_value = r.get("date")
        for n in range(1, 50):
            zodiac_expected[ZODIAC_ORDER.index(zodiac_for_number(n, date_value))] += 1.0 / 49.0
        parity_expected[0] += 25.0 / 49.0
        parity_expected[1] += 24.0 / 49.0
        size_expected[0] += 24.0 / 49.0
        size_expected[1] += 25.0 / 49.0
        color_expected[0] += 17.0 / 49.0
        color_expected[1] += 16.0 / 49.0
        color_expected[2] += 16.0 / 49.0

    return {
        "特码49类均匀性": chi_square_uniform(specials, 49),
        "生肖12类理论分布": chi_square_expected(zodiac_values, zodiac_expected),
        "单双理论分布": chi_square_expected(parity_values, parity_expected),
        "大小理论分布": chi_square_expected(size_values, size_expected),
        "波色理论分布": chi_square_expected(color_values, color_expected),
    }


def feature_vector(rows, idx):
    prev = rows[:idx]
    sp = [r["special"] for r in prev]
    feat = []
    for w in (10, 20, 40, 80, 160):
        tail = sp[-w:]
        den = max(1, len(tail))
        c = Counter(tail)
        feat.extend([c[n] / den for n in range(1, 50)])
    for n in range(1, 50):
        gap = 0
        for x in reversed(sp):
            if x == n:
                break
            gap += 1
        feat.append(min(gap, 160) / 160.0)
    for lag in range(1, 6):
        feat.append(sp[-lag] / 49.0 if len(sp) >= lag else 0.0)
    for w in (10, 30, 60):
        t = sp[-w:]
        if t:
            feat.extend([sum(x % 2 for x in t)/len(t),
                         sum(x >= 25 for x in t)/len(t),
                         sum(x for x in t)/(49.0*len(t))])
        else:
            feat.extend([0.0, 0.0, 0.0])
    return feat


def ml_component_scores(rows, verbose=False):
    """返回各模型49号码概率；若依赖缺失，明确返回失败原因，不伪报已运行。"""
    try:
        import numpy as np
        from sklearn.ensemble import RandomForestClassifier, ExtraTreesClassifier, GradientBoostingClassifier
        from sklearn.linear_model import LogisticRegression
    except Exception as exc:
        return {}, "未安装numpy/scikit-learn：" + str(exc)
    if len(rows) < 70:
        return {}, "历史样本不足70期，机器学习暂不训练"
    X, y = [], []
    for i in range(30, len(rows)):
        X.append(feature_vector(rows, i))
        y.append(rows[i]["special"])
    if len(set(y)) < 2:
        return {}, "训练目标类别不足"
    X = np.asarray(X, dtype=float)
    y = np.asarray(y, dtype=int)
    models = [
        ("RandomForest", RandomForestClassifier(n_estimators=70, max_depth=5,
         min_samples_leaf=2, max_features="sqrt", random_state=42, n_jobs=1,
         class_weight="balanced_subsample")),
        ("ExtraTrees", ExtraTreesClassifier(n_estimators=70, max_depth=5,
         min_samples_leaf=2, max_features="sqrt", random_state=43, n_jobs=1,
         class_weight="balanced")),
        ("GradientBoosting", GradientBoostingClassifier(n_estimators=16,
         learning_rate=0.05, max_depth=1, random_state=44)),
        ("LogisticRegression", LogisticRegression(max_iter=300, C=0.20,
         class_weight="balanced")),
    ]
    result, messages = {}, []
    x_now = np.asarray([feature_vector(rows, len(rows))], dtype=float)
    for name, model in models:
        start = time.time()
        try:
            model.fit(X, y)
            probs = model.predict_proba(x_now)[0]
            raw = {n: 0.0 for n in range(1, 50)}
            for cls, prob in zip(model.classes_, probs):
                raw[int(cls)] = float(prob)
            # 对训练期未出现的号码保留少量先验概率，避免模型给出绝对零概率。
            raw = {n: 0.90 * raw[n] + 0.10 / 49.0 for n in range(1, 50)}
            result[name] = normalize_scores(raw)
            messages.append("%s成功(%.1fs)" % (name, time.time() - start))
        except Exception as exc:
            messages.append("%s失败：%s" % (name, str(exc)[:100]))
    return result, "；".join(messages)


def ensemble_ml(components):
    if not components:
        return None
    out = {n: 0.0 for n in range(1, 50)}
    for scores in components.values():
        for n in range(1, 50):
            out[n] += scores[n] / len(components)
    return normalize_scores(out)


def load_weights():
    raw = safe_load(WEIGHTS_FILE, {})
    weights = dict(DEFAULT_WEIGHTS)
    if isinstance(raw, dict):
        candidate = raw.get("weights", raw)
        if isinstance(candidate, dict):
            for k in weights:
                try:
                    weights[k] = max(0.0, float(candidate.get(k, weights[k])))
                except Exception:
                    pass
    total = sum(weights.values())
    return {k: v / total for k, v in weights.items()} if total else dict(DEFAULT_WEIGHTS)


def component_scores(rows, include_ml=True):
    result = {
        "bayes": bayes_scores(rows),
        "recent": recent_scores(rows),
        "markov": markov_scores(rows),
    }
    ml_detail, ml_msg = ({}, "未运行")
    if include_ml:
        ml_detail, ml_msg = ml_component_scores(rows)
    ml = ensemble_ml(ml_detail)
    if ml is not None:
        result["ml"] = ml
    return result, ml_detail, ml_msg


def combine_components(parts, weights=None):
    weights = weights or load_weights()
    active = [k for k in parts if k in weights]
    if not active:
        return normalize_scores({})
    den = sum(weights[k] for k in active)
    out = {n: 0.0 for n in range(1, 50)}
    for k in active:
        w = weights[k] / den
        for n in range(1, 50):
            out[n] += w * parts[k][n]
    return normalize_scores(out)


def audit_chi_square(rows):
    print("\n========== 卡方分布检验 ==========")
    print("样本量：%s期。原假设：各类别等概率；p<0.05仅表示样本分布偏离均匀，不能证明可预测。" % len(rows))
    report = chi_square_report(rows)
    for name, item in report.items():
        if not item:
            continue
        print("%s：χ²=%.3f，df=%s，p=%.4f" %
              (name, item["chi2"], item["df"], item["p"]))
    print("注意：49号码类别期望频数较低；多项检验会增加偶然显著的风险。")


def show_model_audit(rows):
    print("\n========== V3.3.3 统一模型训练审计 ==========")
    print("历史样本：%s期；训练目标：每期实际特码(01—49)。" % len(rows))
    print("统计模型：贝叶斯Dirichlet平滑、近期窗口频率、一阶马尔科夫。")
    print("融合方式：V3.3.3加权名次融合；每个成功训练的机器学习模型单独参与。")
    print("机器学习：")
    parts, details, msg = v31_component_scores(rows)
    if details:
        for name in ("RandomForest", "ExtraTrees", "GradientBoosting", "LogisticRegression"):
            print("  %-20s %s" % (name, "已训练" if name in details else "未成功"))
        print("运行详情：", msg)
        print("机器学习集成：已纳入最终评分。")
    else:
        print("  未训练：", msg)
        print("  最终评分将使用贝叶斯、近期频率和马尔科夫，不会伪称机器学习已运行。")
    print("V3.3.3当前融合权重：", v31_weights(parts))
    audit_chi_square(rows)
    print("马尔科夫：基于上期特码的号码转移及单双/大小/波色状态转移；小样本转移已向总体概率收缩。")


def hit_in_top(scores, actual):
    top = sorted(scores, key=lambda n: (-scores[n], n))[:12]
    return int(actual in top)


def v31_component_scores(rows):
    """V3.2统一预测入口：统计模块与每个成功训练的ML模型独立参与融合。"""
    parts = {
        "bayes": bayes_scores(rows),
        "recent": recent_scores(rows),
        "markov": markov_scores(rows),
    }
    ml_detail, ml_msg = ml_component_scores(rows, verbose=False)
    for model_name, model_scores in ml_detail.items():
        parts[model_name] = model_scores
    return parts, ml_detail, ml_msg


def v31_weights(parts):
    """沿用旧权重文件；将旧版ML总权重平均分配给本次成功训练的模型。"""
    return expand_group_weights(parts, load_weights())


def expand_group_weights(parts, group_weights):
    """把统计权重和ML总权重映射到本次成功训练的模型，规则与正式预测一致。"""
    out = {k: float(group_weights.get(k, 0.0)) for k in ("bayes", "recent", "markov") if k in parts}
    trained = [k for k in ("RandomForest", "ExtraTrees", "GradientBoosting", "LogisticRegression") if k in parts]
    if trained:
        share = float(group_weights.get("ml", 0.0)) / len(trained)
        for name in trained:
            out[name] = share
    total = sum(out.values())
    if total <= 0:
        return {k: 1.0 / len(parts) for k in parts}
    return {k: v / total for k, v in out.items()}


def combine_ranked_components(parts, weights):
    """按各模型内部名次融合，降低不同模型概率刻度不一致带来的影响。"""
    active = [k for k in parts if k in weights and weights[k] > 0]
    if not active:
        return normalize_scores({})
    den = sum(weights[k] for k in active)
    out = {n: 0.0 for n in range(1, 50)}
    for key in active:
        ordered = sorted(range(1, 50), key=lambda n: (-parts[key][n], n))
        rank_score = {n: (49 - rank) / 48.0 for rank, n in enumerate(ordered)}
        w = weights[key] / den
        for n in range(1, 50):
            out[n] += w * rank_score[n]
    return normalize_scores(out)


def make_prediction(rows, save=True):
    if not rows:
        print("暂无历史数据，请先导入历史开奖。")
        return None
    target = next_issue_id(rows)
    draw_date = next_draw_date(rows, target)
    print("\n正在运行V3.3.3统一预测引擎，请稍候……")
    parts, ml_detail, ml_msg = v31_component_scores(rows)
    weights = v31_weights(parts)
    scores = combine_ranked_components(parts, weights)
    top = sorted(scores, key=lambda n: (-scores[n], n))[:12]
    zodiac_scores = defaultdict(float)
    for n in range(1, 50):
        zodiac_scores[zodiac_for_number(n, draw_date)] += scores[n]
    top_z = sorted(zodiac_scores, key=lambda z: (-zodiac_scores[z], z))[:6]
    chi = chi_square_report(rows)
    model_names = list(ml_detail.keys())
    model_label = "V3.3.3统计模型名次融合"
    if model_names:
        model_label += "＋独立机器学习模型(" + "、".join(model_names) + ")"
    else:
        model_label += "；机器学习未启用(" + ml_msg + ")"
    rec = {
        "issue": target, "date": draw_date.strftime("%Y-%m-%d %H:%M:%S"),
        "numbers": top, "zodiacs": top_z, "model": model_label,
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "version": VERSION, "checked": False,
        "model_weights": weights,
        "fusion_method": "weighted_rank_aggregation_v1",
        "model_components": sorted(parts.keys()),
        "ml_models_trained": model_names,
        "ml_training_log": ml_msg,
        "chi_square_p_special49": chi["特码49类均匀性"]["p"] if chi.get("特码49类均匀性") else None,
        "score_top12": {str(n): round(scores[n], 8) for n in top},
        "prediction_rule": "12码只按实际特码核对；平码命中不计入。",
    }
    preserved_existing = False
    if save:
        preds = load_predictions()
        existing = [p for p in preds if pred_issue(p) == target]
        if existing:
            rec = existing[-1]
            preserved_existing = True
            print("提示：第%s期已有预测，保留原盲测记录，不覆盖。" % target)
        else:
            preds.append(rec)
            save_predictions(preds)
    print("\n========== V3.3.3 下一期预测候选 ==========")
    print("目标期号：", pred_issue(rec) or target)
    print("预计开奖：", rec.get("date", draw_date), "（北京时间）")
    print("12码：", " ".join("%02d" % int(n) for n in rec.get("numbers", rec.get("12码", []))))
    print("6特肖：", "、".join(rec.get("zodiacs", rec.get("6特肖", []))))
    print("本次计算参与的独立评分模块：", "、".join(parts.keys()))
    print("本次实际训练的机器学习模型：", "、".join(ml_detail.keys()) or "无")
    print("机器学习训练日志：", ml_msg)
    print("本次名次融合权重：", weights)
    print("融合算法：加权名次融合（不是把不同模型的原始分数直接相加）")
    print("本期保存预测版本：", rec.get("version", "旧版"))
    if preserved_existing:
        print("盲测保护：展示的是原先保存的预测；本次V3.3.3试算不会覆盖它。")
    print("判定规则：12码只核对特码；平码命中不计入12码成绩。")
    print("说明：模型名次是排序指标，不是单号中奖概率；开奖结果具有随机性。")
    return rec


def parse_import_line(line):
    parts = [x.strip() for x in line.replace("，", ",").split(",")]
    if len(parts) == 9:
        issue = to_int_issue(parts[0])
        d = parse_date(parts[1])
        if d is None:
            raise ValueError("日期格式错误，应为YYYY-MM-DD")
        nums = [int(x) for x in parts[2:]]
    elif len(parts) == 8:
        issue = to_int_issue(parts[0])
        d = None
        nums = [int(x) for x in parts[1:]]
    else:
        raise ValueError("每行必须是8列或9列")
    r = {"issue": issue, "date": d.strftime("%Y-%m-%d %H:%M:%S") if d else "",
         "main": nums[:6], "special": nums[6]}
    validate_record(r)
    return r


def infer_date(r, rows, added):
    if r["date"]:
        return
    earlier = [x for x in rows + added if x["issue"] < r["issue"] and parse_date(x.get("date"))]
    if earlier:
        a = max(earlier, key=lambda x: x["issue"])
        d = parse_date(a["date"]) + timedelta(days=r["issue"] - a["issue"])
    else:
        later = [x for x in rows + added if x["issue"] > r["issue"] and parse_date(x.get("date"))]
        if later:
            a = min(later, key=lambda x: x["issue"])
            d = parse_date(a["date"]) - timedelta(days=a["issue"] - r["issue"])
        else:
            d = datetime.now().replace(hour=21, minute=30, second=0, microsecond=0)
    r["date"] = d.strftime("%Y-%m-%d %H:%M:%S")






def quality_check(rows):
    issues = [r["issue"] for r in rows]
    missing = [x for x in range(min(issues), max(issues)+1) if x not in set(issues)] if issues else []
    print("历史记录：", len(rows))
    print("重复期号：无（重复会在加载时阻止写入）")
    print("号码格式异常：无（异常会在加载时阻止写入）")
    print("缺失期号：", missing if missing else "无")
    print("缺少日期：", sum(1 for r in rows if not parse_date(r.get("date"))))


def stats_menu(rows):
    sp = [r["special"] for r in rows]
    c = Counter(sp)
    print("样本期数：", len(sp))
    print("特码频率TOP12：")
    for n in sorted(range(1, 50), key=lambda x: (-c[x], x))[:12]:
        print("%02d：%s次（%.2f%%）" % (n, c[n], c[n]/max(1,len(sp))*100))
    print("\n当前遗漏TOP12（仅描述，不代表号码更容易开出）：")
    gaps = {}
    for n in range(1, 50):
        gap = 0
        for x in reversed(sp):
            if x == n:
                break
            gap += 1
        gaps[n] = gap
    for n in sorted(gaps, key=lambda x: (-gaps[x], x))[:12]:
        print("%02d：%s期" % (n, gaps[n]))
    audit_chi_square(rows)


def show_recent(rows):
    for r in rows[-30:]:
        print("%03d期 | %s | %s | 特码 %02d" %
              (r["issue"], r.get("date", ""), " ".join("%02d" % n for n in r["main"]), r["special"]))


def show_prediction_results():
    preds = load_predictions()
    if not preds:
        print("暂无预测记录")
        return
    checked = [p for p in preds if p.get("checked") and p.get("actual_special") is not None]
    print("预测记录总数：", len(preds))
    print("已核对：", len(checked))
    print("待开奖/待核对：", len(preds)-len(checked))
    if checked:
        hits = 0
        zhits = 0
        for p in checked:
            nums = [int(x) for x in p.get("numbers", p.get("12码", []))]
            hits += int(int(p["actual_special"]) in set(nums))
            actual_z = p.get("actual_zodiac", "")
            zhits += int(actual_z in p.get("zodiacs", p.get("6特肖", [])))
        print("12码【只按特码】命中：%s/%s（%.2f%%）" % (hits, len(checked), hits/len(checked)*100))
        print("6特肖命中：%s/%s（%.2f%%）" % (zhits, len(checked), zhits/len(checked)*100))
        print("随机12码理论参考：%.2f%%。" % (RANDOM_BASE*100))
        print("注意：平码命中不计入12码成绩。")
    print("\n最近预测记录：")
    for p in preds[-20:]:
        status = "已核对" if p.get("checked") else "待核对"
        nums = p.get("numbers", p.get("12码", []))
        zods = p.get("zodiacs", p.get("6特肖", []))
        print("%s期 | %s | %s | %s | %s" %
              (pred_issue(p), status, " ".join("%02d" % int(n) for n in nums),
               "、".join(zods), p.get("version", "旧版")))


def export_history_csv(rows):
    path = os.path.join(BASE_DIR, "lottery_history_export.csv")
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["issue", "date", "main1", "main2", "main3", "main4", "main5", "main6", "special"])
        for r in rows:
            w.writerow([r["issue"], r.get("date", "")] + r["main"] + [r["special"]])
    print("已导出：", path)



V3_AUTO_REPORT_FILE = os.path.join(BASE_DIR, "auto_learning_report_v32.json")
BAYES_REPORT_FILE = os.path.join(BASE_DIR, "bayes_research_report_v32.json")
V3_CALIBRATION_FOLDS = 25
V3_VALIDATION_FOLDS = 25
V3_MIN_HISTORY = 130


def _v3_top12_hit(scores, actual):
    top = sorted(range(1, 50), key=lambda n: (-float(scores.get(n, 0.0)), n))[:12]
    return int(int(actual) in top)


def _v3_top6_zodiac_hit(scores, actual, draw_date):
    zodiac_scores = defaultdict(float)
    for number in range(1, 50):
        zodiac_scores[zodiac_for_number(number, draw_date)] += float(scores.get(number, 0.0))
    top6 = sorted(zodiac_scores, key=lambda z: (-zodiac_scores[z], z))[:6]
    actual_zodiac = zodiac_for_number(actual, draw_date)
    return int(actual_zodiac in top6)


def _v3_candidate_weights(calibration_hits, calibration_total, old_weights):
    """仅用校准段估计统计模块权重；机器学习权重保持原值。"""
    keys = ("bayes", "recent", "markov")
    prior = {k: float(old_weights.get(k, DEFAULT_WEIGHTS[k])) for k in keys}
    prior_sum = sum(max(0.0, v) for v in prior.values()) or 1.0
    prior = {k: max(0.0, v) / prior_sum for k, v in prior.items()}
    posterior = {}
    adjusted = {}
    for k in keys:
        # Beta式收缩：相当于额外加入12次随机基准表现，避免小样本极端调权。
        rate = (calibration_hits.get(k, 0) + 12.0 * RANDOM_BASE) / (calibration_total + 12.0)
        posterior[k] = rate
        factor = max(0.25, min(2.0, 1.0 + (rate - RANDOM_BASE) * 8.0))
        adjusted[k] = prior[k] * factor
    den = sum(adjusted.values()) or 1.0
    adjusted = {k: adjusted[k] / den for k in keys}
    # 50%保留旧分配、50%采用校准结果，避免剧烈跳权。
    blended = {k: 0.5 * prior[k] + 0.5 * adjusted[k] for k in keys}
    den = sum(blended.values()) or 1.0
    blended = {k: blended[k] / den for k in keys}
    # 将统计模块总权重限制在旧模型原有的统计模块总份额，ML份额不被意外吞并。
    stat_share = sum(float(old_weights.get(k, DEFAULT_WEIGHTS[k])) for k in keys)
    ml_share = float(old_weights.get("ml", DEFAULT_WEIGHTS["ml"]))
    total_share = stat_share + ml_share
    stat_share = stat_share / total_share if total_share > 0 else 0.65
    ml_share = 1.0 - stat_share
    out = {k: blended[k] * stat_share for k in keys}
    out["ml"] = ml_share
    return out, posterior


def binom_p_value(hits, total, p):
    """单侧二项检验：纯随机下命中不少于 hits 次的概率。"""
    return sum(math.comb(total, k) * p ** k * (1 - p) ** (total - k)
               for k in range(hits, total + 1))











# ===== V3.3 防污染与独立盲测层 =====
import hashlib, sys, tempfile, unittest, urllib.request, urllib.error
from datetime import timezone, timedelta, datetime

BLIND_N, BLIND_ALPHA, BLIND_P0, BLIND_P1 = 429, 0.05, 12 / 49, 0.30
CN = timezone(timedelta(hours=8))
# 农历正月初一对应的公历日期 (月, 日)；当天起换生肖年
CNY = {2015:(2,19),2016:(2,8),2017:(1,28),2018:(2,16),2019:(2,5),2020:(1,25),
       2021:(2,12),2022:(2,1),2023:(1,22),2024:(2,10),2025:(1,29),2026:(2,17),
       2027:(2,6),2028:(1,26),2029:(2,13),2030:(2,3),
       2031:(1,23),2032:(2,11),2033:(1,31),2034:(2,19),2035:(2,8)}

def set_dir(d):
    g = globals()
    j = lambda n: os.path.join(d, n)
    old = j("lottery_history_v32.json")
    g.update(BASE_DIR=d, HISTORY_FILE=j("lottery_history_v33.json"),
             SOURCE_HISTORY_FILE=old if os.path.isfile(old) else j("lottery_history.json"),
             PRED_FILE=j("prediction_records_v33.json"), BACKUP_DIR=j("lottery_backup_v33"),
             BAYES_REPORT_FILE=j("bayes_research_report_v33.json"),
             RESEARCH_FILE=j("weights_research.json"), CANDIDATE_FILE=j("weights_candidate.json"),
             WEIGHTS_FILE=j("weights_official.json"), LEDGER=j("blind_ledger.jsonl"),
             AUTO_META_FILE=j("auto_data_source_v332.json"),
             CONFIG_FILE=j("system_config_v32.json"),
             REPORT_FILE=j("model_audit_report_v32.json"),
             V3_AUTO_REPORT_FILE=j("auto_learning_report_v32.json"),
             AUTO_CONFLICT_FILE=j("auto_data_conflicts_v332.json"))

def zodiac_for_number(number, date_value):
    d = parse_date(date_value)
    if d is None: raise ValueError("开奖日期缺失，禁止生肖计算")
    if isinstance(number, bool) or not isinstance(number, numbers.Integral) or not 1 <= number <= 49:
        raise ValueError("号码必须为1—49整数")
    if d.year not in CNY: raise ValueError("缺少%s年春节日期" % d.year)
    year = d.year if (d.month, d.day) >= CNY[d.year] else d.year - 1
    return ZODIAC_ORDER[(ZODIAC_ORDER.index(BASE_NUMBER_ZODIAC[int(number)]) + year - 2026) % 12]

def check_dates(rows):
    bad, last = [], None
    for r in sorted(rows, key=lambda x: x["issue"]):
        d = parse_date(r.get("date"))
        if d is None: bad.append("%s 日期缺失" % r["issue"])
        elif last and d.date() <= last: bad.append("%s 日期重复或倒序" % r["issue"])
        if d: last = d.date()
    return bad

def next_issue_ok(last, new, last_date, new_date):
    if new == last + 1: return True
    a, b = parse_date(last_date), parse_date(new_date)
    return bool(a and b and new == (last // 1000 + 1) * 1000 + 1
                and (a.month, a.day, b.month, b.day, b.year - a.year) == (12, 31, 1, 1, 1))

def next_draw_date(rows, next_issue):
    d = parse_date(input("第%s期开奖日期(YYYY-MM-DD)：" % next_issue))
    if d is None: raise ValueError("日期格式错误")
    return d

def binom_p_value(hits, total, p):
    if not (isinstance(hits, int) and isinstance(total, int) and total > 0
            and 0 <= hits <= total and 0 < p < 1):
        raise ValueError("二项检验输入非法")
    if hits == 0: return 1.0
    return min(1.0, sum(math.exp(math.lgamma(total+1) - math.lgamma(k+1) - math.lgamma(total-k+1)
               + k*math.log(p) + (total-k)*math.log(1-p)) for k in range(hits, total+1)))

def critical_hits(n=BLIND_N, alpha=BLIND_ALPHA, p=BLIND_P0):
    return next(k for k in range(n+1) if binom_p_value(k, n, p) <= alpha)

def wilson(h, n, z=1.96):
    c, q = h/n, 1 + z*z/n
    m = z * math.sqrt(c*(1-c)/n + z*z/(4*n*n))
    return (c + z*z/(2*n) - m)/q, (c + z*z/(2*n) + m)/q

def safe_save(path, data):
    backup_file(path)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2); f.flush(); os.fsync(f.fileno())
    with open(tmp, encoding="utf-8") as f: json.load(f)
    os.replace(tmp, path)

def load_weights():
    """仅读取人工批准的正式权重；不存在则用固定默认值。"""
    raw = safe_load(WEIGHTS_FILE, None)
    return dict(raw["weights"]) if raw else dict(DEFAULT_WEIGHTS)

def predict12(hist, weights):
    parts, _, _ = v31_component_scores(hist)
    s = combine_ranked_components(parts, expand_group_weights(parts, weights))
    return sorted(range(1, 50), key=lambda n: (-s[n], n))[:12], sorted(parts)

def run_backtest(rows, folds=30, weights=None):
    """只读回测：不写任何文件。"""
    w = dict(weights or DEFAULT_WEIGHTS)
    start = max(70, len(rows) - folds)
    if start >= len(rows): raise ValueError("历史不足71期")
    hits = sum(rows[i]["special"] in predict12(rows[:i], w)[0] for i in range(start, len(rows)))
    n = len(rows) - start
    return {"folds": n, "hits": hits, "p": binom_p_value(hits, n, BLIND_P0), "weights": w}

def run_backtest_diagnostic(rows, folds=30, weights=None):
    """逐折只读诊断：每折只用此前开奖训练；仅另存独立诊断报告，不改历史/权重/盲测台账。"""
    w = dict(weights or DEFAULT_WEIGHTS)
    start = max(70, len(rows) - folds)
    if start >= len(rows):
        raise ValueError("历史不足71期")
    details = []
    hits = 0
    for i in range(start, len(rows)):
        hist = rows[:i]
        # 防止未来数据进入本折：训练入口只接收 hist，实际目标单独读取。
        parts, ml_detail, ml_msg = v31_component_scores(hist)
        fold_weights = expand_group_weights(parts, w)
        combined = combine_ranked_components(parts, fold_weights)
        top12 = sorted(range(1, 50), key=lambda n: (-combined[n], n))[:12]
        actual = int(rows[i]["special"])
        hit = int(actual in top12)
        hits += hit
        trained = [name for name in ("RandomForest", "ExtraTrees", "GradientBoosting", "LogisticRegression") if name in ml_detail]
        details.append({
            "fold": len(details) + 1,
            "target_issue": rows[i].get("issue"),
            "train_rows": len(hist),
            "train_first_issue": hist[0].get("issue") if hist else None,
            "train_last_issue": hist[-1].get("issue") if hist else None,
            "trained_ml_models": trained,
            "ml_status": ml_msg,
            "active_components": list(parts.keys()),
            "effective_weights": fold_weights,
            "top12": top12,
            "actual_special": actual,
            "hit": bool(hit),
        })
    n = len(details)
    p_value = binom_p_value(hits, n, BLIND_P0)
    ci = wilson(hits, n) if n else (0.0, 0.0)
    report = {
        "version": VERSION + "-diagnostic",
        "method": "expanding-window walk-forward; each fold trains only on rows before target",
        "folds": n,
        "hits": hits,
        "hit_rate": hits / n if n else 0.0,
        "random_baseline": BLIND_P0,
        "random_expected_hits": n * BLIND_P0,
        "binomial_p_value_one_sided": p_value,
        "wilson_95_ci": list(ci),
        "group_weights": w,
        "fold_details": details,
        "data_write_scope": "only a new timestamped diagnostic JSON report; no history, weights, predictions, or blind-test ledger changed",
    }
    return report


def print_backtest_diagnostic(report):
    print("\n========== V3.3.3 逐轮回测诊断 ==========")
    print("轮数：%s；命中：%s；命中率：%.2f%%" % (report["folds"], report["hits"], report["hit_rate"] * 100))
    print("随机基准：%.2f%%；随机期望命中：%.2f" % (report["random_baseline"] * 100, report["random_expected_hits"]))
    print("单侧二项检验p值：%.7f；Wilson 95%%区间：%.2f%%—%.2f%%" % (report["binomial_p_value_one_sided"], report["wilson_95_ci"][0] * 100, report["wilson_95_ci"][1] * 100))
    for d in report["fold_details"]:
        print("第%02d轮 目标期=%s 训练=%d期(%s至%s) ML=%s 命中=%s" % (
            d["fold"], d["target_issue"], d["train_rows"], d["train_first_issue"], d["train_last_issue"],
            ",".join(d["trained_ml_models"]) if d["trained_ml_models"] else "无模型成功",
            "是" if d["hit"] else "否"))
        print("  参与模块：%s；有效权重：%s" % (", ".join(d["active_components"]), d["effective_weights"]))
        print("  12码：%s；实际特码：%02d；ML状态：%s" % (" ".join("%02d" % x for x in d["top12"]), d["actual_special"], d["ml_status"]))


def run_research_learning(rows, folds=25, planned=None):
    """只写研究/候选文件；planned 为事先登记的评估期数。"""
    if len(rows) < 70 + folds: raise ValueError("历史不足")
    hits = {k: 0 for k in ("bayes", "recent", "markov")}
    for i in range(len(rows) - folds, len(rows)):
        parts, _, _ = v31_component_scores(rows[:i])
        for k in hits: hits[k] += _v3_top12_hit(parts[k], rows[i]["special"])
    cand, _ = _v3_candidate_weights(hits, folds, DEFAULT_WEIGHTS)
    info = {"weights": cand, "cutoff_issue": rows[-1]["issue"], "planned_periods": planned,
            "hits": hits, "folds": folds, "created_at": datetime.now(CN).isoformat()}
    safe_save(RESEARCH_FILE, info); safe_save(CANDIDATE_FILE, info)
    return info

def evaluate_candidate_weights(rows):
    c = safe_load(CANDIDATE_FILE, None)
    if not c: raise ValueError("没有候选权重")
    report = _compare(rows, c)
    safe_save(os.path.join(BASE_DIR, "candidate_evaluation_v33.json"), report)
    return report

def apply_approved_weights(confirm, reason, rows=None):
    c = safe_load(CANDIDATE_FILE, None)
    ev = safe_load(os.path.join(BASE_DIR, "candidate_evaluation_v33.json"), None)
    if confirm != "批准" or not reason.strip() or not c or not ev or not rows: return False
    if ev != _compare(rows, c): raise ValueError("评估报告与当前数据、代码或权重不符")
    safe_save(WEIGHTS_FILE, {"weights": c["weights"], "evaluation": ev, "reason": reason,
                             "approved_at": datetime.now(CN).isoformat()})
    return True

def audit_old_weights():
    old = safe_load(os.path.join(BASE_DIR, "model_weights_v32.json"), None)
    if not old: return "未发现旧权重文件。"
    backup_file(os.path.join(BASE_DIR, "model_weights_v32.json"))
    stamp, paths = old.get("updated_at"), [os.path.join(BASE_DIR, "auto_learning_report_v32.json")]
    bdir = os.path.join(BASE_DIR, "lottery_backup_v32")
    if os.path.isdir(bdir):
        paths += [os.path.join(bdir, f) for f in os.listdir(bdir) if f.startswith("auto_learning")]
    for p in paths:
        try: r = safe_load(p, {})
        except RuntimeError: continue
        if stamp and r.get("updated_at") == stamp:
            return "旧权重训练截止期号：%s（仅供审计，不迁移）" % r.get("effective_validation_end_issue")
    return "旧权重来源不明：不迁移、不参与盲测。"

# ---------- 哈希链 ----------
def _digest(prev, rec):
    s = json.dumps(rec, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256((prev + s).encode("utf-8")).hexdigest()

def _atomic_write(path, data):
    """同目录临时文件写入、fsync 后原子替换。"""
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        # 尽可能同步目录项；部分 Android 文件系统不支持目录 fsync。
        try:
            fd = os.open(os.path.dirname(os.path.abspath(path)) or ".", os.O_RDONLY)
            try: os.fsync(fd)
            finally: os.close(fd)
        except OSError:
            pass
    finally:
        if os.path.exists(tmp):
            try: os.remove(tmp)
            except OSError: pass

def blind_sample_count(recs):
    """只有 result/missed 计入样本；correction 是审计事件。"""
    return sum(r.get("type") in ("result", "missed") for r in recs)


def ledger_read():
    out, prev = [], ""
    if os.path.exists(LEDGER):
        with open(LEDGER, encoding="utf-8") as f:
            for n, line in enumerate(f, 1):
                try: e = json.loads(line)
                except Exception as exc: raise RuntimeError("台账第%s行无法解析" % n) from exc
                if e.get("prev") != prev or e.get("hash") != _digest(prev, e.get("rec")):
                    raise RuntimeError("哈希链在第%s行损坏" % n)
                prev = e["hash"]; out.append(e)
    elif os.path.exists(LEDGER + ".head"):
        raise RuntimeError("台账文件缺失但外部锚点仍存在")
    head = LEDGER + ".head"
    if out:
        if not os.path.isfile(head):
            raise RuntimeError("台账非空但末端锚点缺失，盲测停止")
        with open(head, encoding="utf-8") as f: h = f.read().strip()
        if h != out[-1]["hash"]:
            raise RuntimeError("台账与末端锚点不符：可能被截断、删除或回滚")
    elif os.path.exists(head):
        raise RuntimeError("空台账存在末端锚点，状态不一致")
    return out

def ledger_add(rec):
    es = ledger_read(); prev = es[-1]["hash"] if es else ""
    h = _digest(prev, rec)
    entry = {"prev": prev, "rec": rec, "hash": h}
    # 台账整体以原子替换方式提交；随后更新锚点。两文件无法跨文件系统事务，
    # 若在两步之间中断，严格校验会停止而不会静默接受不一致状态。
    raw = "".join(json.dumps(e, ensure_ascii=False, separators=(",", ":")) + "\n" for e in es)
    raw += json.dumps(entry, ensure_ascii=False, separators=(",", ":")) + "\n"
    _atomic_write(LEDGER, raw)
    _atomic_write(LEDGER + ".head", h)
    return h

def experiment():
    recs = [e["rec"] for e in ledger_read()]
    starts = [i for i, r in enumerate(recs) if r["type"] == "start"]
    if not starts: return None, []
    if len(starts) > 1: raise MultiStart("台账有多个实验起点，需人工审计，盲测停止")
    return recs[starts[0]], recs[starts[0]+1:]

def code_hash():
    with open(os.path.abspath(__file__), "rb") as f: return hashlib.sha256(f.read()).hexdigest()

def history_hash(rows):
    canonical = [{"issue": int(r["issue"]), "date": str(r.get("date", "")),
                  "main": [int(x) for x in r["main"]], "special": int(r["special"])}
                 for r in sorted(rows, key=lambda x: x["issue"])]
    raw = json.dumps(canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()

def start_experiment(rows, confirm):
    if confirm != "开始盲测": return False
    if not rows or check_dates(rows): raise ValueError("历史为空或日期异常")
    if experiment()[0]: raise ValueError("台账已有实验；须先归档整个台账")
    _, comps = predict12(rows, DEFAULT_WEIGHTS)
    ledger_add({"type": "start", "id": datetime.now(CN).strftime("EXP%Y%m%d%H%M%S%f"),
        "version": VERSION, "code": code_hash(), "weights": DEFAULT_WEIGHTS, "components": comps,
        "n": BLIND_N, "alpha": BLIND_ALPHA, "p0": BLIND_P0, "p1": BLIND_P1,
        "missed_rule": "漏记计为未命中", "draw_hm": list(DRAW_HM), "after_issue": rows[-1]["issue"],
        "baseline_rows": len(rows), "baseline_data_hash": history_hash(rows), "env": env_versions()})
    return True

def run_blind_test(rows, issue, draw_time=None, now=None):
    exp, recs = experiment()
    now = now or datetime.now(CN)
    if not exp: raise ValueError("尚未开始实验")
    if code_hash() != exp["code"] or env_versions() != exp["env"]:
        raise ValueError("代码或依赖版本已改变")
    if blind_sample_count(recs) >= exp["n"]: raise ValueError("实验已结束")
    check_history(rows, exp, recs)
    due = scheduled_draw(rows)
    if draw_time and draw_time != due: raise ValueError("开奖时间由程序推定，不接受手填")
    if now >= due: raise ValueError("已过本期开奖时间（或历史未更新），不能补录")
    if not next_issue_ok(rows[-1]["issue"], issue, rows[-1]["date"], due.strftime("%Y-%m-%d")):
        raise ValueError("必须是历史最新期的下一期")
    if any(r["type"] == "pred" and r["issue"] == issue for r in recs): raise ValueError("本期已预测")
    nums, comps = predict12(rows, exp["weights"])
    if comps != exp["components"]: raise ValueError("模型组件与冻结时不一致")
    return nums, ledger_add({"type": "pred", "exp": exp["id"], "issue": issue, "numbers": nums,
        "created_at": now.isoformat(), "draw_time": due.isoformat(),
        "cutoff_issue": rows[-1]["issue"], "data_hash": history_hash(rows)})

def verify_blind_test(issue, special, now=None, row=None):
    if isinstance(special, bool) or not isinstance(special, int) or not 1 <= special <= 49:
        raise ValueError("特码须为1—49整数")
    try: exp, recs = experiment()
    except MultiStart as exc:
        print("警告：", exc); return
    if not exp or issue <= exp["after_issue"]: return
    row = row or {"issue": issue, "date": "", "main": [], "special": special}
    done = [r for r in recs if r["type"] in ("result", "missed")]
    old = next((r for r in done if r["issue"] == issue), None)
    if old:
        if old["draw_hash"] == history_hash([row]): return  # 重试：放行补写历史
        raise ValueError("与台账已核验的开奖内容不一致")
    if blind_sample_count(recs) >= exp["n"]: return  # 实验结束后照常录历史
    pred = next((r for r in recs if r["type"] == "pred" and r["issue"] == issue), None)
    now = now or datetime.now(CN)
    if pred and now < datetime.fromisoformat(pred["draw_time"]): raise ValueError("未到开奖时间")
    ledger_add({"type": "result" if pred else "missed", "issue": issue, "special": special,
        "hit": bool(pred and special in pred["numbers"]), "draw_hash": history_hash([row]),
        "checked_at": now.isoformat()})

def blind_report(saved_hash, rows=None):
    """报告前必须验证最新外部锚点、哈希链、历史与预测命中。"""
    if not isinstance(saved_hash, str) or not saved_hash.strip():
        raise ValueError("必须输入最后一次预测保存到第三方的外部哈希")
    exp, recs = experiment()
    if not exp: return "尚未开始实验。"
    check_external_hash(saved_hash)
    rows = load_history() if rows is None else rows
    check_history(rows, exp, recs)
    done = [r for r in recs if r["type"] in ("result", "missed")]
    miss = [r["issue"] for r in done if r["type"] == "missed"]
    corrections = [r for r in recs if r["type"] == "correction"]
    # 命中只按预测记录号码与最终有效特码重新计算，不信任缓存 hit 字段。
    by_issue = {r["issue"]: r for r in rows}
    h = 0
    for rec in done:
        if rec["type"] == "result":
            row = by_issue.get(rec["issue"])
            if row and row["special"] in next((p["numbers"] for p in recs
                    if p["type"] == "pred" and p["issue"] == rec["issue"]), []):
                h += 1
    head = "实验%s：进度%s/%s，漏记%s %s，更正%s条" % (exp["id"], len(done), exp["n"], len(miss), miss, len(corrections))
    if len(done) < exp["n"]: return head + "\n未满样本量，不显示命中与p值。\n" + _correction_text(corrections)
    n = len(done); lo, hi = wilson(h, n)
    return head + "\n命中%s/%s=%.2f%%，95%%区间%.2f%%—%.2f%%，单侧p=%.4f，临界%s，%s\n%s" % (
        h, n, 100*h/n, 100*lo, 100*hi, binom_p_value(h, n, exp["p0"]), critical_hits(),
        "达到预设标准" if h >= critical_hits() else "未达到预设标准", _correction_text(corrections))

def _correction_text(corrections):
    if not corrections: return "无更正记录。"
    lines = ["更正明细："]
    for c in corrections:
        lines.append("第%s期：%s → %s；原因：%s；时间：%s" %
                     (c["issue"], c["old_value"], c["new_value"], c["reason"], c["corrected_at"]))
    return "\n".join(lines)

def correct_draw(rows, issue, new_special, reason, now=None):
    """追加式更正：保留原 result/missed 记录，追加 correction 事件。"""
    if not isinstance(reason, str) or not reason.strip(): raise ValueError("更正原因不能为空")
    if isinstance(new_special, bool) or not isinstance(new_special, int) or not 1 <= new_special <= 49:
        raise ValueError("新特码须为1—49整数")
    idx = next((i for i, r in enumerate(rows) if r["issue"] == issue), None)
    if idx is None: raise ValueError("历史中找不到该期")
    old = int(rows[idx]["special"])
    if old == new_special: raise ValueError("新旧特码相同，无需更正")
    candidate = dict(rows[idx]); candidate["special"] = new_special
    validate_record(candidate)
    exp, recs = experiment()
    if not exp or issue <= exp["after_issue"]: raise ValueError("该期不属于当前盲测实验")
    result = next((r for r in recs if r.get("type") == "result" and r.get("issue") == issue), None)
    if result is None: raise ValueError("该期没有可更正的已预测开奖结果")
    prior = [r for r in recs if r["type"] == "correction" and r["issue"] == issue]
    if prior and prior[-1]["new_value"] != old:
        # 允许台账已追加、历史保存中断后的幂等重试。
        if prior[-1]["new_value"] == new_special:
            rows[idx]["special"] = new_special
            save_history(rows)
            return "更正已恢复"
        raise ValueError("更正链旧值不连续，停止修改")
    expected_hash = prior[-1].get("draw_hash") if prior else result.get("draw_hash")
    if history_hash([rows[idx]]) != expected_hash:
        raise ValueError("当前完整开奖记录与台账不符，拒绝更正")
    revised = dict(rows[idx]); revised["special"] = new_special
    rec = {"type": "correction", "issue": issue, "old_value": old,
           "new_value": new_special, "draw_hash": history_hash([revised]),
           "reason": reason.strip(),
           "corrected_at": (now or datetime.now(CN)).isoformat()}
    h = ledger_add(rec)
    rows[idx]["special"] = new_special
    save_history(rows)
    return h

def add_draw(rows, issue, date_text, nums, now=None):
    d = parse_date(date_text)
    r = {"issue": issue, "date": d.strftime("%Y-%m-%d %H:%M:%S") if d else "",
         "main": nums[:6], "special": nums[6]}
    validate_record(r)
    if d is None or d.date() > (now or datetime.now(CN)).date(): raise ValueError("开奖日期无效")
    if rows:
        last = rows[-1]
        if not next_issue_ok(last["issue"], issue, last["date"], r["date"]) or check_dates([last, r]):
            raise ValueError("期号不连续或日期顺序错误")
        if os.path.exists(LEDGER) and (d.date() - parse_date(last["date"]).date()).days != 1:
            raise ValueError("盲测期间日期必须逐日连续")
    verify_blind_test(issue, r["special"], now, r)
    save_history(rows + [r]); rows.append(r)

def batch_import(rows):
    print("每行：期号,日期,6平码,特码（9列）；END结束")
    while True:
        s = input().strip()
        if s.upper() == "END": return rows
        try:
            p = [x.strip() for x in s.replace("，", ",").split(",")]
            if len(p) != 9: raise ValueError("必须9列")
            add_draw(rows, to_int_issue(p[0]), p[1], [int(x) for x in p[2:]])
            print("已保存")
        except Exception as exc: print("拒绝：", exc)

def scheduled_draw(rows):
    """按每日开奖、固定时刻推算下一期开奖时间。"""
    d = parse_date(rows[-1]["date"]) + timedelta(days=1)
    return datetime(d.year, d.month, d.day, *DRAW_HM, tzinfo=CN)

def check_external_hash(saved):
    es = ledger_read()
    preds = [e for e in es if e["rec"].get("type") == "pred"]
    if not preds or saved.strip() != preds[-1]["hash"]:
        raise RuntimeError("外部哈希不是最后一次预测的哈希；较早哈希或回滚状态一律拒绝")
    return "最后一次预测的外部哈希核对通过"

def env_versions():
    out = {"python": sys.version.split()[0]}
    for name in ("numpy", "sklearn"):
        try: out[name] = __import__(name).__version__
        except ImportError: out[name] = None
    return out

def check_history(rows, exp, recs):
    n = exp["baseline_rows"]
    if len(rows) < n or history_hash(rows[:n]) != exp["baseline_data_hash"]:
        raise ValueError("盲测基线历史被修改")
    if len({r["issue"] for r in rows}) != len(rows):
        raise ValueError("历史期号重复")
    by = {r["issue"]: r for r in rows}
    done = [r for r in recs if r.get("type") in ("result", "missed")]
    done_by = {}
    for rec in done:
        issue = rec.get("issue")
        if issue in done_by: raise ValueError("第%s期存在重复结果/漏记台账" % issue)
        done_by[issue] = rec
    pred_by = {}
    for rec in recs:
        if rec.get("type") == "pred":
            issue = rec.get("issue")
            if issue in pred_by: raise ValueError("第%s期存在重复预测台账" % issue)
            pred_by[issue] = rec
    # 逐期核对：实验开始后、429期窗口内每条已入历史记录必须且仅能对应一条结果/漏记。
    post = [r for r in rows[n:] if r["issue"] > exp["after_issue"]][:exp["n"]]
    # 直接改文件跳过期号也必须被发现，不能只检查实际存在的行。
    previous = rows[n-1] if n else None
    for row in post:
        if previous and not next_issue_ok(previous["issue"], row["issue"], previous["date"], row["date"]):
            raise ValueError("实验历史期号不连续：%s → %s" % (previous["issue"], row["issue"]))
        previous = row
    post_issues = {r["issue"] for r in post}
    for row in post:
        issue = row["issue"]
        rec = done_by.get(issue)
        if rec is None: raise ValueError("第%s期已入历史但缺少结果/漏记台账" % issue)
    for issue, pred in pred_by.items():
        if issue in post_issues and (issue not in done_by or done_by[issue]["type"] != "result"):
            raise ValueError("已预测的第%s期必须有且只有一条结果记录" % issue)
    # 结果/漏记事件必须能在历史中找到；防止台账孤立事件。
    for issue in done_by:
        if issue not in by: raise ValueError("第%s期台账结果尚未写入历史" % issue)
    # 更正链连续且最终值必须与历史特码一致。
    grouped = defaultdict(list)
    for rec in recs:
        if rec.get("type") == "correction": grouped[rec["issue"]].append(rec)
    # 每条结果记录都绑定完整开奖行；发生特码更正时，逐条重建并核对
    # 更正后的完整行哈希，避免更正后平码/日期被篡改而被误放行。
    for issue, result in done_by.items():
        row = by[issue]
        changes = grouped.get(issue, [])
        if not changes:
            if history_hash([row]) != result.get("draw_hash"):
                raise ValueError("第%s期历史与台账不符" % issue)
            continue
        if result.get("type") != "result":
            raise ValueError("第%s期更正没有对应预测结果" % issue)
        original = dict(row)
        original["special"] = result["special"]
        if history_hash([original]) != result.get("draw_hash"):
            raise ValueError("第%s期更正前的平码或日期与原始台账不符" % issue)
        expected = result["special"]
        for c in changes:
            if c["old_value"] != expected:
                raise ValueError("第%s期更正记录不连续" % issue)
            revised = dict(row)
            revised["special"] = c["new_value"]
            if c.get("draw_hash") != history_hash([revised]):
                raise ValueError("第%s期更正后的完整开奖记录哈希不符" % issue)
            expected = c["new_value"]
        if row["special"] != expected:
            raise ValueError("第%s期历史特码与更正链最终值不符" % issue)

def _compare(rows, c):
    n, w, base = c.get("planned_periods"), c["weights"], load_weights()
    if not isinstance(n, int) or n <= 0: raise ValueError("未事先登记评估期数")
    if any(not 0 <= v < float("inf") for v in w.values()) or sum(w.values()) <= 0:
        raise ValueError("候选权重非法")
    idx = [i for i, r in enumerate(rows) if r["issue"] > c["cutoff_issue"] and i >= 70][:n]
    if len(idx) < n: raise ValueError("样本未满 %s/%s，不显示结果" % (len(idx), n))
    a_only = b_only = 0
    for i in idx:
        a = rows[i]["special"] in predict12(rows[:i], w)[0]
        b = rows[i]["special"] in predict12(rows[:i], base)[0]
        a_only += a and not b; b_only += b and not a
    m = a_only + b_only
    return {"periods": n, "candidate_only": a_only, "official_only": b_only,
            "p": binom_p_value(a_only, m, 0.5) if m else None, "candidate": c,
            "baseline_weights": base, "data_hash": history_hash(rows[:idx[-1]+1]), "code": code_hash()}


# ===== V3.3.2 自动读取开奖数据 =====
AUTO_DATA_URL = "https://369777.cc/api/history-macau.json"
AUTO_FALLBACK_URL = "https://raw.githubusercontent.com/marksixdata/marksix-draws-dataset/main/data/macau.json"
AUTO_LAST_SOURCE_URL = AUTO_DATA_URL
AUTO_SOURCE_NAME = "369777 澳门历史开奖API（GitHub数据集备用）"
AUTO_META_FILE = os.path.join(BASE_DIR, "auto_data_source_v332.json")
AUTO_CONFLICT_FILE = os.path.join(BASE_DIR, "auto_data_conflicts_v332.json")
AUTO_CONFLICTS = []
AUTO_TIMEOUT = 8
AUTO_MAX_BYTES = 8 * 1024 * 1024


def fetch_remote_draws(url=None, timeout=AUTO_TIMEOUT):
    """读取澳门六合彩历史JSON；主API失败时回退到GitHub公开数据集。"""
    global AUTO_LAST_SOURCE_URL
    urls = [url] if url else [AUTO_DATA_URL, AUTO_FALLBACK_URL]
    errors = []
    for source_url in urls:
        try:
            req = urllib.request.Request(
                source_url,
                headers={"User-Agent": "LotteryV332-AutoReader/1.0", "Accept": "application/json"}
            )
            with urllib.request.urlopen(req, timeout=timeout) as response:
                status = getattr(response, "status", 200)
                if status != 200:
                    raise RuntimeError("HTTP状态异常：%s" % status)
                raw = response.read(AUTO_MAX_BYTES + 1)
            if len(raw) > AUTO_MAX_BYTES:
                raise RuntimeError("远程开奖数据超过安全大小限制")
            try:
                payload = json.loads(raw.decode("utf-8-sig"))
            except Exception as exc:
                raise RuntimeError("返回内容不是有效JSON：%s" % exc)
            if isinstance(payload, dict):
                candidates = [payload.get(k) for k in ("data", "records", "history", "results", "macau", "draws")]
                payload = next((x for x in candidates if isinstance(x, list)), None)
            if not isinstance(payload, list) or not payload:
                raise RuntimeError("远程开奖数据格式异常或为空")
            parsed = []
            seen = set()
            for idx, item in enumerate(payload, 1):
                if not isinstance(item, dict):
                    raise RuntimeError("远程第%s条不是对象" % idx)
                issue_raw = item.get("issue")
                d = parse_date(item.get("date", item.get("draw_time")))
                nums = item.get("numbers", item.get("main"))
                special = item.get("special")
                if not isinstance(nums, list) or len(nums) != 6:
                    raise RuntimeError("远程第%s条平码字段异常" % idx)
                # Normalize the raw fields before validation. Never call int() on
                # remote values first: doing so would silently truncate 7.5 to 7.
                row = normalize_record({
                    "issue": issue_raw,
                    "date": d.strftime("%Y-%m-%d %H:%M:%S") if d else "",
                    "main": nums,
                    "special": special,
                })
                if row is None:
                    raise RuntimeError("远程第%s条期号或号码无法按整数解析" % idx)
                validate_record(row)
                issue = row["issue"]
                if issue in seen:
                    raise RuntimeError("远程数据存在重复期号：%s" % issue)
                seen.add(issue)
                parsed.append(row)
            parsed.sort(key=lambda x: x["issue"])
            # Invalid issue/date pairs are quarantined by merge_remote_history.
            # Check date order only after those rows have been removed.
            for i in range(1, len(parsed)):
                if parsed[i]["issue"] <= parsed[i-1]["issue"]:
                    raise RuntimeError("远程期号顺序异常")
            AUTO_LAST_SOURCE_URL = source_url
            return parsed, hashlib.sha256(raw).hexdigest()
        except Exception as exc:
            errors.append("%s：%s" % (source_url, exc))
    raise RuntimeError("所有开奖数据源均读取失败：" + "；".join(errors))


def audit_remote_history(local_rows, remote_rows):
    """Read-only full-history comparison by draw date; never changes local records."""
    def issue_key(row):
        issue = int(row["issue"])
        d = parse_date(row.get("date"))
        if issue >= 1000000:
            return divmod(issue, 1000)
        return (d.year if d else None, issue)

    local_by_date = {}
    remote_by_date = {}
    for row in local_rows:
        d = parse_date(row.get("date"))
        if d:
            local_by_date.setdefault(d.date().isoformat(), []).append(row)
    for row in remote_rows:
        d = parse_date(row.get("date"))
        if d:
            remote_by_date.setdefault(d.date().isoformat(), []).append(row)

    overlap_dates = sorted(set(local_by_date) & set(remote_by_date))
    matched = 0
    number_conflicts = []
    issue_mismatches = []
    duplicate_dates = []
    for day in overlap_dates:
        locals_for_day = local_by_date[day]
        remotes_for_day = remote_by_date[day]
        if len(locals_for_day) != 1 or len(remotes_for_day) != 1:
            duplicate_dates.append(day)
            continue
        local = locals_for_day[0]
        remote = remotes_for_day[0]
        same_numbers = (list(local["main"]) == list(remote["main"])
                        and int(local["special"]) == int(remote["special"]))
        if same_numbers:
            matched += 1
        else:
            number_conflicts.append({
                "date": day, "local_issue": int(local["issue"]),
                "remote_issue": int(remote["issue"]),
                "local_main": list(local["main"]), "local_special": int(local["special"]),
                "remote_main": list(remote["main"]), "remote_special": int(remote["special"])
            })
        if issue_key(local) != issue_key(remote):
            issue_mismatches.append({
                "date": day, "local_issue": int(local["issue"]),
                "remote_issue": int(remote["issue"])
            })

    local_only = sorted(set(local_by_date) - set(remote_by_date))
    remote_only = sorted(set(remote_by_date) - set(local_by_date))
    common_start = max(min(local_by_date), min(remote_by_date)) if local_by_date and remote_by_date else None
    common_end = min(max(local_by_date), max(remote_by_date)) if local_by_date and remote_by_date else None
    return {
        "method": "date_keyed_read_only_full_history_comparison",
        "local_records": len(local_rows), "remote_records": len(remote_rows),
        "overlap_dates": len(overlap_dates), "matched_records": matched,
        "number_conflict_count": len(number_conflicts),
        "number_conflicts": number_conflicts[:50],
        "issue_mismatch_count": len(issue_mismatches),
        "issue_mismatches": issue_mismatches[:50],
        "duplicate_date_count": len(duplicate_dates),
        "duplicate_dates": duplicate_dates[:50],
        "local_only_date_count": len(local_only), "local_only_dates": local_only[:50],
        "remote_only_date_count": len(remote_only), "remote_only_dates": remote_only[:50],
        "overlap_start": common_start, "overlap_end": common_end,
        "overlap_consistent": not number_conflicts and not issue_mismatches and not duplicate_dates,
        "note": "仅表示两个数据集按日期重叠部分的对照结果；单边日期差异可能来自数据源覆盖范围，不直接判定本地缺期或远程错误。"
    }


def _year_days(year):
    return datetime(year, 12, 31).timetuple().tm_yday


def issue_problem(row):
    """Validate issue shape and reject impossible year/date combinations.

    Historical sources may omit draws on some calendar days, so a valid issue
    sequence can be lower than the calendar day-of-year. It must never be
    greater than that day. Legacy short IDs are limited to 1..999.
    """
    try:
        if not isinstance(row, dict):
            return "记录格式无效"
        issue = int(row["issue"])
    except (KeyError, TypeError, ValueError, OverflowError):
        return "期号格式无效"
    if issue < 1000000:
        # Legacy files may contain three-digit issue counters beyond 366.
        # Keep the historical 1..999 namespace; reject only the ambiguous
        # 1000..999999 range between short IDs and YYYYNNN full IDs.
        if 1 <= issue <= 999:
            return None
        return "旧版短期号必须在1—999范围内"
    year, seq = divmod(issue, 1000)
    if not 1 <= year <= 9999:
        return "期号年份无效"
    try:
        year_days = _year_days(year)
    except (ValueError, OverflowError):
        return "期号年份无效"
    if not 1 <= seq <= year_days:
        return "期号超出该年度范围"
    raw_date = row.get("date")
    date = parse_date(raw_date)
    if raw_date not in (None, "") and date is None:
        return "开奖日期格式无效"
    if date:
        if date.year != year:
            return "期号年份与开奖日期年份不一致"
        if seq > date.timetuple().tm_yday:
            return "期号序号大于开奖日期年度日序"
    return None


def detect_issue_gaps(previous_row, new_rows):
    """列出缺口和异常期号；格式错误或短长号混合时不抛出异常。"""
    gaps = []
    previous = None
    previous_record = None
    rows = [previous_row] + list(new_rows)
    def sort_key(row):
        try:
            return (0, int(row["issue"]))
        except (KeyError, TypeError, ValueError, OverflowError, AttributeError):
            return (1, 0)
    for row in sorted(rows, key=sort_key):
        try:
            actual = int(row["issue"]) if isinstance(row, dict) else None
        except (KeyError, TypeError, ValueError, OverflowError):
            actual = None
        if actual is None:
            gaps.append({"after_issue": previous, "expected_issue": None,
                         "actual_issue": None, "missing_count": None,
                         "reason": "期号格式无效"})
            continue
        problem = issue_problem(row)
        expected = None
        if previous is not None:
            previous_is_full = previous >= 1000000
            actual_is_full = actual >= 1000000
            # Short legacy IDs have no encoded year. Never run YYYYNNN rollover
            # arithmetic across a short/full boundary.
            if previous_is_full == actual_is_full:
                if previous_is_full:
                    previous_year = previous // 1000
                    actual_year = actual // 1000
                    if previous_year == actual_year:
                        expected = previous + 1
                    else:
                        previous_date = parse_date(previous_record.get("date")) if previous_record else None
                        actual_date = parse_date(row.get("date")) if isinstance(row, dict) else None
                        consecutive_new_year = (
                            actual_year == previous_year + 1
                            and previous_date is not None and actual_date is not None
                            and previous_date.month == 12 and previous_date.day == 31
                            and actual_date.month == 1 and actual_date.day == 1
                            and actual % 1000 == 1
                        )
                        if not consecutive_new_year:
                            gaps.append({
                                "after_issue": previous, "expected_issue": None,
                                "actual_issue": actual, "missing_count": None,
                                "reason": "跨年期号已重置；上一年实际末期可能早于365/366，无法按日历日推算缺口"
                            })
                else:
                    expected = previous + 1
        if problem:
            gaps.append({"after_issue": previous, "expected_issue": expected,
                         "actual_issue": actual, "missing_count": None, "reason": problem})
            continue
        if previous is not None and previous_is_full != actual_is_full:
            gaps.append({"after_issue": previous, "expected_issue": None,
                         "actual_issue": actual, "missing_count": None,
                         "reason": "短期号与完整期号交界，无法自动确认连续性；请核对历史转换"})
        elif expected is not None and actual > expected:
            missing, cursor = 0, expected
            if actual >= 1000000:
                while cursor // 1000 < actual // 1000:
                    missing += _year_days(cursor // 1000) - cursor % 1000 + 1
                    cursor = (cursor // 1000 + 1) * 1000 + 1
            gaps.append({"after_issue": previous, "expected_issue": expected,
                         "actual_issue": actual, "missing_count": missing + actual - cursor})
        previous = actual
        previous_record = row
    return gaps


def merge_remote_history(local_rows, remote_rows):
    """Append verified remote draws without ever deleting or rewriting local history.

    Existing local rows, including records with missing/legacy dates, are immutable
    during synchronization. Only remote rows are eligible for validation/rejection.
    """
    global AUTO_CONFLICTS
    AUTO_CONFLICTS = []
    local = {int(row["issue"]): dict(row) for row in local_rows}
    remote = {int(row["issue"]): dict(row) for row in remote_rows}

    # Validate remote candidates only. Never filter, quarantine, or remove local rows.
    for issue in list(remote):
        row = remote[issue]
        problem = issue_problem(row)
        if not problem and parse_date(row.get("date")) is None:
            problem = "远程记录缺少有效开奖日期"
        if problem:
            AUTO_CONFLICTS.append({
                "remote_issue": issue, "reason": problem + "，远程记录未导入",
                "record": dict(row), "source": "remote"
            })
            del remote[issue]

    local_values = list(local.values())
    latest_issue = max(local) if local else None
    dated_local = [(parse_date(row.get("date")), row) for row in local_values]
    dated_local = [(date, row) for date, row in dated_local if date is not None]
    latest_date = max((date for date, _ in dated_local), default=None)
    short_issue_mode = bool(local_values) and all(int(row["issue"]) < 1000 for row in local_values)
    local_by_date = {}
    for date, row in dated_local:
        local_by_date.setdefault(date.date(), row)

    merged = dict(local)
    added = 0
    for remote_issue in sorted(remote):
        row = remote[remote_issue]
        date = parse_date(row.get("date"))
        if date is None:
            AUTO_CONFLICTS.append({
                "remote_issue": remote_issue, "reason": "远程日期无效，未导入",
                "record": dict(row), "source": "remote"
            })
            continue

        existing = local.get(remote_issue)
        if existing is not None:
            existing_date = parse_date(existing.get("date"))
            same_numbers = (list(existing["main"]) == list(row["main"])
                            and int(existing["special"]) == int(row["special"]))
            if not same_numbers or (existing_date is not None
                                    and existing_date.date() != date.date()):
                AUTO_CONFLICTS.append({
                    "local_issue": remote_issue, "remote_issue": remote_issue,
                    "reason": "同一期号本地与远程内容不一致；保留本地",
                    "record": dict(row), "source": "remote"
                })
            # A matching issue with an empty local date is a duplicate, not a
            # reason to fill or rewrite the user's historical row.
            continue

        same_day = local_by_date.get(date.date())
        if same_day is not None:
            same_numbers = (list(same_day["main"]) == list(row["main"])
                            and int(same_day["special"]) == int(row["special"]))
            if not same_numbers or int(same_day["issue"]) != remote_issue:
                AUTO_CONFLICTS.append({
                    "date": date.date().isoformat(),
                    "local_issue": int(same_day["issue"]),
                    "remote_issue": remote_issue,
                    "reason": "同一开奖日期与本地记录不一致；保留本地",
                    "record": dict(row), "source": "remote"
                })
            continue

        issue = remote_issue
        if short_issue_mode:
            if latest_date is None:
                AUTO_CONFLICTS.append({
                    "remote_issue": remote_issue,
                    "reason": "本地短期号历史没有可用日期，无法安全确定年份；未导入",
                    "record": dict(row), "source": "remote"
                })
                continue
            if remote_issue < 1000000 or remote_issue // 1000 != date.year:
                AUTO_CONFLICTS.append({
                    "remote_issue": remote_issue,
                    "reason": "远程完整期号与开奖日期年份不一致；未导入",
                    "record": dict(row), "source": "remote"
                })
                continue
            if date.year != latest_date.year:
                AUTO_CONFLICTS.append({
                    "remote_issue": remote_issue,
                    "reason": "旧版短期号历史跨年，需先完成显式转换；未导入",
                    "record": dict(row), "source": "remote"
                })
                continue
            issue = remote_issue % 1000

        if latest_issue is not None and issue <= latest_issue:
            AUTO_CONFLICTS.append({
                "remote_issue": remote_issue, "reason": "远程记录不是本地最新期之后的新记录；未导入",
                "record": dict(row), "source": "remote"
            })
            continue
        if latest_date is not None and date.date() <= latest_date.date():
            AUTO_CONFLICTS.append({
                "remote_issue": remote_issue,
                "reason": "远程新记录日期不晚于本地最近有效日期；未导入",
                "record": dict(row), "source": "remote"
            })
            continue
        if issue in merged:
            AUTO_CONFLICTS.append({
                "local_issue": issue, "remote_issue": remote_issue,
                "reason": "期号冲突；保留本地",
                "record": dict(row), "source": "remote"
            })
            continue

        new_row = dict(row)
        new_row["issue"] = issue
        merged[issue] = new_row
        added += 1
        latest_issue = issue
        latest_date = date

    return sorted(merged.values(), key=lambda item: int(item["issue"])), added

def auto_update_history(rows=None, fetcher=None):
    """联网读取并安全合并。盲测台账独立存储；同步只追加真实开奖，不改写台账。"""
    rows = load_history() if rows is None else rows
    # 先验证台账完整性，但不因存在未完成实验而阻止真实开奖同步。
    # merge_remote_history 只允许补入新期号；任何已存在期号冲突都会整批拒绝。
    try:
        experiment()
    except Exception as exc:
        raise RuntimeError("盲测台账状态异常，自动同步停止：" + str(exc))
    fetcher = fetcher or fetch_remote_draws
    remote_rows, source_hash = fetcher()
    history_audit = audit_remote_history(rows, remote_rows)
    merged, added = merge_remote_history(rows, remote_rows)
    issue_gaps = detect_issue_gaps(merged[0], merged[1:]) if merged else []
    if added:
        save_history(merged)
    # 保存只读历史对照报告；不覆盖本地号码，也不触碰盲测台账。
    previous_items = []
    try:
        previous_report = safe_load(AUTO_CONFLICT_FILE, {})
        if isinstance(previous_report, dict) and isinstance(previous_report.get("items"), list):
            previous_items = previous_report["items"]
    except Exception:
        # A damaged conflict report must not block verified draw synchronization.
        previous_items = []
    combined_items = []
    seen_conflicts = set()
    for item in previous_items + list(AUTO_CONFLICTS):
        if not isinstance(item, dict):
            continue
        key = json.dumps(item, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        if key not in seen_conflicts:
            seen_conflicts.add(key)
            combined_items.append(item)
    conflict_report = {
        "updated_at": datetime.now(CN).isoformat(),
        "count": len(combined_items),
        "items": combined_items
    }
    safe_save(AUTO_CONFLICT_FILE, conflict_report)
    meta = {
        "source": AUTO_SOURCE_NAME,
        "url": AUTO_LAST_SOURCE_URL,
        "source_sha256": source_hash,
        "remote_records": len(remote_rows),
        "local_records": len(merged),
        "latest_issue": merged[-1]["issue"] if merged else None,
        "quarantined_conflicts": len(AUTO_CONFLICTS),
        "history_audit": history_audit,
        "synced_at": datetime.now(CN).isoformat(),
        "attribution": "CaiYouQuan / marksixdata; CC BY 4.0"
    }
    safe_save(AUTO_META_FILE, meta)
    return {"added": added, "total": len(merged), "latest_issue": merged[-1]["issue"] if merged else None,
            "source_hash": source_hash, "remote_records": len(remote_rows),
            "source_url": AUTO_LAST_SOURCE_URL, "history_audit": history_audit,
            "rows": merged, "conflicts": list(AUTO_CONFLICTS),
            "issue_gaps": issue_gaps}


def make_auto_prediction(rows):
    """自动预测下一期；不改动盲测预测入口，也不覆盖已有预测。"""
    if not rows:
        print("没有可用历史，跳过自动预测。")
        return None
    due = scheduled_draw(rows)
    now = datetime.now(CN)
    if now >= due:
        print("下一期预定时间已过，尚未读取到新期开奖；为避免过期预测，本次不生成预测。")
        return None
    old_func = globals()["next_draw_date"]
    try:
        globals()["next_draw_date"] = lambda history, issue: scheduled_draw(history)
        return make_prediction(rows, save=True)
    finally:
        globals()["next_draw_date"] = old_func


def startup_auto_update():
    """程序启动时联网同步；成功后自动生成普通预测。"""
    print("\\n========== 自动读取开奖数据 ==========")
    try:
        rows = load_history()
        result = auto_update_history(rows)
        rows = result["rows"]
        print("数据同步成功：新增%s期；本地共%s期；最新期号%s" %
              (result["added"], result["total"], result["latest_issue"]))
        print("数据源：", AUTO_SOURCE_NAME)
        # 旧盲测台账保留原样；存在未完成实验时只同步开奖，不生成普通预测，
        # 避免把普通预测与旧盲测流程混在一起。
        active_exp, _ = experiment()
        if rows and not active_exp:
            make_auto_prediction(rows)
        elif active_exp:
            print("检测到旧盲测台账：已保留原样；本次只更新真实开奖，不启动或改写盲测。")
        return rows
    except Exception as exc:
        print("自动读取未完成：", exc)
        print("不会用模拟号码替代真实开奖；可联网后重试，或使用菜单1手动导入。")
        try:
            local_rows = load_history()
            # 网络暂时不可用时，仅在没有进行中的盲测、且下一期开奖时间未过时，
            # 才允许用已保存的本地历史生成普通预测。
            try:
                active_exp, _ = experiment()
            except Exception:
                active_exp = True
            if local_rows and not active_exp:
                make_auto_prediction(local_rows)
            return local_rows
        except Exception as load_exc:
            print("本地历史读取失败：", load_exc)
            return []



class MultiStart(RuntimeError): pass
DRAW_HM = (21, 30)

class Tests(unittest.TestCase):
    def setUp(self):
        self.old, self.tmp = BASE_DIR, tempfile.TemporaryDirectory()
        set_dir(self.tmp.name)
        self.ml = globals()["ml_component_scores"]
        globals()["ml_component_scores"] = lambda rows, verbose=False: ({}, "测试关闭")
        rnd, day = random.Random(1), datetime(2025, 1, 1)
        self.rows = []
        for i in range(120):
            v = rnd.sample(range(1, 50), 7)
            self.rows.append({"issue": 2025001+i, "date": (day+timedelta(i)).strftime("%Y-%m-%d"),
                              "main": v[:6], "special": v[6]})
    def tearDown(self):
        globals()["ml_component_scores"] = self.ml
        set_dir(self.old); self.tmp.cleanup()
    def _go(self):
        start_experiment(self.rows, "开始盲测")
        return datetime(2025,5,1,12,tzinfo=CN), datetime(2025,5,1,22,tzinfo=CN)
    def _add(self, now, sp=3):
        add_draw(self.rows, 2025121, "2025-05-01", [1,2,4,5,6,7,sp], now)
    def test_end_and_retry(self):
        g = globals(); n, save = g["BLIND_N"], g["save_history"]
        g["BLIND_N"] = 1; t, late = self._go()
        def boom(x): raise OSError("x")
        g["save_history"] = boom
        self.assertRaises(OSError, self._add, late)
        g["save_history"] = save
        self.assertRaises(ValueError, self._add, late, 8)
        self._add(late); g["BLIND_N"] = n
        add_draw(self.rows, 2025122, "2025-05-02", [1,2,4,5,6,7,9], late+timedelta(1))
    def test_backfill_tamper_truncate(self):
        t, late = self._go()
        self.assertRaises(ValueError, run_blind_test, self.rows, 2025121, datetime(2025,5,3,21,30,tzinfo=CN), late)
        self.assertRaises(ValueError, run_blind_test, self.rows, 2025121, None, late)
        run_blind_test(self.rows, 2025121, None, t); self._add(late)
        self.rows[-1]["special"] = 8
        self.assertRaises(ValueError, run_blind_test, self.rows, 2025122, None, late)
        with open(LEDGER, encoding="utf-8") as f: L = f.readlines()
        with open(LEDGER, "w", encoding="utf-8") as f: f.writelines(L[:-1])
        self.assertRaises(RuntimeError, ledger_read)
    def test_rollover_and_approval(self):
        self.assertFalse(next_issue_ok(2025120, 2026001, "2025-04-30", "2026-01-01"))
        self.assertTrue(next_issue_ok(2025365, 2026001, "2025-12-31", "2026-01-01"))
        safe_save(CANDIDATE_FILE, {"weights": {"bayes": 9, "recent": -5}, "cutoff_issue": 2025090, "planned_periods": 5})
        self.assertRaises(ValueError, evaluate_candidate_weights, self.rows)
        run_research_learning(self.rows[:100], planned=5)
        evaluate_candidate_weights(self.rows)
        self.assertTrue(apply_approved_weights("批准", "测试", self.rows))

    def test_stats(self):
        self.assertEqual(critical_hits(), 121)
        self.assertGreaterEqual(binom_p_value(121, 429, BLIND_P1), .8)
        self.assertEqual(binom_p_value(0, 5, .5), 1)
        self.assertAlmostEqual(binom_p_value(5, 5, .5), 1/32)
        for bad in ((-1, 5, .5), (6, 5, .5), (0, 0, .5), (1, 5, 2)):
            self.assertRaises(ValueError, binom_p_value, *bad)
    def test_lunar_new_year(self):
        z = lambda d: zodiac_for_number(1, d)
        for y, (m, day) in CNY.items():
            first = datetime(y, m, day)
            index = lambda k: ZODIAC_ORDER[(ZODIAC_ORDER.index(BASE_NUMBER_ZODIAC[1]) + k - 2026) % 12]
            got = [z((first + timedelta(days=n)).strftime("%Y-%m-%d")) for n in (-1, 0, 1)]
            self.assertEqual(got, [index(y - 1), index(y), index(y)], y)
        self.assertEqual((z("2026-02-16"), z("2026-02-17"), z("2027-02-05"), z("2027-02-06")), ("蛇", "马", "马", "羊"))
        self.assertRaises(ValueError, z, "")
        self.assertRaises(ValueError, z, "2040-03-01")
        self.assertRaises(ValueError, z, "")
        self.assertRaises(ValueError, z, "2040-03-01")
    def test_no_leak_and_isolation(self):
        a = predict12(self.rows[:100], DEFAULT_WEIGHTS)
        for r in self.rows[100:]: r["special"] = 1
        self.assertEqual(a, predict12(self.rows[:100], DEFAULT_WEIGHTS))
        safe_save(os.path.join(BASE_DIR, "model_weights_v32.json"), {"weights": {"bayes": 1}})
        self.assertEqual(load_weights(), DEFAULT_WEIGHTS)
        run_backtest(self.rows, 5); run_research_learning(self.rows)
        self.assertFalse(os.path.exists(WEIGHTS_FILE))
        self.assertFalse(apply_approved_weights("yes", "x"))
    def test_blind_chain_missed(self):
        start_experiment(self.rows, "开始盲测")
        self.assertRaises(ValueError, start_experiment, self.rows, "开始盲测")
        now, draw = datetime(2025, 5, 1, 12, tzinfo=CN), datetime(2025, 5, 1, 21, 30, tzinfo=CN)
        self.assertRaises(ValueError, run_blind_test, self.rows, 2025121, draw, draw)
        run_blind_test(self.rows, 2025121, draw, now)
        self.assertRaises(ValueError, run_blind_test, self.rows, 2025121, draw, now)
        self.assertRaises(ValueError, verify_blind_test, 2025121, 3, now)
        r1 = {"issue": 2025121, "date": "2025-05-01 21:30:00", "main": [1,2,4,5,6,7], "special": 3}
        r2 = {"issue": 2025122, "date": "2025-05-02 21:30:00", "main": [1,2,4,5,6,7], "special": 4}
        verify_blind_test(2025121, 3, draw, r1); verify_blind_test(2025122, 4, draw, r2)
        self.rows.extend([r1, r2]); save_history(self.rows)
        latest = next(e["hash"] for e in reversed(ledger_read()) if e["rec"]["type"] == "pred")
        self.assertIn("漏记1", blind_report(latest, self.rows))
        with open(LEDGER, encoding="utf-8") as f: s = f.read()
        with open(LEDGER, "w", encoding="utf-8") as f: f.write(s.replace('"special":3', '"special":5'))
        self.assertRaises(RuntimeError, ledger_read)
    def test_blind_rejects_changed_history_prefix(self):
        start_experiment(self.rows, "开始盲测")
        now = datetime(2025, 5, 1, 12, tzinfo=CN)
        draw = datetime(2025, 5, 1, 21, 30, tzinfo=CN)
        run_blind_test(self.rows, 2025121, draw, now)
        changed = [dict(r) for r in self.rows]
        changed[10] = dict(changed[10], special=49 if changed[10]["special"] != 49 else 48)
        self.assertRaises(ValueError, run_blind_test, changed, 2025122, draw + timedelta(days=1), now)

    def test_history_and_files(self):
        self.assertTrue(check_dates([self.rows[1], dict(self.rows[0], issue=2025003)]))
        self.assertRaises(ValueError, add_draw, self.rows, 2025120, "2025-05-01", list(range(1, 8)))
        p = os.path.join(BASE_DIR, "a.json"); safe_save(p, [1])
        self.assertRaises(TypeError, safe_save, p, {1})
        self.assertEqual(safe_load(p, None), [1])


    def test_H1_bypass_add_draw_rejected(self):
        start_experiment(self.rows, "开始盲测")
        now = datetime(2025, 5, 1, 12, tzinfo=CN)
        run_blind_test(self.rows, 2025121, None, now)
        row = {"issue": 2025121, "date": "2025-05-01 21:30:00", "main": [1,2,4,5,6,7], "special": 3}
        changed = self.rows + [row]
        self.assertRaises(ValueError, check_history, changed, experiment()[0], experiment()[1])

    def test_C2_head_and_tail_deletion_rejected(self):
        start_experiment(self.rows, "开始盲测")
        os.remove(LEDGER + ".head")
        self.assertRaises(RuntimeError, ledger_read)
        # restore a valid state, then remove the final ledger row while keeping the anchor
        fresh = os.path.join(self.tmp.name, "second")
        os.makedirs(fresh, exist_ok=True)
        set_dir(fresh)
        start_experiment(self.rows, "开始盲测")
        with open(LEDGER, encoding="utf-8") as f: lines = f.readlines()
        with open(LEDGER, "w", encoding="utf-8") as f: f.writelines(lines[:-1])
        self.assertRaises(RuntimeError, ledger_read)

    def test_C5_old_external_hash_rejected(self):
        start_experiment(self.rows, "开始盲测")
        old = ledger_read()[-1]["hash"]
        run_blind_test(self.rows, 2025121, None, datetime(2025,5,1,12,tzinfo=CN))
        self.assertRaises(RuntimeError, check_external_hash, old)
        latest_pred = next(e["hash"] for e in reversed(ledger_read()) if e["rec"]["type"] == "pred")
        self.assertEqual(check_external_hash(latest_pred), "最后一次预测的外部哈希核对通过")

    def test_O1_append_only_correction(self):
        start_experiment(self.rows, "开始盲测")
        now = datetime(2025,5,1,12,tzinfo=CN); late = datetime(2025,5,1,22,tzinfo=CN)
        run_blind_test(self.rows, 2025121, None, now)
        add_draw(self.rows, 2025121, "2025-05-01", [1,2,4,5,6,7,3], late)
        before = [e["rec"] for e in ledger_read() if e["rec"]["type"] == "result"][0]
        correct_draw(self.rows, 2025121, 8, "开奖数据录入更正", late + timedelta(minutes=1))
        after = [e["rec"] for e in ledger_read() if e["rec"]["type"] == "result"][0]
        self.assertEqual(before, after)
        self.assertEqual(self.rows[-1]["special"], 8)
        latest = next(e["hash"] for e in reversed(ledger_read()) if e["rec"]["type"] == "pred")
        self.assertIn("更正1条", blind_report(latest, self.rows))

    def test_report_rejects_history_tamper(self):
        start_experiment(self.rows, "开始盲测")
        now = datetime(2025,5,1,12,tzinfo=CN); late = datetime(2025,5,1,22,tzinfo=CN)
        run_blind_test(self.rows, 2025121, None, now)
        add_draw(self.rows, 2025121, "2025-05-01", [1,2,4,5,6,7,3], late)
        latest = next(e["hash"] for e in reversed(ledger_read()) if e["rec"]["type"] == "pred")
        blind_report(latest, self.rows)
        self.rows[-1]["special"] = 9
        self.assertRaises(ValueError, blind_report, latest, self.rows)

    def test_correction_rejects_main_or_date_tamper(self):
        start_experiment(self.rows, "开始盲测")
        now = datetime(2025,5,1,12,tzinfo=CN); late = datetime(2025,5,1,22,tzinfo=CN)
        run_blind_test(self.rows, 2025121, None, now)
        add_draw(self.rows, 2025121, "2025-05-01", [1,2,4,5,6,7,3], late)
        correct_draw(self.rows, 2025121, 8, "更正测试", late + timedelta(minutes=1))
        latest = next(e["hash"] for e in reversed(ledger_read()) if e["rec"]["type"] == "pred")
        self.rows[-1]["main"][0] = 9
        self.assertRaises(ValueError, blind_report, latest, self.rows)

    def test_atomic_write_interruption(self):
        start_experiment(self.rows, "开始盲测")
        before = open(LEDGER, encoding="utf-8").read()
        real_replace = os.replace
        def fail_replace(src, dst): raise OSError("模拟写入中断")
        os.replace = fail_replace
        try:
            self.assertRaises(OSError, ledger_add, {"type":"probe"})
        finally:
            os.replace = real_replace
        self.assertEqual(open(LEDGER, encoding="utf-8").read(), before)
        self.assertEqual(len(ledger_read()), 1)




    def test_auto_prediction_saves_once_without_prompt(self):
        real_schedule = globals()["scheduled_draw"]
        globals()["scheduled_draw"] = lambda history: datetime.now(CN) + timedelta(days=1)
        try:
            first = make_auto_prediction(self.rows)
            second = make_auto_prediction(self.rows)
        finally:
            globals()["scheduled_draw"] = real_schedule
        self.assertEqual(first["issue"], self.rows[-1]["issue"] + 1)
        self.assertEqual(second["created_at"], first["created_at"])
        self.assertEqual(len(load_predictions()), 1)

    def test_auto_parse_and_merge(self):
        remote = [
            {"issue": "2025001", "date": "2025-01-01", "numbers": [1,2,3,4,5,6], "special": 7},
            {"issue": "2025002", "date": "2025-01-02", "numbers": [8,9,10,11,12,13], "special": 14},
        ]
        def fake_fetch():
            return ([{"issue": int(x["issue"]), "date": x["date"] + " 21:30:00",
                      "main": x["numbers"], "special": x["special"]} for x in remote], "abc")
        result = auto_update_history([], fetcher=fake_fetch)
        self.assertEqual(result["added"], 2)
        self.assertEqual(result["latest_issue"], 2025002)
        self.assertEqual(len(load_history()), 2)

    def test_full_history_audit_matches_short_and_full_issue_alias(self):
        local = [{"issue": 363, "date": "2026-12-29 21:30:00",
                  "main": [37,40,46,25,1,9], "special": 7}]
        remote = [{"issue": 2026363, "date": "2026-12-29 21:30:00",
                   "main": [37,40,46,25,1,9], "special": 7}]
        report = audit_remote_history(local, remote)
        self.assertEqual(report["matched_records"], 1)
        self.assertEqual(report["number_conflict_count"], 0)
        self.assertEqual(report["issue_mismatch_count"], 0)
        self.assertTrue(report["overlap_consistent"])

    def test_full_history_audit_reports_historical_differences_without_mutation(self):
        local = [
            {"issue": 2025001, "date": "2025-01-01", "main": [1,2,3,4,5,6], "special": 7},
            {"issue": 2025003, "date": "2025-01-03", "main": [8,9,10,11,12,13], "special": 14},
        ]
        remote = [
            {"issue": 2025001, "date": "2025-01-01", "main": [1,2,3,4,5,6], "special": 7},
            {"issue": 2025002, "date": "2025-01-02", "main": [15,16,17,18,19,20], "special": 21},
            {"issue": 2025003, "date": "2025-01-03", "main": [8,9,10,11,12,13], "special": 22},
        ]
        before = history_hash(local)
        report = audit_remote_history(local, remote)
        self.assertEqual(report["matched_records"], 1)
        self.assertEqual(report["remote_only_date_count"], 1)
        self.assertEqual(report["number_conflict_count"], 1)
        self.assertEqual(history_hash(local), before)

    def test_auto_conflict_quarantined_without_local_change(self):
        local = [dict(self.rows[0])]
        remote = [dict(self.rows[0], special=49 if self.rows[0]["special"] != 49 else 48)]
        before = history_hash(local)
        merged, added = merge_remote_history(local, remote)
        self.assertEqual(added, 0)
        self.assertEqual(history_hash(merged), before)
        self.assertEqual(len(AUTO_CONFLICTS), 1)

    def test_auto_reject_duplicate_remote_issue(self):
        payload = [
            {"issue": "2025001", "date": "2025-01-01", "numbers": [1,2,3,4,5,6], "special": 7},
            {"issue": "2025001", "date": "2025-01-02", "numbers": [8,9,10,11,12,13], "special": 14},
        ]
        raw = json.dumps(payload).encode()
        class FakeResponse:
            status = 200
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def read(self, n): return raw
        real_urlopen = urllib.request.urlopen
        urllib.request.urlopen = lambda *a, **k: FakeResponse()
        try:
            self.assertRaises(RuntimeError, fetch_remote_draws)
        finally:
            urllib.request.urlopen = real_urlopen

    def test_merge_legacy_short_issue_with_full_year_remote(self):
        local = [{"issue": 363, "date": "2026-12-29 21:30:00",
                  "main": [37,40,46,25,1,9], "special": 7}]
        remote = [
            {"issue": 2026362, "date": "2026-12-28 21:30:00",
             "main": [11,22,8,42,3,16], "special": 49},
            {"issue": 2026363, "date": "2026-12-29 21:30:00",
             "main": [37,40,46,25,1,9], "special": 7},
            {"issue": 2026364, "date": "2026-12-30 21:30:00",
             "main": [1,2,3,4,5,6], "special": 8},
        ]
        merged, added = merge_remote_history(local, remote)
        self.assertEqual(added, 1)
        self.assertEqual([r["issue"] for r in merged], [363, 364])
        self.assertEqual(merged[-1]["date"][:10], "2026-12-30")

    def test_conflict_quarantined_and_other_new_rows_imported(self):
        local = [
            {"issue": 80, "date": "2026-03-21 21:30:00", "main": [1,2,3,4,5,6], "special": 7},
            {"issue": 81, "date": "2026-03-22 21:30:00", "main": [8,9,10,11,12,13], "special": 17},
            {"issue": 363, "date": "2026-12-29 21:30:00", "main": [37,40,46,25,1,9], "special": 7},
        ]
        remote = [
            {"issue": 2026081, "date": "2026-03-22 21:30:00", "main": [21,18,17,48,9,42], "special": 3},
            {"issue": 2026364, "date": "2026-12-30 21:30:00", "main": [1,2,3,4,5,6], "special": 8},
        ]
        merged, added = merge_remote_history(local, remote)
        self.assertEqual(added, 1)
        self.assertEqual(merged[-1]["issue"], 364)
        self.assertEqual(merged[1]["special"], 17)
        self.assertEqual(len(AUTO_CONFLICTS), 1)
        self.assertEqual(AUTO_CONFLICTS[0]["date"], "2026-03-22")

    def test_auto_sync_allowed_with_active_blind_experiment(self):
        start_experiment(self.rows, "开始盲测")
        ledger_before = open(LEDGER, "rb").read()
        head_before = open(LEDGER + ".head", "rb").read()
        extra = {"issue": self.rows[-1]["issue"] + 1,
                 "date": (parse_date(self.rows[-1]["date"]) + timedelta(days=1)).strftime("%Y-%m-%d"),
                 "main": [1,2,3,4,5,6], "special": 7}
        result = auto_update_history(self.rows, lambda: (self.rows + [extra], "fixture"))
        self.assertEqual(result["added"], 1)
        self.assertEqual(len(result["rows"]), len(self.rows) + 1)
        self.assertEqual(open(LEDGER, "rb").read(), ledger_before)
        self.assertEqual(open(LEDGER + ".head", "rb").read(), head_before)
        exp, _ = experiment()
        self.assertIsNotNone(exp)


def main():
    set_dir(os.path.dirname(os.path.abspath(__file__)))
    startup_auto_update()
    menu = ("\n%s\n1导入开奖 2数据检查 3最近记录 4统计分析 5普通预测 6只读回测\n"
            "7研究学习 8评估候选 9批准权重 10开始盲测 11盲测预测 12盲测报告\n"
            "13导出记录 14旧权重审计 15单元测试 16更正特码 17联网更新/自动预测 0退出\n选择：" % APP_TITLE)
    while True:
        c = input(menu).strip()
        try:
            if c == "0": return
            if c == "17":
                rows = startup_auto_update()
                continue
            if c == "15":
                unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Tests)); continue
            rows = load_history()
            if c == "1": batch_import(rows)
            elif c == "2": print(check_dates(rows) or "日期检查通过")
            elif c == "3": show_recent(rows)
            elif c == "4": stats_menu(rows)
            elif c == "5": make_prediction(rows)
            elif c == "6":
                report = run_backtest_diagnostic(rows)
                print_backtest_diagnostic(report)
                stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                report_path = os.path.join(BASE_DIR, "backtest_diagnostic_v33_3_" + stamp + ".json")
                with open(report_path, "w", encoding="utf-8") as f:
                    json.dump(report, f, ensure_ascii=False, indent=2)
                print("\n诊断报告已另存：", os.path.basename(report_path))
                print("历史开奖、权重、预测记录及旧盲测台账均未修改。")
            elif c == "7": print(run_research_learning(rows, planned=int(input("事先登记评估期数："))))
            elif c == "8": print(evaluate_candidate_weights(rows))
            elif c == "9": print(apply_approved_weights(input("输入“批准”："), input("原因："), rows))
            elif c == "10": print(start_experiment(rows, input("冻结429期，输入“开始盲测”：")))
            elif c == "11":
                print("12码/哈希：", run_blind_test(rows, to_int_issue(input("期号："))))
            elif c == "12":
                h = input("输入最后一次预测保存到第三方的最新哈希（必填）：").strip()
                print(blind_report(h, rows))
            elif c == "13":
                es = ledger_read(); d = input("导出到目录：").strip()
                shutil.copy2(LEDGER, os.path.join(d, "blind_export.jsonl"))
                print("末端哈希（请发给他人或存到手机外）：", es[-1]["hash"])
            elif c == "14": print(audit_old_weights())
            elif c == "16":
                issue = to_int_issue(input("更正期号："))
                special = int(input("正确特码："))
                reason = input("更正原因：").strip()
                print("更正哈希：", correct_draw(rows, issue, special, reason))
        except Exception as exc:
            print("错误：", exc)

set_dir(os.path.dirname(os.path.abspath(__file__)))
if __name__ == "__main__":
    if os.environ.get("LOTTERY_RUN_TESTS") == "1":
        result = unittest.TextTestRunner(verbosity=2).run(
            unittest.defaultTestLoader.loadTestsFromTestCase(Tests))
        raise SystemExit(0 if result.wasSuccessful() else 1)
    else:
        main()