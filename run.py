#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
run.py —— 对读台一键流水线：两份材料 → 页面

    python run.py a.pdf b.pdf --title "新能源销量对比"

流程：
  1. 读两份材料（PDF/txt/md），存快照到 cases/snapshots/（记 sha256）
  2. 调 pipeline/extract.py 的模型抽取候选分歧卡片
  3. 逐句回链校验：每句 quote 只在它声明的来源快照里逐字定位；
     对不上的 quote 降级为「未报告」，绝不静默保留（AI 只搬运，校验裁决）
  4. 组装成 cases/cases.json（直接对齐页面 schema），并保留人工金标案例
  5. 自动跑 verify.py + generate_site.py，产出可双击打开的 index.html

依赖：仅标准库 + httpx（可选）+ pymupdf（PDF 时）；模型 key 走 pipeline/.env。
输出：index.html + cases/cases.json + cases/verify_result.json + 快照。
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import unicodedata
import datetime

BASE = os.path.dirname(os.path.abspath(__file__))
CASES_PATH = os.path.join(BASE, "cases", "cases.json")
SNAPSHOT_DIR = os.path.join(BASE, "cases", "snapshots")
PY = sys.executable


# ---- 复用 verify.py 的归一化 + 回链（保持同一套规则，保证可复算）----

def normalize(s: str) -> str:
    s = unicodedata.normalize("NFKC", s)
    out = []
    for i, ch in enumerate(s):
        if ch.isspace():
            continue
        if ch == ",":
            prev_digit = out and out[-1].isdigit()
            nxt = None
            for j in range(i + 1, len(s)):
                if not s[j].isspace():
                    nxt = s[j]
                    break
            if prev_digit and nxt is not None and nxt.isdigit():
                continue
        out.append(ch)
    return "".join(out)


def find_quote(quote, text):
    qn = normalize(quote)
    if not qn:
        return None
    tn = normalize(text)
    pos = tn.find(qn)
    return pos >= 0


def read_any(path):
    ext = os.path.splitext(path)[1].lower()
    if ext == ".pdf":
        import pymupdf
        doc = pymupdf.open(path)
        return "\n".join(page.get_text() for page in doc)
    return open(path, encoding="utf-8", errors="replace").read()


# ---- 主流程 ----

