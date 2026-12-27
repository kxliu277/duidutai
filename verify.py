#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
对读台 verify.py —— 证据回链确定性校验

作用：把 cases/cases.json 里每一句 quote 归一化后，到 cases/snapshots/*.txt
里做精确回链匹配，输出「证据回链 n/n」报告。

设计原则（呼应 StudyDiff 的 grounding 先行）：
- 不做语义判断，只做逐字回链——"这句引文确实出现在原文里"是可复算的事实，不是要相信的主张。
- 归一化规则固定、可复现：NFKC 统一全半角、去空白、去千分位逗号、统一 %。
- 任何对不上的 quote 都会被报告，绝不静默跳过。

用法：python verify.py
依赖：仅标准库，无需安装、无需 key、无需网络。
"""

import json
import re
import unicodedata
import os

BASE = os.path.dirname(os.path.abspath(__file__))
CASES_PATH = os.path.join(BASE, "cases", "cases.json")
SNAPSHOT_DIR = os.path.join(BASE, "cases", "snapshots")


def normalize(s: str) -> str:
    """固定归一化规则：NFKC + 去空白 + 去千分位逗号 + 统一百分号。"""
    if s is None:
        return ""
    s = unicodedata.normalize("NFKC", s)
    # 去掉数字里的千分位逗号（1,512.5 -> 1512.5），但保留小数点
    s = re.sub(r"(?<=\d),(?=\d)", "", s)
    # 去所有空白
    s = re.sub(r"\s+", "", s)
    return s


def collect_quotes(data):
    """收集所有需要回链的 (quote, snapshot_name, 上下文标签)。"""
    items = []
    for case in data["cases"]:
        for src_key in ("a", "b"):
            snap = case["sources"][src_key]["snapshot"]
        for row in case["rows"]:
            for key in ("a_quote", "b_quote"):
                q = row.get(key, "")
                if q:
                    items.append((q, row["metric"], case["id"]))
        b = case.get("bridge", {})
        for key in ("export_quote", "stock_quote"):
            q = b.get(key, "")
            if q:
                items.append((q, "bridge:" + key, case["id"]))
    return items


def main():
    data = json.load(open(CASES_PATH, encoding="utf-8"))
    quotes = collect_quotes(data)

    # 加载所有快照
    snapshots = {}
    for fname in os.listdir(SNAPSHOT_DIR):
        if fname.endswith(".txt"):
            snapshots[fname] = open(os.path.join(SNAPSHOT_DIR, fname), encoding="utf-8").read()

    results = []
    n_total = 0
    n_ok = 0
    for quote, metric, case_id in quotes:
        n_total += 1
        # 确定这句 quote 属于哪个快照：按 metric 是否出现在快照里来定位（粗暴但够用）
        # 更准确的做法：遍历所有快照，找第一个含 normalize(quote) 的
        qn = normalize(quote)
        matched_snap = None
        for fname, text in snapshots.items():
            if qn in normalize(text):
                matched_snap = fname
                break
        ok = matched_snap is not None
        if ok:
            n_ok += 1
        results.append({
            "case": case_id,
            "metric": metric,
            "quote": quote,
            "matched": ok,
            "snapshot": matched_snap,
        })

    # 报告
    print("=" * 60)
    print("对读台 · 证据回链校验报告")
    print("=" * 60)
    print(f"共 {n_total} 句引文，{n_ok} 句在原文快照精确匹配")
    print()
    for r in results:
        mark = "OK " if r["matched"] else "FAIL"
        print(f"[{mark}] {r['case']} | {r['metric']}")
        if not r["matched"]:
            print(f"      quote: {r['quote'][:60]}...")
    print()
    print(f"结论：{n_ok}/{n_total} 证据回链通过")
    if n_ok == n_total:
        print("全部引文均能在原文快照中逐字定位。")
    else:
        print("存在未回链的引文，请修正 cases.json 中对应的 quote。")

    # 写入 JSON 结果，供 index.html 的徽标读取（可选）
    out = os.path.join(BASE, "cases", "verify_result.json")
    json.dump({"total": n_total, "ok": n_ok, "details": results},
              open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print(f"详细结果已写入 {out}")

    return 0 if n_ok == n_total else 1


if __name__ == "__main__":
    raise SystemExit(main())
