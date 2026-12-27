#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
align.py —— 跨文对齐 + 冲突判定（确定性）

把两份材料的 Claim 集合，按「同一指标 × 可比较」原则配对，判出每对的关系：

    relation ∈ {
        "same_value",      # 同类同值（一致，不构成分歧）
        "conflict",        # 同类但数值差异显著（候选分歧，需归因）
        "different_scope", # 口径不同（限定词不同，候选口径分歧）
        "different_period",# 时点/统计期不同
        "incomparable",    # 不可比（指标不同 / 单位不同）
    }

关键设计：
- 指标同义词归一：把「批发销量」「厂商批发」「批发」归一到一个规范指标，才能跨文配对。
- blocking：同实体 × 同指标 才进入比对，避免 O(n²) 全量比对。
- 数值容差：相对差异 < tol 视为「同值」，否则「冲突」。
- 每对都带双方 Claim 的原文 span，供下游回链高亮。
"""

import re
import unicodedata

# 相对容差：|a-b|/max < tol 视为同值
TOL = 0.02

# 指标同义词表：规范指标 -> 别名列表。只合并「真同义」，不合并口径差异词。
# 注意：「渗透率」单独成类，不与「份额/占比」合并（份额/占比太泛，任何比例都能叫，
# 合并会造成跨主体硬配）。「零售」「批发」是口径差异信号，也不合并。
SYNONYMS = {
    "渗透率": ["渗透率", "市场渗透率", "零售渗透率", "批发渗透率"],
    "份额": ["份额", "占比", "市占率", "市场占有率"],
    "能量密度": ["能量密度"],
    "续航": ["续航", "续航里程", "里程"],
    "循环寿命": ["循环寿命", "寿命"],
    "放电": ["放电", "放电效率"],
    "营收": ["营收", "收入", "营业收入"],
    "利润": ["利润", "净利", "净利润", "利润总额"],
    "毛利率": ["毛利率", "利润率", "销售利润率"],
    "价格": ["价格", "单价", "售价"],
    "用电量": ["用电量", "全社会用电量"],
    "发电量": ["发电量"],
    "装机": ["装机", "装机容量", "累计装机"],
    "产量": ["产量", "生产", "生产量"],
}

# 实体/主体提示（用于 blocking 的粗粒度主体，防止不同主体硬配）
ENTITY_HINTS = ["宁德时代", "比亚迪", "长安", "奇瑞", "奔驰", "国轩", "乘用车", "新能源",
                "纯电动", "插混", "增程式", "固态", "半固态", "全固态", "燃油", "德系",
                "日系", "美系", "自主", "合资", "豪华", "豪华车", "常规", "普通", "主流",
                "B级", "A0级", "A00级", "A级", "狭义", "纯汽油", "混动", "普混"]


def _subject(sentence: str, metric_raw: str) -> str:
    """提取 claim 的主体/品类词（用于跨文比对时防止不同主体硬配）。

    主体词优先从 metric_raw 里取（指标名前的修饰），再回退到整句的实体提示。
    """
    m = metric_raw
    for e in ENTITY_HINTS:
        if e in m:
            return e
    for e in ENTITY_HINTS:
        if e in sentence:
            return e
    return ""


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKC", s)
    return "".join(ch for ch in s if not ch.isspace())


def canonical_metric(metric_raw: str) -> str:
    """把指标原文归一到一个规范指标名（真同义才合并）。

    若命中同义词表 → 规范名；否则返回原文归一化。这样「零售」和「批发」
    不会被合并（它们作为口径差异信号保留在 metric_raw 里）。
    """
    m = _norm(metric_raw)
    for canon, aliases in SYNONYMS.items():
        for a in aliases:
            if a in m:
                return canon
    return m


def _entity(sentence: str) -> str:
    """粗粒度主体识别：命中实体提示则返回，否则按句首提取。"""
    for e in ENTITY_HINTS:
        if e in sentence:
            return e
    return ""


def _same_entity(a: str, b: str) -> bool:
    if not a or not b:
        return True  # 都无主体则不设限（由指标名兜底）
    return a == b


def _units_comparable(ua: str, ub: str) -> bool:
    if not ua or not ub:
        return True
    return _norm(ua) == _norm(ub)


# 核心度量词：判断「两边的指标是不是量同一个东西」的度量本体。
# 「批发销量」和「零售」共享「销量/批发/零售」这个度量本体 → 口径分歧。
# 注意：「批发」「零售」「出口」本身也是「销量」的口径维度，故纳入核心词。
CORE_METRIC_WORDS = ["销量", "批发", "零售", "产量", "出口", "进口", "渗透率", "能量密度",
                     "续航", "循环寿命", "放电", "营收", "收入", "利润", "毛利率", "价格",
                     "单价", "用电量", "发电量", "装机", "增速", "增长率", "份额", "占比",
                     "里程", "良品率", "效率", "时间"]


def _metric_similar(a_raw: str, b_raw: str) -> bool:
    """指标词面相似度：两边共享「度量类别」即视为可比（口径限定词差异交给 relation 判）。

    「批发销量」和「零售」都归「销量」类 → 可比 → 判口径分歧；
    「能量密度」和「续航」不同类 → 不可比。
    """
    na, nb = _norm(a_raw), _norm(b_raw)
    if not na or not nb:
        return False
    # 直接子串（且长度接近）→ 可比
    if na in nb or nb in na:
        if abs(len(na) - len(nb)) <= 4:
            return True
    # 度量类别（批发/零售/销量 → 销量类；渗透率/份额 → 渗透率类）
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
    }
    def cls(m):
        for c, aliases in METRIC_CLASS.items():
            if any(a in m for a in aliases):
                return c
        return ""
    ca, cb = cls(na), cls(nb)
    if ca and ca == cb:
        return True
    # 同义词表交集兜底
    sa = {canon for canon, aliases in SYNONYMS.items() if any(a in na for a in aliases)}
    sb = {canon for canon, aliases in SYNONYMS.items() if any(a in nb for a in aliases)}
    return bool(sa & sb)


def _relation(a: dict, b: dict) -> str:
    """判定一对 Claim 的关系（按判断框架五关顺序）。"""
    # 单位不同 → 不可比
    if not _units_comparable(a.get("unit", ""), b.get("unit", "")):
        return "incomparable"

    # 主体都识别到且不同 → 不可比（各说各的实体，不硬配）
    sa = _subject(a["sentence"], a["metric_raw"])
    sb = _subject(b["sentence"], b["metric_raw"])
    if sa and sb and sa != sb:
        return "incomparable"

    # 百分比类指标（单位是 % / 个百分点）主体必须一致，否则不可比——
    # 因为「德系份额 10.8%」和「新能源渗透率 72.6%」量的是不同主体的比例。
    ua = _norm(a.get("unit", ""))
    if ua in ("%", "个百分点") and not (sa and sb and sa == sb):
        return "incomparable"

    # 口径限定词不同 → 候选口径分歧
    qa = set(a.get("qualifiers", []))
    qb = set(b.get("qualifiers", []))
    SCOPE_WORDS = {"批发", "零售", "含出口", "不含出口", "含税", "不含税", "名义", "实际",
                   "全口径", "规模以上", "限额以上", "累计", "单月", "当月", "全电池",
                   "电芯", "半固态", "全固态", "样品", "量产", "目标", "规划", "快报",
                   "初值", "终值"}
    wa = qa & SCOPE_WORDS
    wb = qb & SCOPE_WORDS
    if wa and wb and wa != wb:
        return "different_scope"

    # 时点不同
    ta = a.get("time", {}).get("raw", "")
    tb = b.get("time", {}).get("raw", "")
    if ta and tb and _norm(ta) != _norm(tb):
        return "different_period"

    # 数值比较
    va, vb = a.get("value"), b.get("value")
    if va is not None and vb is not None:
        denom = max(abs(va), abs(vb), 1e-9)
        if abs(va - vb) / denom < TOL:
            return "same_value"
        return "conflict"
    return "incomparable"


def align(doc_a: dict, doc_b: dict, claims_a: list, claims_b: list):
    """跨文对齐，返回分歧候选对列表。

    每项：{"metric", "relation", "a": claim, "b": claim}

    blocking：canonical_metric（规范指标）+ 单位 必须一致才进入比对；
    主体（entity）不同则跳过。这样避免「出口88万辆 vs 零售124.6万辆」这类
    不同指标/单位的硬配。
    """
    # 先过滤：只保留有实质指标名的 claim（丢弃 metric 为空或纯噪声）
    def valid(c):
        return c.get("metric") and c.get("unit")

    ca = [c for c in claims_a if valid(c)]
    cb = [c for c in claims_b if valid(c)]

    # blocking：按「度量类别 + 单位」分组。度量类别把「批发/零售/销量/出口」
    # 归到同一个「销量」类，让口径不同的指标能进入同一组，再由 _relation 细判。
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
    }

    def metric_class(metric_raw):
        m = _norm(metric_raw)
        for cls, aliases in METRIC_CLASS.items():
            if any(a in m for a in aliases):
                return cls
        return m

    def key(c):
        return (metric_class(c["metric_raw"]), _norm(c.get("unit", "")))

    groups_b = {}
    for c in cb:
        groups_b.setdefault(key(c), []).append(c)

    pairs = []
    for c in ca:
        k = key(c)
        cands = groups_b.get(k, [])
        for c2 in cands:
            # 指标词面：共享核心度量词才配对（避免完全不同指标硬配）
            if not _metric_similar(c["metric_raw"], c2["metric_raw"]):
                continue
            # 主体硬拦：都识别到且不同 → 跳过
            sa = _subject(c["sentence"], c["metric_raw"])
            sb = _subject(c2["sentence"], c2["metric_raw"])
            if sa and sb and sa != sb:
                continue
            rel = _relation(c, c2)
            if rel in ("conflict", "different_scope", "different_period"):
                pairs.append({
                    "metric": canonical_metric(c["metric_raw"]),
                    "metric_a": c["metric_raw"],
                    "metric_b": c2["metric_raw"],
                    "relation": rel,
                    "a": c,
                    "b": c2,
                })
    # 去重：同一对 (a.char_start, b.char_start)
    seen = set()
    uniq = []
    for p in pairs:
        k = (p["a"]["char_start"], p["a"]["metric"], p["b"]["char_start"], p["b"]["metric"])
        if k in seen:
            continue
        seen.add(k)
        uniq.append(p)
    return uniq


def main():
    import sys
    sys.path.insert(0, ".")
    from ingest import ingest
    from claims import extract
    if len(sys.argv) < 3:
        sys.exit("用法：python align.py <材料A> <材料B>")
    da, db = ingest(sys.argv[1]), ingest(sys.argv[2])
    ca, cb = extract(da), extract(db)
    pairs = align(da, db, ca, cb)
    print(f"A {len(ca)} claims, B {len(cb)} claims, {len(pairs)} 分歧候选对：")
    for p in pairs:
        print(f"  [{p['relation']}] {p['metric']}: "
              f"A={p['a']['value_raw']}{p['a']['unit']} vs B={p['b']['value_raw']}{p['b']['unit']}")


if __name__ == "__main__":
    main()
