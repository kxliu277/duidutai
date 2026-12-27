#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
llm_augment.py —— LLM 增强层（可选，有 key 才用）

规则基线（claims/align/attribute）负责确定性地抽取 claim、回链、给线索；
LLM 增强层负责规则基线做不到的两件事（语义理解）：

  1. 精确对齐补漏：识别规则基线漏掉的「同义指标 / 跨主体同义 / 语义冲突」。
  2. 归因增强：对每对分歧，给出「更可能是数据还是口径」的语义判断 + 理由。

关键约定（保持「AI 只搬运不裁判」）：
  - LLM 只输出「候选 + 理由」，每句 quote 必须逐字回链（由 verify 裁决）。
  - LLM 不输出最终裁决标签；最终由人在报告页勾选依据确认。
  - 没有 key 时，本层直接跳过，规则基线照常工作。

默认 DeepSeek（兼容 OpenAI 格式）。
"""

import json
import os
import re
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENV_PATH = os.path.join(BASE, "pipeline", ".env")

PROMPT = """你是研究助理。给你两份材料（材料A、材料B），每份已切成带编号的段落。
任务：找出两篇材料中「结论分歧」的地方，并给出归因线索。

「结论分歧」的定义（务必牢记）：两篇材料对**同一个话题/现象**给出**方向相反或数值冲突**的结论，即使它们用的口径词不同。典型例子：
- A 说「新能源乘用车批发销量 188.2 万辆，同比增长 10.1%」，B 说「新能源乘用车零售 124.6 万辆，同比下降 5.8%」——一个说增长、一个说下降，这就是分歧！根源是「批发 vs 零售」口径不同。**这归类为「口径分歧」，不是「假分歧」**——因为两者度量的是同一个「销量」概念，只是统计环节（厂商出货 vs 终端交付）不同。
- A 说「样品能量密度 450Wh/kg」，B 说「量产目标 500Wh/kg」——数值不同，根源是「样品 vs 量产目标」口径。
- A 说「量产推迟至 2030 年」，B 说「2027 年量产」——时间不同，是数据分歧（时点/信源差异）。

**定性结论分歧也必须抓**（学术论文对学术论文时最常见）：
- 方向相反的因果/效应结论：A 说「财政补贴显著促进了企业研发投入」，B 说「补贴对研发投入的激励作用不显著/存在滞后/产生替代效应」——这就是分歧，归类「方法分歧」（样本/方法/时段不同导致）。
- 政策主张相左：A 主张「补贴退坡后应以税收优惠为主」，B 主张「应继续加大财政补贴力度」——归类「方法分歧」或「口径分歧」（讨论对象范围不同）。
- 同一事实的不同描述：A 说「2023 年产销量 958.7 万辆」，B 说「949.5 万辆」——数据分歧。
- 结论适用范围不同：A 的结论基于「宇通客车案例」，B 基于「全行业面板数据」——如果结论方向相反，归类「方法分歧」（样本不同）。

定性分歧时 a_value / b_value 填**结论短语**（不是数字），如「补贴显著促进研发投入」/「补贴激励作用不显著」。

「口径分歧」vs「假分歧」的判定标准（务必遵守）：
- **口径分歧**：两者度量**同一个指标**（都是「销量」「能量密度」等），只是口径/统计环节不同（批发vs零售、样品vs量产、含出口vs不含、名义vs实际、单月vs累计）。数值通常不同，且这种不同会误导读者得出相反结论。
- **假分歧**：两者度量的**根本不是同一个指标**（如「零售渗透率」vs「批发渗透率」，一个是终端占比一个是厂商出货占比），或者**数值其实一致、只是表述不同**。
- 判断关键：问「它们量的是不是同一个东西」？是 → 口径分歧；否 → 假分歧。

输出 JSON：{"cases": [ ... ]}。每个 case 字段：

