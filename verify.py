#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
对读台 verify.py —— 证据回链确定性校验

作用：把 cases/cases.json 里每一句 quote 归一化后，到它**自己声明的来源快照**里
做精确回链匹配，输出：
  - 「证据回链 n/n」报告
  - 每句 quote 在快照中的 char_start / char_end（供页面高亮定位）
  - 该句的前一段 / 本段 / 后一段原文上下文（供页面点开"核对原文"）

设计原则（呼应 StudyDiff 的 grounding 先行）：
- 不做语义判断，只做逐字回链——"这句引文确实出现在原文里"是可复算的事实。
- 每句 quote 只对它声明的那份来源（sources[side].snapshot）匹配，杜绝"别篇句子命中冒充通过"。
- 归一化规则固定、可复现，且保留归一化后字符到原文字符的索引映射。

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


def normalize_with_map(s: str):
    """NFKC + 去千分位逗号 + 去空白，返回 (归一化串, 归一化下标->原串下标映射)。

    映射数组 idxmap：idxmap[j] = 归一化串第 j 个字符对应原串的下标。
    这是为了在归一化后定位匹配位置时，能反推回原文的 char offset。
    """
    s = unicodedata.normalize("NFKC", s)
    idxmap = []
    out = []
    # 逐字符处理：跳过数字间千分位逗号和所有空白，其余保留
    for i, ch in enumerate(s):
        if ch.isspace():
            continue
        # 数字间逗号：判断前一输出字符和后一原字符是否都是数字
        if ch == ",":
            prev_digit = out and out[-1].isdigit()
            # 找下一个非空白的原字符
            nxt = None
            for j in range(i + 1, len(s)):
                if not s[j].isspace():
                    nxt = s[j]
                    break
            if prev_digit and nxt is not None and nxt.isdigit():
                continue
        out.append(ch)
        idxmap.append(i)
    return "".join(out), idxmap


def normalize(s: str) -> str:
    return normalize_with_map(s)[0]


def find_quote_in_text(quote, text):
    """在 text 里定位 quote（归一化后子串匹配），返回 (char_start, char_end) 或 None。"""
    qn, qmap = normalize_with_map(quote)
    if not qn:
        return None
    tn, tmap = normalize_with_map(text)
    pos = tn.find(qn)
    if pos < 0:
        return None
    # 归一化串 pos 对应原文下标 tmap[pos]；末尾字符 +1
    start = tmap[pos]
    end = tmap[pos + len(qn) - 1] + 1
    return start, end


def split_paragraphs(text):
    """按句号/换行切分段落，返回段落列表及每段在原文的 (start, end)。"""
    spans = []
    # 用简单规则：以换行或句号切分，保留句号
    boundary = r"(?<=[。！？\n])"
    parts = re.split(boundary, text)
    pos = 0
    for p in parts:
        if not p.strip():
            continue
        spans.append((pos, pos + len(p), p))
        pos += len(p)
    return spans


def paragraph_context(text, char_start, char_end):
    """返回包含 [char_start, char_end) 的那一段，以及前一段、后一段（各截断）。"""
    paras = split_paragraphs(text)
    idx = -1
    for i, (s, e, p) in enumerate(paras):
        if s <= char_start < e:
            idx = i
            break
    if idx < 0:
        return {"before": "", "hit": text[max(0, char_start - 60):char_end + 60],
                "after": "", "para_idx": -1}

    def clip(p, maxlen=240):
        return p if len(p) <= maxlen else p[:maxlen] + "…"

    before = clip(paras[idx - 1][2]) if idx - 1 >= 0 else ""
    hit = paras[idx][2]
    after = clip(paras[idx + 1][2]) if idx + 1 < len(paras) else ""
    return {"before": before, "hit": hit, "after": after, "para_idx": idx}


def collect_quotes(data):
    """收集需要回链的条目：每条绑定它自己声明的来源快照。"""
    items = []
    for case in data["cases"]:
        for row in case["rows"]:
            for side in ("a", "b"):
                q = row.get(side + "_quote", "")
                if q:
                    items.append({
                        "case_id": case["id"],
                        "metric": row["metric"],
                        "side": side,
                        "quote": q,
                        "snapshot": case["sources"][side]["snapshot"],
                    })
        b = case.get("bridge", {})
        for key in ("export_quote", "stock_quote"):
            q = b.get(key, "")
            if q:
                # bridge 引用统一归属来源 A（口径桥的出口/库存都出自 A 材料）
                items.append({
                    "case_id": case["id"],
                    "metric": "bridge:" + key,
                    "side": "a",
                    "quote": q,
                    "snapshot": case["sources"]["a"]["snapshot"],
                })
    return items


def main():
    data = json.load(open(CASES_PATH, encoding="utf-8"))
    quotes = collect_quotes(data)

    snapshots = {}
    for fname in os.listdir(SNAPSHOT_DIR):
        if fname.endswith(".txt"):
            snapshots[fname] = open(os.path.join(SNAPSHOT_DIR, fname), encoding="utf-8").read()

    results = []
    n_total = len(quotes)
    n_ok = 0
    for it in quotes:
        text = snapshots.get(it["snapshot"], "")
        loc = find_quote_in_text(it["quote"], text)
        ok = loc is not None
        if ok:
            n_ok += 1
            ctx = paragraph_context(text, loc[0], loc[1])
        else:
            ctx = {"before": "", "hit": "", "after": "", "para_idx": -1}
        results.append({
            "case_id": it["case_id"],
            "metric": it["metric"],
            "side": it["side"],
            "quote": it["quote"],
            "snapshot": it["snapshot"],
            "matched": ok,
            "char_start": loc[0] if ok else -1,
            "char_end": loc[1] if ok else -1,
            "context": ctx,
        })

    print("=" * 60)
    print("对读台 · 证据回链校验报告")
    print("=" * 60)
    print(f"共 {n_total} 句引文，{n_ok} 句在【各自声明的来源】中逐字定位")
    print()
    for r in results:
        mark = "OK " if r["matched"] else "FAIL"
        print(f"[{mark}] {r['case_id']} | {r['side']} | {r['metric']}")
        if r["matched"]:
            print(f"      snapshot={r['snapshot']} offset={r['char_start']}:{r['char_end']}")
        else:
            print(f"      quote: {r['quote'][:60]}...  (来源 {r['snapshot']} 中未命中)")
    print()
    print(f"结论：{n_ok}/{n_total} 证据回链通过")

    out = os.path.join(BASE, "cases", "verify_result.json")
    json.dump({"total": n_total, "ok": n_ok, "details": results},
              open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print(f"详细结果（含 char offset 与上下文）已写入 {out}")
    return 0 if n_ok == n_total else 1


if __name__ == "__main__":
    raise SystemExit(main())
