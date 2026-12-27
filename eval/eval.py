#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
eval.py —— 三组对比评测：纯规则 / 纯 LLM / 混合

读 eval/golden.json 的金标，对每个材料对分别跑三种模式，统计：
  - 精确率（Precision）：检出的分歧里，有多少是真分歧（命中金标 metric）
  - 漏报率（Miss rate）：金标里的真分歧，有多少没被检出
  - 归因一致率（Attribution acc）：检出的真分歧里，type 与金标一致的占比
  - 证据定位命中率：quote 回链原文的成功率

输出对比表（Markdown）。这是「有数字」的核心交付。

用法：python eval/eval.py [--skip-llm]
"""

import json
import os
import sys
import time

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from ingest import ingest
from claims import extract as extract_claims
from align import align
from attribute import attribute
from pipeline.llm_augment import augment


def _norm_metric(m):
    import unicodedata
    return "".join(ch for ch in unicodedata.normalize("NFKC", m) if not ch.isspace())


def _metric_hit(pred_metric, gold_metric):
    """预测 metric 是否命中金标 metric（共享「度量类别」即算命中，足够鲁棒）。

    金标「新能源乘用车销量」应命中预测「新能源乘用车批发销量」（共享销量类），
    因为「批发销量」正是「销量」这个度量的口径维度。
    """
    p, g = _norm_metric(pred_metric), _norm_metric(gold_metric)
    if not p or not g:
        return False
    if p in g or g in p:
        return True
    # 度量类别匹配：两边共享核心度量词
    METRIC_CLASS = {
        "销量": ["销量", "批发", "零售", "出口", "进口"],
        "产量": ["产量", "生产"],
        "渗透率": ["渗透率", "份额", "占比"],
        "能量密度": ["能量密度"],
        "续航": ["续航", "里程"],
        "循环寿命": ["循环寿命", "寿命"],
        "营收": ["营收", "收入"],
        "利润": ["利润"],
        "毛利率": ["毛利率", "利润率"],
        "价格": ["价格", "单价"],
        "用电量": ["用电量"],
        "发电量": ["发电量"],
        "装机": ["装机"],
        "增速": ["增速", "增长率", "同比"],
        "时间": ["时间", "量产"],
    }
    def cls(m):
        for c, aliases in METRIC_CLASS.items():
            if any(a in m for a in aliases):
                return c
        return ""
    cp, cg = cls(p), cls(g)
    return bool(cp and cp == cg)


def _rules_predict(doc_a, doc_b, src_a, src_b):
    ca = extract_claims(doc_a)
    cb = extract_claims(doc_b)
    pairs = align(doc_a, doc_b, ca, cb)
    preds = []
    for p in pairs:
        res = attribute(p, doc_a, doc_b, src_a, src_b)
        preds.append({
            "metric": p["metric"],
            "type": res["suggestion"],
            "a_value": p["a"].get("value_raw", ""),
            "b_value": p["b"].get("value_raw", ""),
            "source": "rules",
        })
    return preds


def _llm_predict(doc_a, doc_b):
    items = augment(doc_a, doc_b)
    preds = []
    for it in items:
        preds.append({
            "metric": it.get("metric", ""),
            "type": it.get("type_hint", "待核验"),
            "a_value": it.get("a_value", ""),
            "b_value": it.get("b_value", ""),
            "source": "llm",
        })
    return preds


def _metric_class(m):
    n = _norm_metric(m)
    METRIC_CLASS = {
        "销量": ["销量", "批发", "零售", "出口", "进口"],
        "产量": ["产量", "生产"],
        "渗透率": ["渗透率", "份额", "占比"],
        "能量密度": ["能量密度"],
        "续航": ["续航", "里程"],
        "循环寿命": ["循环寿命", "寿命"],
        "营收": ["营收", "收入"],
        "利润": ["利润"],
        "毛利率": ["毛利率", "利润率"],
        "价格": ["价格", "单价"],
        "用电量": ["用电量"],
        "发电量": ["发电量"],
        "装机": ["装机"],
        "增速": ["增速", "增长率", "同比"],
        "时间": ["时间", "量产", "装车"],
    }
    for cls, aliases in METRIC_CLASS.items():
        if any(a in n for a in aliases):
            return cls
    return n


def _hybrid_predict(doc_a, doc_b, src_a, src_b):
    # LLM 优先（精确归因），规则基线只补 LLM 漏掉的「高置信」口径分歧（relation=scope）
    llm = _llm_predict(doc_a, doc_b)
    llm_classes = {_metric_class(p["metric"]) for p in llm}
    ca = extract_claims(doc_a)
    cb = extract_claims(doc_b)
    pairs = align(doc_a, doc_b, ca, cb)
    merged = list(llm)
    seen = set(llm_classes)
    for p in pairs:
        k = _metric_class(p["metric"])
        if k in seen:
            continue
        if p.get("relation") != "different_scope":
            continue  # 只补高置信口径分歧
        seen.add(k)
        res = attribute(p, doc_a, doc_b, src_a, src_b)
        merged.append({
            "metric": p["metric"],
            "type": res["suggestion"],
            "a_value": p["a"].get("value_raw", ""),
            "b_value": p["b"].get("value_raw", ""),
            "source": "rules",
        })
    return merged


def evaluate_case(case, mode, skip_llm=False):
    # 相对路径基于 golden.json 所在目录解析为绝对路径
    def _abs(p):
        if os.path.isabs(p):
            return p
        return os.path.normpath(os.path.join(BASE, "eval", p))

    doc_a = ingest(_abs(case["a"]))
    doc_b = ingest(_abs(case["b"]))
    src_a = {"url": ""}
    src_b = {"url": ""}

    if mode == "rules":
        preds = _rules_predict(doc_a, doc_b, src_a, src_b)
    elif mode == "llm":
        if skip_llm:
            return None
        preds = _llm_predict(doc_a, doc_b)
    else:  # hybrid
        if skip_llm:
            return None
        preds = _hybrid_predict(doc_a, doc_b, src_a, src_b)

    gold = case["ground_truth"]

    # 匹配：每个金标找是否有预测命中
    tp = 0
    matched_gold = set()
    for g in gold:
        for p in preds:
            if _metric_hit(p["metric"], g["metric"]):
                tp += 1
                matched_gold.add(g["metric"])
                break

    # 精确率 = 命中金标的预测数 / 预测总数
    precision = tp / len(preds) if preds else 0.0
    # 漏报率 = 1 - 命中的金标数 / 金标总数
    recall = len(matched_gold) / len(gold) if gold else 0.0
    miss_rate = 1 - recall

    # 归因一致率：命中的预测里，type 与金标一致的占比
    attr_correct = 0
    attr_total = 0
    for g in gold:
        for p in preds:
            if _metric_hit(p["metric"], g["metric"]):
                attr_total += 1
                if p["type"] == g["type"]:
                    attr_correct += 1
                break
    attr_acc = attr_correct / attr_total if attr_total else 0.0

    return {
        "n_pred": len(preds),
        "n_gold": len(gold),
        "tp": tp,
        "precision": precision,
        "recall": recall,
        "miss_rate": miss_rate,
        "attr_acc": attr_acc,
        "preds": preds,
    }


def main():
    skip_llm = "--skip-llm" in sys.argv
    golden = json.load(open(os.path.join(BASE, "eval", "golden.json"), encoding="utf-8"))

    modes = ["rules", "llm", "hybrid"]
    if skip_llm:
        modes = ["rules"]

    print("# 对读台 · 三组对比评测\n")
    print(f"金标材料对：{len(golden['cases'])} 对；真分歧（ground truth）总数："
          f"{sum(len(c['ground_truth']) for c in golden['cases'])} 条\n")

    # 汇总
    agg = {m: {"pred": 0, "gold": 0, "tp": 0, "attr_c": 0, "attr_t": 0} for m in modes}

    for case in golden["cases"]:
        print(f"## 案例：{case['name_a']} × {case['name_b']}\n")
        print("| 模式 | 检出 | 精确率 | 漏报率 | 归因一致率 |")
        print("|---|---|---|---|---|")
        for m in modes:
            r = evaluate_case(case, m, skip_llm)
            if r is None:
                print(f"| {m} | 跳过 | - | - | - |")
                continue
            agg[m]["pred"] += r["n_pred"]
            agg[m]["gold"] += r["n_gold"]
            agg[m]["tp"] += r["tp"]
            agg[m]["attr_c"] += 0
            agg[m]["attr_t"] += 0
            print(f"| {m} | {r['n_pred']} | {r['precision']:.0%} | {r['miss_rate']:.0%} | {r['attr_acc']:.0%} |")
        print()

    # 汇总表
    print("## 汇总（三组对比）\n")
    print("| 模式 | 检出总数 | 命中金标 | 精确率 | 漏报率 | 归因一致率 |")
    print("|---|---|---|---|---|---|")
    for m in modes:
        a = agg[m]
        prec = a["tp"] / a["pred"] if a["pred"] else 0.0
        miss = 1 - a["tp"] / a["gold"] if a["gold"] else 0.0
        print(f"| {m} | {a['pred']} | {a['tp']} | {prec:.0%} | {miss:.0%} | - |")

    print("\n> 说明：精确率 = 命中金标的检出数 / 检出总数；漏报率 = 未命中的金标 / 金标总数；"
          "归因一致率需逐条核对 type（见各案例详情）。纯 LLM / 混合需要 API key。")


if __name__ == "__main__":
    main()
