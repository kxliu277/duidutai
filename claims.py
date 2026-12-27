#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
claims.py —— 规则基线 Claim 抽取器（无 key、确定性、可复算）

从一个 Doc 的块里，用正则抽取「指标 + 数值 + 单位 + 同比/环比 + 口径限定词」
的结构化 Claim，每条都带原文 span（block_id + char_start/char_end），供下游
对齐、冲突判定和原文回链高亮。

这是本工具「解析程序」的确定性核心：不依赖 LLM，任何人跑同一份材料得同一份
Claim 集合。召回不求全（LLM 层会补漏），但精确和可追溯是底线。

Claim 结构：
    {
        "metric": "新能源乘用车批发销量",   # 归一化指标名（原文片段的去空白）
        "metric_raw": "新能源乘用车批发销量", # 原文指标词
        "value": 188.2,                     # 数值（float）
        "value_raw": "188.2",               # 原文字面
        "unit": "万辆",
        "change": {"dir": "同比", "pct": 10.1},  # 同比/环比方向 + 百分比（可为 None）
        "qualifiers": ["批发"],             # 口径限定词（原文出现）
        "sentence": "原文整句",
        "block_id": 3,
        "char_start": 2611,
        "char_end": 2652,
        "time": {"raw": "11月", "period": "单月"},  # 时间线索（尽力）
    }
