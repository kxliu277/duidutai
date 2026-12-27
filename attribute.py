#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
attribute.py —— 分歧归因线索（确定性，只给线索+证据，不给结论）

对每一对分歧候选（来自 align.py），产出「假设—证据」线索：

  1. 限定词差异：两边的口径限定词（批发/零售、含/不含、名义/实际、样品/量产…）不同
     → 指向「口径分歧」的线索，附双方原句中的限定词 span。
  2. 口径桥试算：在双方原文所有数字里，搜索是否存在 C 使得 A−B≈C 或 A≈B+C
     → 若存在，说明数值差可被第三个数解释，指向「口径分歧」。
  3. 来源/时点差异：来源 url、统计期、发布时间不同 → 指向「数据分歧」的线索。
  4. 方法词：模型/假设/情形词出现 → 指向「方法分歧」。

设计原则（呼应 StudyDiff 的 grounding 先行 + 本工具「AI 只搬运不裁判」）：
- 每一条线索都必须能回链到原文（带 span / 原文片段），不能凭空给结论。
- 输出的是「候选归因 + 证据 + 还缺什么」，最终由人在报告页勾选确认。
"""

import re
import unicodedata

# 口径限定词分组：不同组之间出现差异 = 口径分歧的强信号
SCOPE_GROUPS = {
    "渠道": ["批发", "零售", "终端", "厂商", "经销商"],
    "含不含": ["含出口", "不含出口", "含税", "不含税", "含整车", "含CKD"],
    "价态": ["名义", "实际", "不变价", "现价"],
    "统计范围": ["全口径", "规模以上", "限额以上", "全社会", "全国"],
    "时间": ["累计", "单月", "当月", "季度", "上半年", "全年", "年初以来"],
    "电池形态": ["全电池", "电芯", "半固态", "全固态", "液态", "固态"],
    "阶段": ["样品", "量产", "目标", "规划", "指标", "实测", "标称", "快报", "初值", "终值", "预测", "预计", "估计"],
}

# 方法/假设词（指向方法分歧）
METHOD_WORDS = ["假设", "模型", "估计", "测算", "预测", "情景", "情形", "参数", "PUE",
                "IRR", "折现率", "贴现", "假设条件", "敏感性"]

# 数据来源/时点词（指向数据分歧）
DATA_WORDS = ["来源", "统计", "监测", "调研", "样本", "抽样", "快报", "终值", "初值",
              "核实", "修正", "1-10月", "1-11月", "截至", "报告期"]


def _norm(s: str) -> str:
    return "".join(ch for ch in unicodedata.normalize("NFKC", s) if not ch.isspace())


def _find_span(sentence: str, word: str):
    """在句子里找 word，返回 (start, end) 或 None。"""
    i = sentence.find(word)
    if i < 0:
        return None
    return i, i + len(word)


def scope_diff(a: dict, b: dict):
    """限定词差异线索。返回 list of dict。"""
    clues = []
    for group, words in SCOPE_GROUPS.items():
        in_a = [w for w in words if w in a["sentence"]]
        in_b = [w for w in words if w in b["sentence"]]
        if in_a and in_b and set(in_a) != set(in_b):
            clues.append({
                "type": "scope",
                "group": group,
                "a_words": in_a,
                "b_words": in_b,
                "a_span": [_find_span(a["sentence"], w) for w in in_a],
                "b_span": [_find_span(b["sentence"], w) for w in in_b],
                "evidence": f"A 用 {in_a}，B 用 {in_b}",
            })
    return clues


def bridge_trial(a: dict, b: dict, doc_a: dict, doc_b: dict):
    """口径桥试算：在双方原文所有数字里搜索 C 使 A−B≈C（或 B−A≈C）。

    返回 list of dict，每项是找到的桥式候选 + 证据数字的原文 span。
    """
    va, vb = a.get("value"), b.get("value")
    if va is None or vb is None:
        return []
    diff = abs(va - vb)
    if diff < 1e-9:
        return []

    bridges = []
    # 在双方原文里搜「带单位的数字」作为桥式候选 C（裸数字噪声太大，弃用）
    num_re = re.compile(
        r"(?P<n>(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s*(?P<u>万?辆|万台|亿?千瓦时|GWh|MWh|kWh|Wh/kg|亿千瓦|万千瓦|GW|MW|亿|万元|亿元|元|美元|个百分点|倍|吨|公斤|克|公里|千米|km|℃)"
    )
    for doc, side in ((doc_a, "a"), (doc_b, "b")):
        text = doc.get("text", "") or "".join(b["text"] for b in doc.get("blocks", []))
        for m in num_re.finditer(text):
            c = float(m.group("n").replace(",", ""))
            if c == 0:
                continue
            # 桥式候选 C 的量级要合理：应小于 A、B（是"差"的量级），排除凑数
            if c > max(va, vb) * 1.1:
                continue
            # 桥式：diff ≈ c（允许 5% 误差）
            if diff > 0 and abs(diff - c) / max(diff, c, 1e-9) < 0.05:
                bridges.append({
                    "type": "bridge",
                    "formula": f"{va} − {vb} = {diff:.2f} ≈ {m.group('n')}{m.group('u')}",
                    "c_value": c,
                    "c_raw": m.group(0),
                    "side": side,
                    "char_start": m.start(),
                    "char_end": m.end(),
                    "evidence": f"数值差 {diff:.2f} 近似等于原文中的 {m.group(0)}",
                })
    # 去重
    seen = set()
    uniq = []
    for b in bridges:
        k = (b["c_raw"], b["side"], b["char_start"])
        if k in seen:
            continue
        seen.add(k)
        uniq.append(b)
    return uniq[:3]  # 最多 3 条，避免淹没


def source_time_diff(a: dict, b: dict, src_a: dict, src_b: dict):
    """来源/时点差异线索。"""
    clues = []
    url_a = src_a.get("url", "")
    url_b = src_b.get("url", "")
    if url_a and url_b and url_a != url_b:
        clues.append({"type": "source", "evidence": f"来源不同：{url_a} vs {url_b}"})
    ta = a.get("time", {}).get("raw", "")
    tb = b.get("time", {}).get("raw", "")
    if ta and tb and _norm(ta) != _norm(tb):
        clues.append({"type": "period", "evidence": f"统计期/时点不同：A={ta}，B={tb}"})
    return clues


def method_diff(a: dict, b: dict):
    """方法/假设词线索。"""
    clues = []
    for w in METHOD_WORDS:
        in_a = w in a["sentence"]
        in_b = w in b["sentence"]
        if in_a and in_b:
            clues.append({"type": "method", "evidence": f"双方都出现方法/假设词「{w}」",
                          "a_span": _find_span(a["sentence"], w),
                          "b_span": _find_span(b["sentence"], w)})
        elif in_a or in_b:
            clues.append({"type": "method", "evidence": f"仅 {'A' if in_a else 'B'} 出现「{w}」"})
    return clues


def attribute(pair: dict, doc_a: dict, doc_b: dict, src_a: dict, src_b: dict):
    """对一个分歧候选对，产出归因线索集合。

    返回 {"pair": pair, "clues": [...], "suggestion": "候选归因建议（可解释）"}
    """
    a, b = pair["a"], pair["b"]
    clues = []
    clues += scope_diff(a, b)
    clues += bridge_trial(a, b, doc_a, doc_b)
    clues += source_time_diff(a, b, src_a, src_b)
    clues += method_diff(a, b)

    # 确定性建议标签：按优先级
    suggestion = "待核验"
    types = {c["type"] for c in clues}
    if pair.get("relation") == "different_scope" or "scope" in types or "bridge" in types:
        suggestion = "口径分歧"
    elif "method" in types:
        suggestion = "方法分歧"
    elif "source" in types or "period" in types:
        suggestion = "数据分歧"

    return {"pair": pair, "clues": clues, "suggestion": suggestion}


def main():
    import sys
    sys.path.insert(0, ".")
    from ingest import ingest
    from claims import extract
    from align import align
    if len(sys.argv) < 3:
        sys.exit("用法：python attribute.py <材料A> <材料B>")
    da, db = ingest(sys.argv[1]), ingest(sys.argv[2])
    ca, cb = extract(da), extract(db)
    pairs = align(da, db, ca, cb)
    for p in pairs:
        res = attribute(p, da, db, da, db)
        print(f"\n[{res['suggestion']}] {p['metric']}: A={p['a']['value_raw']}{p['a']['unit']} vs B={p['b']['value_raw']}{p['b']['unit']}")
        for c in res["clues"]:
            print(f"   - [{c['type']}] {c['evidence']}")


if __name__ == "__main__":
    main()