def main():
    ap = argparse.ArgumentParser(description="两份材料 → 对读台页面")
    ap.add_argument("a", help="材料A（PDF/txt/md）")
    ap.add_argument("b", help="材料B（PDF/txt/md）")
    ap.add_argument("--title", default="", help="本次对读的标题（可选）")
    ap.add_argument("--name-a", default="材料A", help="来源A名称")
    ap.add_argument("--name-b", default="材料B", help="来源B名称")
    ap.add_argument("--url-a", default="", help="来源A网址（可选）")
    ap.add_argument("--url-b", default="", help="来源B网址（可选）")
    ap.add_argument("--fresh", action="store_true", help="清空已有案例，只保留本次新材料抽取结果（默认追加保留金标案例）")
    args = ap.parse_args()

    # 1. 读材料 + 存快照
    os.makedirs(SNAPSHOT_DIR, exist_ok=True)
    text_a, text_b = read_any(args.a), read_any(args.b)
    stamp = datetime.datetime.now(datetime.UTC).strftime("%Y%m%d%H%M%S")
    snap_a = f"run_{stamp}_a.txt"
    snap_b = f"run_{stamp}_b.txt"
    open(os.path.join(SNAPSHOT_DIR, snap_a), "w", encoding="utf-8").write(text_a)
    open(os.path.join(SNAPSHOT_DIR, snap_b), "w", encoding="utf-8").write(text_b)
    sha_a = hashlib.sha256(text_a.encode("utf-8")).hexdigest()[:16]
    sha_b = hashlib.sha256(text_b.encode("utf-8")).hexdigest()[:16]
    print(f"[1/4] 快照已存：{snap_a}（{len(text_a)} 字）、{snap_b}（{len(text_b)} 字）")

    # 2. 调模型抽取
    sys.path.insert(0, BASE)
    import importlib
    extract = importlib.import_module("pipeline.extract")
    extract.load_env()
    pa = extract.read_any(args.a)
    pb = extract.read_any(args.b)
    print("[2/4] 调用模型抽取候选分歧…")
    raw = extract.call_llm(pa, pb)
    items = extract.parse(raw)
    print(f"      模型返回 {len(items)} 条候选")

    if not items:
        print("未抽到分歧候选。请换材料或检查材料里是否确有可对读的结论。")
        return 1

    # 3. 逐句回链校验 + 组装 cases
    cases = []
    for it in items:
        rows = []
        for r in it.get("rows", []):
            ok_a = find_quote(r.get("a_quote", ""), text_a)
            ok_b = find_quote(r.get("b_quote", ""), text_b)
            rows.append({
                "metric": r.get("metric", "（未命名指标）"),
                "a_value": r.get("a_value", ""),
                "a_change": r.get("a_change", ""),
                "a_quote": r["a_quote"] if ok_a else "",
                "a_scope": r.get("a_scope", "未明确"),
                "b_value": r.get("b_value", ""),
                "b_change": r.get("b_change", ""),
                "b_quote": r["b_quote"] if ok_b else "",
                "b_scope": r.get("b_scope", "未明确"),
                "_verify": {"a_quote_ok": ok_a, "b_quote_ok": ok_b},
            })
        bridge_formula = it.get("bridge_formula", "")
        cases.append({
            "id": "run-" + re.sub(r"[^a-z0-9]+", "-", (it.get("title", "case")).lower())[:40].strip("-"),
            "title": it.get("title", args.title or "对读案例"),
            "type": it.get("type", "待核验"),
            "type_key": "scope",
            "thesis_a": it.get("thesis_a", ""),
            "thesis_b": it.get("thesis_b", ""),
            "cross_doc": True,
            "sources": {
                "a": {"name": args.name_a, "author": "", "url": args.url_a, "snapshot": snap_a, "sha256": sha_a},
                "b": {"name": args.name_b, "author": "", "url": args.url_b, "snapshot": snap_b, "sha256": sha_b},
            },
            "rows": rows,
            "bridge": {
                "label": "口径桥（候选）",
                "formula": bridge_formula,
                "detail": "以下为模型候选口径桥，请回原文核验数值后再确认。",
                "export_quote": "",
                "stock_quote": "",
            } if bridge_formula else {"label": "", "formula": "", "detail": "", "export_quote": "", "stock_quote": ""},
            "gold_label": "",
            "gold_evidence": [],
            "verdict_hint": it.get("verdict_hint", ""),
        })

    # 读取现有 cases.json 的结构与 meta/decision_rules
    if os.path.exists(CASES_PATH):
        new_data = json.load(open(CASES_PATH, encoding="utf-8"))
        meta = new_data.get("meta", {})
        old_cases = new_data.get("cases", []) if not args.fresh else []
    else:
        new_data = {}
        meta = {"name": "对读台", "tagline": "", "disclaimer": "", "framework": [], "decision_rules": {}}
        old_cases = []

    meta["disclaimer"] = "本页案例由 pipeline/run.py 从新材料自动抽取并回链校验生成；判断依据勾选由确定性规则给建议，最终判定由人完成。"
    meta["generated_at"] = datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

    # 防线：确保 meta 关键结构完整（decision_rules / framework），缺失则注入默认值
    if not meta.get("decision_rules"):
        meta["decision_rules"] = {
            "evidence_options": [
                {"key": "metric_diff", "label": "指标名不同（量的不是同一个东西）"},
                {"key": "qualifier_diff", "label": "口径限定词不同（批发/零售、含出口/不含…）"},
                {"key": "bridge", "label": "存在口径桥（A−B≈C 且 C 在原文出现）"},
                {"key": "source_diff", "label": "来源/样本不同"},
                {"key": "period_diff", "label": "统计期/时点不同"},
                {"key": "unclear", "label": "以上都未看到 → 待核验"},
            ],
            "mapping": {
                "metric_diff": "假分歧", "qualifier_diff": "口径分歧", "bridge": "口径分歧",
                "source_diff": "数据分歧", "period_diff": "数据分歧", "unclear": "待核验",
            },
            "priority": ["metric_diff", "qualifier_diff", "bridge", "source_diff", "period_diff"],
            "note": "规则是确定性的：勾选依据后按优先级给出建议标签，用户可覆盖。工具只给建议，不替人拍板。",
        }
    if not meta.get("framework"):
        meta["framework"] = [
            "同一命题？否 → 假分歧（各说各的）",
            "同一口径？否 → 口径分歧（定义、范围、单位、名义或实际）",
            "同一数据？否 → 数据分歧（来源、样本、时点、测量）",
            "同一方法？否 → 方法分歧（模型、假设、估计）",
            "引用忠实？否 → 引用失真（转引、摘要与正文不一致）",
        ]
    if not meta.get("name"):
        meta["name"] = "对读台 · Duidutai"

    new_data["meta"] = meta
    new_data["cases"] = old_cases + cases
    json.dump(new_data, open(CASES_PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print(f"[3/4] 已写入 cases/cases.json（新增 {len(cases)} 例，累计 {len(new_data['cases'])} 例）")

    # 4. 跑 verify + generate_site
    r1 = subprocess.run([PY, os.path.join(BASE, "verify.py")], capture_output=True, text=True, encoding="utf-8")
    print(r1.stdout.strip().splitlines()[-1] if r1.stdout.strip() else "verify 无输出")
    r2 = subprocess.run([PY, os.path.join(BASE, "generate_site.py")], capture_output=True, text=True, encoding="utf-8")
    print(r2.stdout.strip().splitlines()[-1] if r2.stdout.strip() else "generate_site 无输出")
    print("[4/4] 完成。双击 index.html 查看，或 git 提交后看 README。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
