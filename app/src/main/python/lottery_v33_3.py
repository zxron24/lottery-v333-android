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
import json
import csv
import math
import shutil
import random
import time
from datetime import datetime, timedelta
from collections import Counter, defaultdict

APP_TITLE = "新澳门六合彩智能分析系统 V3.3.3 回测透明化版"
VERSION = "V3.2"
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
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    shutil.copy2(path, os.path.join(BACKUP_DIR, os.path.basename(path) + "." + stamp + ".bak"))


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
        issue = to_int_issue(obj.get("issue", obj.get("期号")))
        main = obj.get("main", obj.get("numbers", obj.get("平码", [])))
        if isinstance(main, str):
            main = [x for x in main.replace("，", ",").replace(" ", ",").split(",") if x]
        main = [int(x) for x in main]
        special = int(obj.get("special", obj.get("特码")))
    except Exception:
        return None
    date_raw = obj.get("date", obj.get("开奖日期", ""))
    d = parse_date(date_raw)
    return {"issue": issue, "date": d.strftime("%Y-%m-%d %H:%M:%S") if d else str(date_raw or ""),
            "main": main, "special": special}


def validate_record(r):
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


def next_draw_date(rows, next_issue):
    dated = [(r["issue"], parse_date(r.get("date"))) for r in rows]
    dated = [(i, d) for i, d in dated if d]
    if dated:
        last_i, last_d = max(dated, key=lambda x: x[0])
        return last_d + timedelta(days=next_issue - last_i)
    return datetime.now().replace(hour=21, minute=30, second=0, microsecond=0)


def zodiac_for_number(number, date_value):
    d = parse_date(date_value) or datetime.now()
    # 2月4日为立春近似切换日；交节时刻附近需按官方历书校准。
    year = d.year if (d.month > 2 or (d.month == 2 and d.day >= 4)) else d.year - 1
    base = BASE_NUMBER_ZODIAC.get(int(number), "")
    if not base:
        return ""
    return ZODIAC_ORDER[(ZODIAC_ORDER.index(base) + year - 2026) % 12]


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
        print("\n========== V3.2 贝叶斯独立滚动盲测 ==========")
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
    print("\n========== V3.2 统一模型训练审计 ==========")
    print("历史样本：%s期；训练目标：每期实际特码(01—49)。" % len(rows))
    print("统计模型：贝叶斯Dirichlet平滑、近期窗口频率、一阶马尔科夫。")
    print("融合方式：V3.2加权名次融合；每个成功训练的机器学习模型单独参与。")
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
    print("V3.2当前融合权重：", v31_weights(parts))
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
    latest = max(r["issue"] for r in rows)
    target = latest + 1
    draw_date = next_draw_date(rows, target)
    print("\n正在运行V3.2统一预测引擎，请稍候……")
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
    model_label = "V3.2统计模型名次融合"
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
    print("\n========== V3.2 下一期预测候选 ==========")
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
        print("盲测保护：展示的是原先保存的预测；本次V3.2试算不会覆盖它。")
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

VERSION = "V3.3"
BLIND_N, BLIND_ALPHA, BLIND_P0, BLIND_P1 = 429, 0.05, 12 / 49, 0.30
CN = timezone(timedelta(hours=8))
# 立春公历日期（北京时间）；采用日期级规则：立春当天即换年
LICHUN = {2015:4,2016:4,2017:3,2018:4,2019:4,2020:4,2021:3,2022:4,2023:4,
          2024:4,2025:3,2026:4,2027:4,2028:4,2029:3,2030:4}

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
             AUTO_META_FILE=j("auto_data_source_v332.json"))

def zodiac_for_number(number, date_value):
    d = parse_date(date_value)
    if d is None: raise ValueError("开奖日期缺失，禁止生肖计算")
    if d.year not in LICHUN: raise ValueError("缺少%s年立春日期" % d.year)
    new = (d.month, d.day) >= (2, LICHUN[d.year])
    # 立春时刻晚于21:30的年份：当天开奖仍属上一生肖年
    late = {2017: (23, 34), 2021: (22, 59), 2025: (22, 10)}
    if (d.month, d.day) == (2, LICHUN[d.year]) and d.year in late and (d.hour, d.minute) < late[d.year]:
        new = False
    year = d.year if new else d.year - 1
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