{
  "title": "一句话点出分歧（如：新能源销量 批发+10.1% 还是 零售-5.8%）",
  "metric": "双方共同指向的指标（用统一名称，如「新能源乘用车销量」，不要分别写批发/零售）",
  "a_value": "A的数值（含单位）",
  "a_change": "A的同比/环比（没有就空字符串）",
  "a_quote": "A中支撑该数值的逐字原句（原文连续子串，一字不改）",
  "a_scope": "A的口径限定词（原文出现的，如批发/零售/样品/量产/含出口；无则空）",
  "b_value": "B的数值",
  "b_change": "B的同比/环比",
  "b_quote": "B中支撑该数值的逐字原句",
  "b_scope": "B的口径限定词",
  "type_hint": "口径分歧|数据分歧|方法分歧|假分歧|待核验 之一（你的初步倾向）",
  "reason": "为什么这么倾向：分歧更可能来自数据（来源/样本/时点不同）还是口径（定义/范围/单位/名义实际不同），一句话，指出核对要点，不要下最终结论"
}

硬规则：
1. a_quote / b_quote 必须是原文逐字连续子串，宁可短不可改写；找不到就不输出该 case。
2. a_value / b_value 若为数字必须与 quote 里的一致，不得脑补；若为定性结论短语，必须是 quote 原句的忠实浓缩。
3. a_scope / b_scope 只写原文出现的限定词，不得凭常识补充。
4. **口径限定词不同 = 口径分歧，必须抓**。即使指标词面不同（A 写「批发销量」、B 写「零售」），只要度量同一个东西（都是销量），就配对，metric 统一写「销量」。
5. 只列「真正可对读」的分歧——同一话题、可比较。两篇讨论完全不同子话题的不算。
6. **同一话题下的观点差异要抓**：即使两篇没有共同数字，只要对同一问题的结论/主张方向相反或明显不一致，就输出 case（metric 写该问题，如「财税补贴对研发投入的作用」）。
7. 找不到就输出 {"cases": []}。
"""


def load_env():
    if os.path.exists(ENV_PATH):
        for line in open(ENV_PATH, encoding="utf-8"):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


def _fmt_blocks(doc: dict, tag: str) -> str:
    lines = []
    for b in doc["blocks"]:
        if b["text"].strip():
            lines.append(f"[{tag}-{b['id']}] {b['text'].strip()}")
    return "\n".join(lines)


def call_llm(doc_a: dict, doc_b: dict):
    """调 LLM 抽取分歧候选（返回原始 JSON 文本）。"""
    try:
        import httpx
    except ImportError:
        httpx = None

    key = os.environ.get("LLM_API_KEY") or os.environ.get("OPENAI_API_KEY")
    base = os.environ.get("LLM_BASE_URL") or os.environ.get("OPENAI_BASE_URL") or "https://api.deepseek.com"
    model = os.environ.get("LLM_MODEL") or os.environ.get("MODEL_NAME") or "deepseek-chat"
    if not key:
        raise RuntimeError("缺少 LLM_API_KEY（pipeline/.env），LLM 增强层跳过")

    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": PROMPT},
            {"role": "user", "content": _fmt_blocks(doc_a, "A") + "\n\n=====\n\n" + _fmt_blocks(doc_b, "B")},
        ],
        "temperature": 0,
        "response_format": {"type": "json_object"},
    }
    url = base.rstrip("/") + "/chat/completions"
    headers = {"Authorization": "Bearer " + key, "Content-Type": "application/json"}
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")

    if httpx:
        r = httpx.post(url, headers=headers, content=data, timeout=180)
        r.raise_for_status()
        resp = r.json()
    else:
        import urllib.request as ur
        req = ur.Request(url, data=data, headers=headers, method="POST")
        resp = json.loads(ur.urlopen(req, timeout=180).read().decode("utf-8"))

    return resp["choices"][0]["message"]["content"]


def parse(raw: str):
    m = re.search(r"```(?:json)?\s*([\s\S]*?)```", raw)
    raw = m.group(1) if m else raw
    obj = json.loads(raw)
    items = obj if isinstance(obj, list) else obj.get("cases", obj.get("items", []))
    return items


def augment(doc_a: dict, doc_b: dict):
    """LLM 增强：返回候选分歧列表（已解析）。无 key 时返回 []。"""
    load_env()
    try:
        raw = call_llm(doc_a, doc_b)
        return parse(raw)
    except Exception as e:
        print(f"[llm_augment] 跳过（{type(e).__name__}: {e}）", file=sys.stderr)
        return []


def main():
    sys.path.insert(0, BASE)
    from ingest import ingest
    if len(sys.argv) < 3:
        sys.exit("用法：python llm_augment.py <材料A> <材料B>")
    da, db = ingest(sys.argv[1]), ingest(sys.argv[2])
    items = augment(da, db)
    print(json.dumps(items, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
