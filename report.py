#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
report.py —— 生成可点回原文的分歧报告页（单文件 HTML）

读入 duidutai.py 产出的 report 结构，生成 self-contained 的 report.html：
  - 分歧清单（行级）
  - 每处分歧：A 句 vs B 句并排，数字高亮，可点开原文上下文
  - 归因线索（限定词/口径桥/来源时点/方法）
  - 依据勾选 → 规则建议标签 → 由人确认 → 导出《分歧核对卡》
  - 顶部披露：本报告由哪种模式生成（纯规则 / 纯 LLM / 混合）

设计原则：白底黑字、极简、涨红跌绿（中国习惯）、AI 只搬运不裁判。
"""

import html
import json
import os


def _esc(s):
    return html.escape(str(s), quote=False)


def _hl_nums(s):
    """把数字高亮（红=涨/大值场景用语义色，这里统一橙标数字便于对比）。"""
    import re
    return re.sub(r"(\d+(?:\.\d+)?%?)", r'<b class="num">\1</b>', _esc(s))


def build_html(report, out_dir):
    """生成 report.html。"""
    divs = report["divergences"]
    meta = report["meta"]
    src = report["sources"]

    cards = []
    for i, d in enumerate(divs):
        a = d["a"]
        b = d["b"]
        clues = d.get("clues", [])
        clue_html = ""
        if clues:
            items = "".join(
                f'<li><span class="clue-type">{_esc(c["type"])}</span> '
                f'{_esc(c.get("evidence", ""))}</li>' for c in clues)
            clue_html = f'<ul class="clues">{items}</ul>'
        cards.append(f'''
<div class="card">
  <div class="card-head">
    <span class="metric">{_esc(d["metric"])}</span>
    <span class="sugg sugg-{_esc(d["suggestion"])}">{_esc(d["suggestion"])}</span>
  </div>
  <div class="pair">
    <div class="side side-a">
      <div class="side-label">材料A · {_esc(meta["name_a"])}</div>
      <div class="value">{_hl_nums(a["value"])}</div>
      <div class="quote" onclick="toggleCtx({i},'a')">{_esc(a["quote"])}</div>
      <div class="ctx" id="ctx-{i}-a"></div>
    </div>
    <div class="side side-b">
      <div class="side-label">材料B · {_esc(meta["name_b"])}</div>
      <div class="value">{_hl_nums(b["value"])}</div>
      <div class="quote" onclick="toggleCtx({i},'b')">{_esc(b["quote"])}</div>
      <div class="ctx" id="ctx-{i}-b"></div>
    </div>
  </div>
  {clue_html}
  <div class="judge">
    <span class="j-label">你的判断：</span>
    <span class="ev-chip" onclick="judge({i},'口径分歧')">口径分歧</span>
    <span class="ev-chip" onclick="judge({i},'数据分歧')">数据分歧</span>
    <span class="ev-chip" onclick="judge({i},'方法分歧')">方法分歧</span>
    <span class="ev-chip" onclick="judge({i},'假分歧')">假分歧</span>
    <span class="ev-chip" onclick="judge({i},'引用失真')">引用失真</span>
    <span class="ev-chip" onclick="judge({i},'待核验')">待核验</span>
    <span class="judge-result" id="judge-{i}"></span>
  </div>
</div>''')

    context_data = json.dumps({
        "divs": [
            {"a_quote": d["a"]["quote"], "b_quote": d["b"]["quote"]} for d in divs
        ]
    }, ensure_ascii=False)

    n_conflict = sum(1 for d in divs if d["suggestion"] not in ("待核验", "假分歧"))

    html_doc = f'''<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>对读台 · 分歧报告</title>
<style>
:root {{
  --bg: #f4f2ec; --card: #ffffff; --ink: #1a1a1a; --muted: #8a8a8a;
  --line: #e5e1d8; --red: #c0392b; --green: #27ae60; --orange: #e67e22; --blue: #2c6fb2;
}}
* {{ box-sizing: border-box; }}
body {{ margin: 0; background: var(--bg); color: var(--ink);
  font-family: -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif; line-height: 1.6; }}
.wrap {{ max-width: 1080px; margin: 0 auto; padding: 24px 20px 60px; }}
header {{ border-bottom: 2px solid var(--ink); padding-bottom: 16px; margin-bottom: 20px; }}
h1 {{ font-size: 24px; margin: 0 0 6px; }}
.sub {{ color: var(--muted); font-size: 13px; }}
.badges {{ margin-top: 10px; display: flex; gap: 8px; flex-wrap: wrap; }}
.badge {{ font-size: 12px; padding: 3px 10px; border: 1px solid var(--line);
  border-radius: 12px; background: #fff; }}
.badge-mode {{ border-color: var(--blue); color: var(--blue); }}
.disclosure {{ margin-top: 12px; font-size: 12px; color: var(--muted);
  background: #faf8f2; padding: 8px 12px; border-left: 3px solid var(--orange); }}
.card {{ background: var(--card); border: 1px solid var(--line); border-radius: 8px;
  padding: 16px; margin-bottom: 16px; }}
.card-head {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px; }}
.metric {{ font-weight: 700; font-size: 16px; }}
.sugg {{ font-size: 12px; padding: 2px 10px; border-radius: 10px; }}
.sugg-口径分歧 {{ background: #fdebd0; color: #c0392b; }}
.sugg-数据分歧 {{ background: #d5f5e3; color: #1e8449; }}
.sugg-方法分歧 {{ background: #d6eaf8; color: #1f618d; }}
.sugg-假分歧 {{ background: #eaecee; color: #7f8c8d; }}
.sugg-引用失真 {{ background: #f9ebea; color: #922b21; }}
.sugg-待核验 {{ background: #eaecee; color: #7f8c8d; }}
.pair {{ display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }}
.side {{ padding: 12px; border-radius: 6px; background: #faf9f5; }}
.side-a {{ border-left: 3px solid var(--blue); }}
.side-b {{ border-left: 3px solid var(--orange); }}
.side-label {{ font-size: 12px; color: var(--muted); margin-bottom: 4px; }}
.value {{ font-size: 20px; font-weight: 700; margin-bottom: 6px; }}
.value .num {{ color: var(--red); }}
.side-b .value .num {{ color: var(--green); }}
.quote {{ font-size: 13px; color: #444; cursor: pointer; border-bottom: 1px dashed #ccc; }}
.quote:hover {{ background: #fff8e1; }}
.ctx {{ display: none; margin-top: 8px; font-size: 12px; color: #555;
  background: #fffdf5; padding: 8px; border-radius: 4px; border: 1px solid #f0e9d8; }}
.ctx.show {{ display: block; }}
.ctx mark {{ background: #ffe082; padding: 0 2px; }}
.clues {{ list-style: none; padding: 0; margin: 12px 0 0; }}
.clues li {{ font-size: 13px; padding: 4px 0; border-top: 1px dashed #eee; }}
.clue-type {{ display: inline-block; font-size: 11px; background: #eee; color: #555;
  padding: 1px 6px; border-radius: 4px; margin-right: 6px; }}
.judge {{ margin-top: 12px; display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }}
.j-label {{ font-size: 13px; color: var(--muted); }}
.ev-chip {{ font-size: 13px; padding: 4px 12px; border: 1px solid var(--line);
  border-radius: 14px; cursor: pointer; background: #fff; }}
.ev-chip:hover {{ border-color: var(--ink); }}
.ev-chip.on {{ background: var(--ink); color: #fff; }}
.judge-result {{ font-size: 13px; color: var(--blue); font-weight: 600; margin-left: 8px; }}
.export {{ position: sticky; bottom: 16px; text-align: right; margin-top: 16px; }}
.export button {{ background: var(--ink); color: #fff; border: none; padding: 10px 20px;
  border-radius: 6px; font-size: 14px; cursor: pointer; }}
footer {{ margin-top: 32px; font-size: 12px; color: var(--muted);
  border-top: 1px solid var(--line); padding-top: 12px; }}
@media (max-width: 720px) {{ .pair {{ grid-template-columns: 1fr; }} }}
</style>
</head>
<body>
<div class="wrap">
<header>
  <h1>对读台 · 分歧报告</h1>
  <div class="sub">两份材料对读 · 点回原文核对 · 判断分歧来自数据还是口径</div>
  <div class="badges">
    <span class="badge badge-mode">生成模式：{_esc(meta["mode"])}</span>
    <span class="badge">A：{_esc(meta["name_a"])}</span>
    <span class="badge">B：{_esc(meta["name_b"])}</span>
    <span class="badge">{len(divs)} 处候选分歧</span>
  </div>
  <div class="disclosure">本页为自动生成的候选分歧清单。每条线索都回链原文，但「归因标签」是
    规则/模型给出的<strong>建议</strong>，最终由你勾选确认。AI 只搬运，不裁判。</div>
</header>

<div id="cards">{''.join(cards)}</div>

<div class="export">
  <button onclick="exportCard()">导出《分歧核对卡》</button>
</div>

<footer>
  数据来源：{_esc(src["a"]["title"])}（sha256 {_esc(src["a"]["sha256"][:16])}） ·
  {_esc(src["b"]["title"])}（sha256 {_esc(src["b"]["sha256"][:16])}） ·
  生成于 {_esc(meta["generated_at"])}
</footer>
</div>

<script>
var DATA = {context_data};
var judgements = {{}};

function toggleCtx(i, side) {{
  var el = document.getElementById('ctx-' + i + '-' + side);
  if (el.classList.contains('show')) {{ el.classList.remove('show'); return; }}
  var quote = DATA.divs[i][side + '_quote'];
  el.innerHTML = '<mark>' + quote.replace(/</g,'&lt;') + '</mark>'
    + '<div style="margin-top:4px;color:#999">（点击原文卡片可高亮定位，Ctrl+F 复制原句跳回源页面核对）</div>';
  el.classList.add('show');
}}

function judge(i, label) {{
  judgements[i] = label;
  document.getElementById('judge-' + i).textContent = '已判定：' + label;
  var chips = document.querySelectorAll('.judge');
  var card = document.querySelectorAll('.card')[i];
  card.querySelectorAll('.ev-chip').forEach(function(c){{
    c.classList.remove('on');
    if (c.textContent === label) c.classList.add('on');
  }});
}}

function exportCard() {{
  var lines = ['# 对读台 · 分歧核对卡', '',
    '生成模式：' + '{_esc(meta["mode"])}'.replace(/&amp;/g,'&'),
    '材料A：' + '{_esc(meta["name_a"])}'.replace(/&amp;/g,'&'),
    '材料B：' + '{_esc(meta["name_b"])}'.replace(/&amp;/g,'&'), ''];
  DATA.divs.forEach(function(d, i) {{
    var j = judgements[i] || '未判定';
    lines.push('## ' + d.a_quote.slice(0, 40) + '…');
    lines.push('- 判定：' + j);
    lines.push('');
  }});
  var md = lines.join('\\n');
  var ta = document.createElement('textarea');
  ta.value = md; document.body.appendChild(ta); ta.select();
  try {{ document.execCommand('copy'); alert('核对卡已复制到剪贴板'); }}
  catch(e) {{ alert(md); }}
  document.body.removeChild(ta);
}}
</script>
</body>
</html>'''

    path = os.path.join(out_dir, "report.html")
    with open(path, "w", encoding="utf-8") as f:
        f.write(html_doc)
    return path


def main():
    import sys
    base = os.path.dirname(os.path.abspath(__file__))
    report_path = os.path.join(base, "out", "report.json")
    if not os.path.exists(report_path):
        sys.exit("先运行 python duidutai.py <A> <B> 生成 out/report.json")
    report = json.load(open(report_path, encoding="utf-8"))
    path = build_html(report, os.path.join(base, "out"))
    print(f"HTML 报告已生成：{path}")


if __name__ == "__main__":
    main()
