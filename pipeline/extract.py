#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
extract.py —— 对读台的 LLM 抽取 pipeline（可选，需自备 key）

输入两份材料（PDF / txt / md），抽取候选分歧卡片，输出 cases 风格的 JSON。
产出的任何 quote 都必须再过 verify.py 的确定性回链——LLM 只提议，校验裁决；
对不上原文的 quote 一律降级为"未报告"，绝不静默保留。

设计原则（与 README/docs 一致）：
- schema 字段顺序：先写理由/口径，后写数值——借鉴 dissonance 的教训
  （先结论后理由会让模型"先站队再找依据"，其 README 自报修复后精度 62%→78%）。
- grounding 先行：本脚本不做语义判断；回链校验由 verify.py 完成。

用法：
    python extract.py a.pdf b.pdf > candidate.json
环境变量（或 pipeline/.env）：
    OPENAI_API_KEY / OPENAI_BASE_URL / MODEL_NAME
"""

import json
import os
import re
import sys

BASE = os.path.dirname(os.path.abspath(__file__))

PROMPT = """你是研究助理。给你两份材料（材料A、材料B），每份已切成带编号的段落。
任务：找出两篇材料中"结论看似冲突、需要回原文核对"的地方，产出候选分歧卡片。

对每一条候选，输出：
- reason：先写你判断它们可能冲突的理由（必须引用两边段落号）
- metric：双方共同指向的指标名
- a_paragraph, a_quote：材料A中支撑其数值的逐字句子（必须是原文连续子串，不得改写）
- a_scope：材料A的口径限定词（如：批发/零售、含出口/不含、名义/实际）
- b_paragraph, b_quote, b_scope：同上，材料B
- bridge_hint：若两边数值可由口径差解释，写出桥接猜想（如"批发-零售=出口+库存"）

规则：
1. 逐字引用，宁可短不可改写；找不到逐字句子就不要输出该候选。
2. 口径限定词必须原样出现在对应材料中，不得凭常识补充。
3. 不排序、不判断谁对谁错、不给出"真实原因"——只列候选。
4. 输出 JSON 数组，每项一个候选。若两篇没有可对读的分歧，输出 []。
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
    """按扩展名读取 PDF（PyMuPDF）或纯文本，切分成带编号段落。"""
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
        import urllib.request as ur

        def httpx_post(url, headers, content, timeout):
            req = ur.Request(url, data=content.encode("utf-8"), headers=headers, method="POST")
            resp = ur.urlopen(req, timeout=timeout)
            return json.loads(resp.read().decode("utf-8"))

    key = os.environ.get("OPENAI_API_KEY")
    base = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1")
    model = os.environ.get("MODEL_NAME", "gpt-4o-mini")
    if not key:
        sys.exit("缺少 OPENAI_API_KEY：请复制 pipeline/.env.example 为 pipeline/.env 并填入你的 key")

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

    if "httpx" in sys.modules:
        r = httpx.post(url, headers=headers, content=data, timeout=120)
        resp = r.json()
    else:
        resp = httpx_post(url, headers, data.decode("utf-8"), 120)
    return resp["choices"][0]["message"]["content"]


def main():
    if len(sys.argv) < 3:
        sys.exit("用法：python extract.py <材料A.pdf|txt|md> <材料B.pdf|txt|md>")
    load_env()
    pa, pb = read_any(sys.argv[1]), read_any(sys.argv[2])
    print(f"材料A {len(pa)} 段，材料B {len(pb)} 段，调用模型…", file=sys.stderr)
    raw = call_llm(pa, pb)
    # 兼容模型把 JSON 包在 ```json 围栏里的情况
    m = re.search(r"```(?:json)?\s*([\s\S]*?)```", raw)
    raw = m.group(1) if m else raw
    obj = json.loads(raw)
    items = obj if isinstance(obj, list) else obj.get("candidates", obj.get("items", []))
    print(json.dumps(items, ensure_ascii=False, indent=2))
    print("\n下一步：把候选里的 quote 逐句过 verify.py 的回链校验，"
          "对不上原文的降级为'未报告'。LLM 只提议，校验裁决。", file=sys.stderr)


if __name__ == "__main__":
    main()
