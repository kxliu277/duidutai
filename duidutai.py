#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
duidutai.py —— 对读台统一入口

一条命令，两份材料 → 分歧报告：

    python duidutai.py 材料A 材料B [--out out/] [--no-llm] [--llm-only]

流水线（三层职责分离）：
  发现：claims（规则基线）+ llm_augment（可选增强）→ 抽 claim、对齐、判冲突
  解释：attribute（确定性线索：限定词/口径桥/来源时点/方法）
  裁决：报告页，人勾选依据 → 规则给建议 → 确认

三种模式（用于评测对比）：
  --no-llm    纯规则基线（无 key 也能跑）
  --llm-only  纯 LLM 一次 prompt（不跑规则基线）
  默认        混合（规则基线 + LLM 增强补漏）

验收目标：任意同主题两篇，一条命令 ≤2 分钟出报告。
"""

import argparse
import hashlib
import json
import os
import sys
import time
from datetime import datetime, timezone

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

from ingest import ingest
from claims import extract as extract_claims
from align import align, canonical_metric
from attribute import attribute


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _metric_class(m):
    """度量类别归一（用于混合模式去重：LLM 的「宁德时代全固态电池能量密度」
    和规则的「能量密度」应归为同一类，避免重复）。"""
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


def _doc_text(doc):
    return "".join(b["text"] for b in doc["blocks"])


def _norm_metric(m):
    import unicodedata
    return "".join(ch for ch in unicodedata.normalize("NFKC", m) if not ch.isspace())


def _verify_quote(quote, doc):
    """逐字回链：quote 是否在 doc 里（归一化后子串匹配）。"""
    import unicodedata
    def norm(s):
        s = unicodedata.normalize("NFKC", s)
        return "".join(ch for ch in s if not ch.isspace())
    qn = norm(quote)
    if not qn:
        return False, -1, -1
    text = _doc_text(doc)
    tn = norm(text)
    pos = tn.find(qn)
    if pos < 0:
        return False, -1, -1
    return True, pos, pos + len(qn)


def _rules_mode(doc_a, doc_b, src_a, src_b):
    """纯规则基线：claims + align + attribute。"""
    ca = extract_claims(doc_a)
    cb = extract_claims(doc_b)
    pairs = align(doc_a, doc_b, ca, cb)
    results = []
    for p in pairs:
        res = attribute(p, doc_a, doc_b, src_a, src_b)
        results.append(res)
    return results, {"n_claims_a": len(ca), "n_claims_b": len(cb), "n_pairs": len(pairs)}


def _llm_mode(doc_a, doc_b):
    """纯 LLM：一次 prompt 抽取。"""
    from pipeline.llm_augment import augment
    items = augment(doc_a, doc_b)
    results = []
    for it in items:
        # 回链校验 quote
        aq = it.get("a_quote", "")
        bq = it.get("b_quote", "")
        a_ok, _, _ = _verify_quote(aq, doc_a)
        b_ok, _, _ = _verify_quote(bq, doc_b)
        results.append({
            "pair": {
                "metric": it.get("metric", ""),
                "a": {"value_raw": it.get("a_value", ""), "unit": "", "sentence": aq,
                      "metric_raw": it.get("metric", ""), "qualifiers": [],
                      "time": {}, "char_start": -1, "char_end": -1},
                "b": {"value_raw": it.get("b_value", ""), "unit": "", "sentence": bq,
                      "metric_raw": it.get("metric", ""), "qualifiers": [],
                      "time": {}, "char_start": -1, "char_end": -1},
            },
            "clues": [{"type": "llm", "evidence": it.get("reason", "")}],
            "suggestion": it.get("type_hint", "待核验"),
            "llm": it,
            "verified": {"a_quote_ok": a_ok, "b_quote_ok": b_ok},
        })
    return results, {"n_cases": len(items)}


def _hybrid_mode(doc_a, doc_b, src_a, src_b):
    """混合：LLM 优先（精确归因），规则基线只补 LLM 漏掉的（确定性兜底）。

    这样精确率接近 LLM、漏报率接近规则基线的并集——取长补短。
    """
    from pipeline.llm_augment import augment
    llm_items = augment(doc_a, doc_b)

    # 1. LLM 结果（回链通过才保留）
    results = []
    llm_classes = set()
    for it in llm_items:
        aq = it.get("a_quote", "")
        bq = it.get("b_quote", "")
        a_ok, _, _ = _verify_quote(aq, doc_a)
        b_ok, _, _ = _verify_quote(bq, doc_b)
        if not (a_ok and b_ok):
            continue  # 对不上原文的丢弃（AI 只搬运）
        results.append({
            "pair": {
                "metric": it.get("metric", ""),
                "a": {"value_raw": it.get("a_value", ""), "unit": "", "sentence": aq,
                      "metric_raw": it.get("metric", ""), "qualifiers": [],
                      "time": {}, "char_start": -1, "char_end": -1},
                "b": {"value_raw": it.get("b_value", ""), "unit": "", "sentence": bq,
                      "metric_raw": it.get("metric", ""), "qualifiers": [],
                      "time": {}, "char_start": -1, "char_end": -1},
            },
            "clues": [{"type": "llm", "evidence": it.get("reason", "")}],
            "suggestion": it.get("type_hint", "待核验"),
            "llm": it,
            "verified": {"a_quote_ok": a_ok, "b_quote_ok": b_ok},
        })
        llm_classes.add(_metric_class(it.get("metric", "")))

    # 2. 规则基线：只补充 LLM 没覆盖的「高置信」口径分歧（限定词/口径差异）
    ca = extract_claims(doc_a)
    cb = extract_claims(doc_b)
    pairs = align(doc_a, doc_b, ca, cb)
    rules_added = 0
    rule_classes = set()
    for p in pairs:
        cls = _metric_class(p["metric"])
        if cls in llm_classes:
            continue  # LLM 已覆盖该度量类别
        # 高置信过滤：只保留「口径限定词不同」的，且同一度量类别只留一条
        if p.get("relation") != "different_scope":
            continue
        if cls in rule_classes:
            continue
        rule_classes.add(cls)
        res = attribute(p, doc_a, doc_b, src_a, src_b)
        results.append(res)
        rules_added += 1

    stats = {"n_llm": len(llm_items), "n_llm_kept": len(results) - rules_added,
             "n_rules_added": rules_added, "n_merged": len(results)}
    return results, stats


def _build_report(doc_a, doc_b, results, meta, out_dir):
    """生成 JSON 报告 + 纯文本摘要（HTML 报告页由 report.py 生成）。"""
    os.makedirs(out_dir, exist_ok=True)

    report = {
        "meta": meta,
        "sources": {
            "a": {"title": meta["name_a"], "url": meta.get("url_a", ""),
                  "sha256": doc_a["sha256"], "chars": doc_a["chars"]},
            "b": {"title": meta["name_b"], "url": meta.get("url_b", ""),
                  "sha256": doc_b["sha256"], "chars": doc_b["chars"]},
        },
        "divergences": [],
    }

    for r in results:
        p = r["pair"]
        report["divergences"].append({
            "metric": p["metric"],
            "suggestion": r["suggestion"],
            "relation": p.get("relation", ""),
            "a": {
                "value": p["a"].get("value_raw", ""),
                "quote": p["a"].get("sentence", ""),
                "metric_raw": p["a"].get("metric_raw", ""),
            },
            "b": {
                "value": p["b"].get("value_raw", ""),
                "quote": p["b"].get("sentence", ""),
                "metric_raw": p["b"].get("metric_raw", ""),
            },
            "clues": r.get("clues", []),
        })

    json.dump(report, open(os.path.join(out_dir, "report.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=2)
    return report


def _print_summary(report, elapsed):
    n = len(report["divergences"])
    print("\n" + "=" * 60)
    print(f"对读台 · 分歧报告（{elapsed:.1f}s）")
    print("=" * 60)
    print(f"材料A：{report['sources']['a']['title']}（{report['sources']['a']['chars']} 字）")
    print(f"材料B：{report['sources']['b']['title']}（{report['sources']['b']['chars']} 字）")
    print(f"共检出 {n} 处候选分歧：\n")
    for d in report["divergences"]:
        print(f"  [{d['suggestion']}] {d['metric']}")
        print(f"      A: {d['a']['value']}  |  B: {d['b']['value']}")
        for c in d["clues"][:3]:
            print(f"        · [{c['type']}] {c['evidence']}")
    print(f"\n报告已写入 report.json；HTML 报告页由 report.py 生成。")
    if n == 0:
        print("未发现可对读的分歧（两篇材料可能无共同命题，或指标不重叠）。")


def main():
    ap = argparse.ArgumentParser(description="对读台：两份材料 → 分歧报告")
    ap.add_argument("a", help="材料A（文件或 URL）")
    ap.add_argument("b", help="材料B（文件或 URL）")
    ap.add_argument("--out", default=os.path.join(BASE, "out"), help="输出目录（默认 out/）")
    ap.add_argument("--name-a", default="材料A")
    ap.add_argument("--name-b", default="材料B")
    ap.add_argument("--url-a", default="")
    ap.add_argument("--url-b", default="")
    ap.add_argument("--no-llm", action="store_true", help="纯规则基线（不调 LLM）")
    ap.add_argument("--llm-only", action="store_true", help="纯 LLM（不跑规则基线）")
    args = ap.parse_args()

    t0 = time.time()
    doc_a = ingest(args.a)
    doc_b = ingest(args.b)

    src_a = {"url": args.url_a or doc_a.get("url", "")}
    src_b = {"url": args.url_b or doc_b.get("url", "")}

    if args.llm_only:
        results, stats = _llm_mode(doc_a, doc_b)
        mode = "纯 LLM"
    elif args.no_llm:
        results, stats = _rules_mode(doc_a, doc_b, src_a, src_b)
        mode = "纯规则基线"
    else:
        results, stats = _hybrid_mode(doc_a, doc_b, src_a, src_b)
        mode = "混合（规则+LLM）"

    meta = {
        "mode": mode,
        "name_a": args.name_a or doc_a.get("title", "材料A"),
        "name_b": args.name_b or doc_b.get("title", "材料B"),
        "url_a": args.url_a or doc_a.get("url", ""),
        "url_b": args.url_b or doc_b.get("url", ""),
        "generated_at": _now(),
        "stats": stats,
    }

    report = _build_report(doc_a, doc_b, results, meta, args.out)
    _print_summary(report, time.time() - t0)

    # 尝试生成 HTML 报告页（若 report.py 存在）
    try:
        from report import build_html
        build_html(report, args.out)
        print("HTML 报告已生成：out/report.html")
    except Exception as e:
        print(f"[report] HTML 报告未生成（{type(e).__name__}: {e}）", file=sys.stderr)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
