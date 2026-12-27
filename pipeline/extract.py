#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
extract.py —— 对读台的 LLM 抽取器（默认 DeepSeek，兼容 OpenAI 格式）

输入两份材料（PDF / txt / md），调用模型抽取候选分歧卡片，输出**直接对齐
cases.json 页面 schema** 的 JSON（不再有中间格式需要人肉转换）。

关键约定：模型产出的每一句 quote 都只是「候选」，必须由 run.py / verify.py 的
确定性回链裁决——对不上原文的 quote 一律降级为「未报告」，绝不静默保留。
这是本工具「AI 只搬运、不裁判」的核心：LLM 提议，校验裁决，人拍板。

用法：
    python extract.py a.pdf b.pdf > candidate.json
    python extract.py a.pdf b.pdf --json candidate.json

环境变量（或 pipeline/.env，默认 DeepSeek）：
    LLM_API_KEY      （必填；兼容 OPENAI_API_KEY）
    LLM_BASE_URL     默认 https://api.deepseek.com
    LLM_MODEL        默认 deepseek-chat
"""

import json
import os
import re
import sys

BASE = os.path.dirname(os.path.abspath(__file__))

PROMPT = """你是研究助理。给你两份材料（材料A、材料B），每份已切成带编号的段落。
任务：找出两篇材料中「结论看似冲突、需要回原文核对」的地方，产出候选分歧卡片。

输出一个 JSON 对象，形如 {"cases": [ ... ]}。每个候选卡片字段如下（缺一不可）：

{
  "title": "一句话点出分歧（例如：新能源销量 批发+10.1% 还是 零售-5.8%）",
  "type": "口径分歧|数据分歧|方法分歧|假分歧|引用失真 之一，是你对分歧性质的初步判断",
  "thesis_a": "材料A的主张（一句话）",
  "thesis_b": "材料B的主张（一句话）",
  "rows": [
    {
      "metric": "双方共同指向的指标名",
      "a_value": "材料A的数值（含单位，如 188.2 万辆）",
      "a_change": "材料A的同比/环比变化（如 +10.1%，没有就空字符串）",
      "a_quote": "材料A中支撑该数值的逐字原句（必须是原文连续子串，一字不改）",
      "a_scope": "材料A的口径限定词（如 批发口径：含出口与渠道库存；无就写 未明确）",
      "b_value": "材料B的数值（含单位）",
      "b_change": "材料B的同比/环比变化",
      "b_quote": "材料B中支撑该数值的逐字原句（原文连续子串）",
      "b_scope": "材料B的口径限定词"
    }
  ],
  "bridge_formula": "若两边数值可由口径差解释，写桥接等式（如 批发188.2−零售124.6=63.6≈出口55.0+库存）；否则空字符串",
  "verdict_hint": "给使用者的判断提示：这个分歧更可能来自数据还是口径，为什么（不替用户拍板，只提示核对要点）"
}

硬规则（违反即废）：
1. a_quote / b_quote 必须是原文里逐字存在的连续子串，宁可短不可改写；找不到逐字原句就不输出该候选。
2. a_value / b_value 里的数字必须与各自 quote 里的数字一致，不得脑补。
3. a_scope / b_scope 只能写原文里出现过的限定词（批发/零售、含/不含、名义/实际、累计/单月等），不得凭常识补充。
4. 不排序、不判定谁对谁错、不给「真实唯一原因」——只列候选 + 初步倾向 + 核对要点。
5. 找不到可对读的分歧就输出 {"cases": []}。
"""


def load_env():
    env_path = os.path.join(BASE, ".env")
    if os.path.exists(env_path):
        for line in open(env_path, encoding="utf-8"):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


def read_any(path):
    """按扩展名读取 PDF（PyMuPDF）或纯文本，切成带编号段落。"""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".pdf":
        import pymupdf  # pip install pymupdf
        doc = pymupdf.open(path)
        full = "\n".join(page.get_text() for page in doc)
    else:
        full = open(path, encoding="utf-8", errors="replace").read()
    paras = [p.strip() for p in re.split(r"\n\s*\n|(?<=[。！？])\s*", full) if p.strip()]
    return paras


def call_llm(paras_a, paras_b):
    try:
        import httpx
    except ImportError:
        httpx = None

    key = os.environ.get("LLM_API_KEY") or os.environ.get("OPENAI_API_KEY")
    base = os.environ.get("LLM_BASE_URL") or os.environ.get("OPENAI_BASE_URL") or "https://api.deepseek.com"
    model = os.environ.get("LLM_MODEL") or os.environ.get("MODEL_NAME") or "deepseek-chat"
    if not key:
        sys.exit("缺少 LLM_API_KEY：请复制 pipeline/.env.example 为 pipeline/.env 并填入你的 key")

    def fmt(paras, tag):
        return "\n".join(f"[{tag}-{i}] {p}" for i, p in enumerate(paras))

    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": PROMPT},
            {"role": "user", "content": fmt(paras_a, "A") + "\n\n=====\n\n" + fmt(paras_b, "B")},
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


def parse(raw):
    m = re.search(r"```(?:json)?\s*([\s\S]*?)```", raw)
    raw = m.group(1) if m else raw
    obj = json.loads(raw)
    items = obj if isinstance(obj, list) else obj.get("cases", obj.get("items", []))
    return items


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if len(args) < 2:
        sys.exit("用法：python extract.py <材料A.pdf|txt|md> <材料B.pdf|txt|md> [--json out.json]")

    out_path = None
    if "--json" in sys.argv:
        out_path = sys.argv[sys.argv.index("--json") + 1]

    load_env()
    pa, pb = read_any(args[0]), read_any(args[1])
    print(f"材料A {len(pa)} 段，材料B {len(pb)} 段，调用模型…", file=sys.stderr)
    raw = call_llm(pa, pb)
    items = parse(raw)
    payload = json.dumps(items, ensure_ascii=False, indent=2)

    if out_path:
        with open(out_path, "w", encoding="utf-8") as f:
            f.write(payload)
        print(f"已写入 {out_path}", file=sys.stderr)
    else:
        print(payload)
    print("下一步：用 run.py 做回链校验（对不上原文的 quote 降级「未报告」）并出页面。", file=sys.stderr)


if __name__ == "__main__":
    main()