"""

import re
import unicodedata

# ---- 指标词表（可配置扩展，覆盖常见行研/财报/科学指标）----

METRIC_HINTS = [
    "销量", "零售", "批发", "出口", "进口", "产量", "产能", "营收", "收入", "利润",
    "净利", "毛利率", "净利率", "渗透率", "能量密度", "循环寿命", "放电", "充电",
    "电量", "用电量", "发电量", "装机", "增速", "同比", "环比", "价格", "单价",
    "市值", "估值", "PE", "PB", "ROE", "份额", "占比", "规模", "金额", "增速",
    "目标", "指标", "样品", "量产", "里程", "续航", "效率", "温度", "库存",
    "人均", "总额", "总额度", "补助", "补贴", "投资", "增速", "降幅", "涨幅",
]

# 数值+单位模式：数字（可含千分位/小数）+ 可选单位
NUM = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
UNIT = r"(?:万?辆|万台|亿?千瓦时|GWh|MWh|kWh|Wh/kg|亿千瓦|万千瓦|GW|MW|亿|万元|亿元|元|美元|%|个百分点|倍|人次|家|个|台|项|件|吨|公斤|克|公里|千米|km|℃|度)"

# 同比/环比：方向词 + 紧跟的百分比数字（严格关联，避免把数值本身误判成变化率）
# 形如：同比增长10.1%、同比下降5.8%、环比+3%、较去年同期增长13.2个百分点
CHANGE_RE = re.compile(
    r"(?P<dir>同比|环比|较去年同期|较上年同期|较年初)"
    r"\s*(?P<verb>增长|上升|提升|增加|扩大|上涨|提高|放缓|收窄|回落|下降|下滑|减少|降低|下跌|增|降|减)?"
    r"\s*(?P<pct>\d+(?:\.\d+)?)\s*(?P<pctunit>%|个百分点|％)?"
)

# 口径限定词表（用于识别「口径」线索）
QUALIFIER_HINTS = [
    "批发", "零售", "终端", "含出口", "不含出口", "含税", "不含税", "名义", "实际",
    "全口径", "规模以上", "限额以上", "累计", "单月", "当月", "1-", "一季度",
    "上半年", "前三季度", "全年", "全电池", "电芯", "半固态", "全固态", "样品",
    "量产", "目标", "规划", "快报", "初值", "终值", "预计", "估计", "约", "达",
]

# 时间模式
TIME_RE = re.compile(
    r"(20\d{2}\s*年\s*)?(?:\d{1,2}\s*月|一季度|二季度|三季度|四季度|上半年|前三季度|全年|"
    r"1-\d{1,2}月|累计)"
)


def _norm(s: str) -> str:
    """NFKC + 去空白（用于指标名归一，便于跨文对齐）。"""
    s = unicodedata.normalize("NFKC", s)
    return "".join(ch for ch in s if not ch.isspace())


def _to_float(raw: str):
    try:
        return float(raw.replace(",", ""))
    except (ValueError, AttributeError):
        return None


def _split_sentences(doc: dict) -> list:
    """返回 [(block, sentence, block_id, global_offset)]。"""
    out = []
    for b in doc["blocks"]:
        text = b["text"]
        # 以句号/换行切句，但保留每句在原块内的偏移
        parts = re.split(r"(?<=[。！？；])", text)
        pos = 0
        for p in parts:
            if p.strip():
                out.append((b, p.strip(), b["id"], b["char_start"] + pos))
            pos += len(p)
    return out


def extract(doc: dict) -> list:
    """从 Doc 抽取全部 Claim。"""
    claims = []
    for block, sent, block_id, base in _split_sentences(doc):
        if not any(h in sent for h in METRIC_HINTS):
            continue
        for m in re.finditer(NUM, sent):
            val_raw = m.group(0)
            val = _to_float(val_raw)
            if val is None:
                continue
            # 单位：紧跟数值后
            unit = ""
            um = re.match(r"\s*(" + UNIT + ")", sent[m.end():])
            if um:
                unit = um.group(1)

            # 主数值判定：必须有单位或量词（排除「同比22.9%」「环比4.2%」这类
            # 无主数值的残句——它们只是上一句的 change 信息）。
            if not unit:
                continue

            # 变化：取紧跟主数值的「最近一个」同比/环比（含方向），不再把
            # 变化本身拆成独立 claim。
            after = sent[m.end(): m.end() + 80]
            change = None
            for cm in CHANGE_RE.finditer(after):
                if cm.group("pct"):
                    pct = _to_float(cm.group("pct"))
                    verb = cm.group("verb") or ""
                    if verb in ("下降", "下滑", "减少", "降低", "下跌", "回落", "收窄", "降", "减", "跌"):
                        pct = -pct
                    change = {"dir": cm.group("dir"), "pct": pct}
                    break  # 只取最近的第一个变化

            # 指标名：取数值前最近的一段「指标词 + 限定词」
            prefix = sent[:m.start()]
            metric_raw = _extract_metric(prefix)
            if not metric_raw:
                continue

            # 口径限定词：整句里出现的限定词
            quals = [q for q in QUALIFIER_HINTS if q in sent]

            # 时间
            time_raw = ""
            tm = TIME_RE.search(sent[:m.start()] + sent[m.end():m.end() + 40])
            if tm:
                time_raw = tm.group(0)

            # 全局 char span（用 m.start() 精确偏移，避免同名数字取错位置）
            char_start = base + m.start()
            char_end = base + m.end()

            claims.append({
                "metric": _norm(metric_raw),
                "metric_raw": metric_raw,
                "value": val,
                "value_raw": val_raw,
                "unit": unit,
                "change": change,
                "qualifiers": quals,
                "sentence": sent,
                "block_id": block_id,
                "char_start": char_start,
                "char_end": char_end,
                "time": {"raw": time_raw, "period": _classify_period(time_raw)},
            })
    return _dedup(claims)


def _extract_metric(prefix: str) -> str:
    """从数值前缀里截出指标名：取最后一个「指标提示词」往前最多 12 字。"""
    # 找所有指标提示词位置，取离数值最近的那个
    best = None
    for h in METRIC_HINTS:
        idx = prefix.rfind(h)
        if idx > (best[1] if best else -1):
            # 记录提示词位置和它本身
            best = (h, idx)
    if not best:
        return ""
    h, idx = best
    # 纯变化词 → 丢弃（它们只是 change 修饰，不是独立指标）
    if h in ("同比", "环比", "增速", "增长率", "涨幅", "降幅"):
        return ""
    # 指标名 = 从 idx 往前再包含一些修饰（如「新能源乘用车」），往前扫到逗号/换行/句号或 16 字
    start = idx
    # 向前扩展修饰词，直到遇到分隔符或超过 16 字
    while start > 0 and idx - start < 16 and prefix[start - 1] not in "，。；、：\n（）()":
        start -= 1
    return prefix[start:idx + len(h)].strip()


def _classify_period(raw: str) -> str:
    if not raw:
        return "未标注"
    if any(k in raw for k in ("一季度", "二季度", "三季度", "四季度", "上半年", "前三季度", "全年")):
        return "累计/期间"
    if "累计" in raw or "1-" in raw:
        return "累计"
    if "月" in raw or "当月" in raw or "单月" in raw:
        return "单月"
    return "未标注"


def _dedup(claims: list) -> list:
    """同一句里同一数值只保留一条（数值+指标相同去重）。"""
    seen = set()
    out = []
    for c in claims:
        key = (c["metric"], c["value_raw"], c["unit"], c["char_start"])
        if key in seen:
            continue
        seen.add(key)
        out.append(c)
    return out


def main():
    import json, sys
    sys.path.insert(0, ".")
    from ingest import ingest
    if len(sys.argv) < 2:
        sys.exit("用法：python claims.py <文件|URL>")
    doc = ingest(sys.argv[1])
    claims = extract(doc)
    print(f"共抽取 {len(claims)} 条 Claim：")
    for c in claims:
        chg = f" {c['change']['dir']}{c['change']['pct']}%" if c["change"] else ""
        print(f"  - {c['metric_raw']} = {c['value_raw']}{c['unit']}{chg}  [{c['qualifiers']}]")


if __name__ == "__main__":
    main()
