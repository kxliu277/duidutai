#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
webui.py —— 对读台 Web 版（本地应用）

启动：
    python webui.py            # 默认 http://127.0.0.1:8765
    python webui.py --port 9000

浏览器打开 http://127.0.0.1:8765 ：
  1. 上传两篇文章（txt / html / pdf，或直接粘贴 URL）
  2. 点「开始分析」→ 自动跑流水线（混合模式：规则基线 + LLM 增强，无 key 自动降级纯规则）
  3. 进入「问题看板」：分歧按归因分列展示，点原句可跳回全文高亮核对
  4. 每张卡可勾选判断，一键导出《分歧核对卡》
"""

import argparse
import json
import os
import re
import sys
import time
import uuid
import html as html_mod
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, quote as urlquote

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

from ingest import ingest
from claims import extract as extract_claims
from align import align
from attribute import attribute

JOBS_DIR = os.path.join(BASE, "out", "webui_jobs")

# ---------------------------------------------------------------- 流水线 ----

def run_pipeline(path_a, path_b, name_a, name_b, use_llm=True):
    """跑完整流水线，返回 (report dict, doc_a, doc_b)。"""
    doc_a = ingest(path_a)
    doc_b = ingest(path_b)
    src_a = {"url": doc_a.get("url", "")}
    src_b = {"url": doc_b.get("url", "")}

    results = []
    mode = "纯规则基线"
    stats = {}

    if use_llm:
        try:
            from duidutai import _hybrid_mode
            results, stats = _hybrid_mode(doc_a, doc_b, src_a, src_b)
            mode = "混合（规则+LLM）"
        except Exception as e:
            print(f"[webui] LLM 增强失败（{type(e).__name__}: {e}），降级纯规则", file=sys.stderr)
            use_llm = False

    if not use_llm:
        from duidutai import _metric_class
        ca = extract_claims(doc_a)
        cb = extract_claims(doc_b)
        seen_classes = set()
        for p in align(doc_a, doc_b, ca, cb):
            # 看板只收高置信关系，避免规则噪声淹没卡片
            if p.get("relation") != "different_scope":
                continue
            cls = _metric_class(p.get("metric", ""))
            if cls in seen_classes:
                continue  # 同一度量类别只留一条，避免一对多组合爆炸
            seen_classes.add(cls)
            results.append(attribute(p, doc_a, doc_b, src_a, src_b))
        stats = {"n_claims_a": len(ca), "n_claims_b": len(cb)}
        mode = "纯规则基线"

    divergences = []
    for r in results:
        p = r["pair"]
        divergences.append({
            "metric": p.get("metric", ""),
            "suggestion": r.get("suggestion", "待核验"),
            "a_value": p["a"].get("value_raw", ""),
            "a_quote": p["a"].get("sentence", ""),
            "b_value": p["b"].get("value_raw", ""),
            "b_quote": p["b"].get("sentence", ""),
            "clues": [{"type": c.get("type", ""), "evidence": c.get("evidence", "")}
                      for c in r.get("clues", [])],
        })

    report = {
        "meta": {"mode": mode, "name_a": name_a, "name_b": name_b,
                 "stats": stats, "generated_at": time.strftime("%Y-%m-%d %H:%M:%S")},
        "sources": {
            "a": {"title": name_a, "sha256": doc_a["sha256"], "chars": doc_a["chars"]},
            "b": {"title": name_b, "sha256": doc_b["sha256"], "chars": doc_b["chars"]},
        },
        "divergences": divergences,
    }
    return report, doc_a, doc_b


# ------------------------------------------------------------ 高亮辅助 ----

def norm_index_map(text):
    """归一化（NFKC + 去空白）文本，及 norm 字符 → raw 下标的映射。"""
    import unicodedata
    norm_chars, idx_map = [], []
    for i, ch in enumerate(unicodedata.normalize("NFKC", text)):
        if not ch.isspace():
            norm_chars.append(ch)
            idx_map.append(i)
    return "".join(norm_chars), idx_map


def locate_quote(quote, text):
    """在原文中定位 quote，返回 (raw_start, raw_end)；找不到返回 None。"""
    if not quote:
        return None
    pos = text.find(quote)
    if pos >= 0:
        return pos, pos + len(quote)
    norm, idx_map = norm_index_map(text)
    qn, _ = norm_index_map(quote)
    p = norm.find(qn)
    if p < 0:
        return None
    return idx_map[p], (idx_map[p + len(qn) - 1] + 1 if qn else idx_map[p])


def render_doc_html(doc, divergences, side):
    """全文视图：所有该侧 quote 用 <mark id="div-i"> 高亮，锚点可跳转。"""
    text = "".join(b["text"] for b in doc["blocks"])
    spans = []
    for i, d in enumerate(divergences):
        q = d["a_quote"] if side == "a" else d["b_quote"]
        loc = locate_quote(q, text)
        if loc:
            spans.append((loc[0], loc[1], i))
    spans.sort()
    parts, cursor = [], 0
    for s, e, i in spans:
        if s < cursor:
            continue
        parts.append(html_mod.escape(text[cursor:s]))
        parts.append(f'<mark id="div-{i}">' + html_mod.escape(text[s:e]) + "</mark>")
        cursor = e
    parts.append(html_mod.escape(text[cursor:]))
    body = "".join(parts)
    # 段落化：按换行切成 <p>，保留 mark
    body = re.sub(r"\n{2,}", "</p><p>", body).replace("\n", "<br>")
    return body


# ---------------------------------------------------------------- 页面 ----

PAGE_UPLOAD = """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>对读台 · 上传两篇材料</title>
<style>
:root{--bg:#f4f2ec;--ink:#1a1a1a;--muted:#8a8a8a;--line:#e5e1d8;--blue:#2c6fb2;}
*{box-sizing:border-box;}
body{margin:0;background:var(--bg);color:var(--ink);font-family:-apple-system,"Segoe UI","Microsoft YaHei",sans-serif;line-height:1.6;}
.wrap{max-width:760px;margin:0 auto;padding:48px 20px;}
h1{font-size:26px;margin:0 0 6px;}
.sub{color:var(--muted);font-size:14px;margin-bottom:28px;}
.card{background:#fff;border:1px solid var(--line);border-radius:10px;padding:24px;margin-bottom:20px;}
.slot{border:2px dashed var(--line);border-radius:8px;padding:28px 16px;text-align:center;cursor:pointer;transition:.15s;position:relative;}
.slot:hover,.slot.drag{border-color:var(--blue);background:#f4f8fc;}
.slot input{display:none;}
.slot .icon{font-size:30px;}
.slot .hint{font-size:13px;color:var(--muted);margin-top:6px;}
.slot .fname{font-size:14px;color:var(--blue);font-weight:600;margin-top:6px;display:none;}
.tag{position:absolute;top:8px;left:12px;font-size:12px;font-weight:700;color:var(--muted);}
.row{display:grid;grid-template-columns:1fr 1fr;gap:16px;}
label.opt{display:block;font-size:14px;margin:10px 0 4px;}
select{font-size:14px;padding:6px 10px;border:1px solid var(--line);border-radius:6px;width:100%;}
.btn{width:100%;background:var(--ink);color:#fff;border:none;border-radius:8px;padding:14px;font-size:16px;cursor:pointer;margin-top:8px;}
.btn:disabled{opacity:.5;cursor:wait;}
.status{font-size:13px;color:var(--muted);margin-top:10px;min-height:20px;}
footer{font-size:12px;color:var(--muted);text-align:center;margin-top:24px;}
</style></head><body><div class="wrap">
<h1>对读台</h1>
<div class="sub">两篇材料丢进来 → 自动找结论分歧 → 点回原文核对 → 判断分歧来自数据还是口径</div>
<form id="f">
<div class="card">
  <div class="row">
    <div class="slot" id="slotA"><span class="tag">材料 A</span>
      <div class="icon">📄</div><div>点击或拖入文件</div>
      <div class="hint">支持 txt / html / pdf</div>
      <div class="fname"></div>
      <input type="file" id="fileA" accept=".txt,.html,.htm,.pdf,text/plain">
    </div>
    <div class="slot" id="slotB"><span class="tag">材料 B</span>
      <div class="icon">📄</div><div>点击或拖入文件</div>
      <div class="hint">支持 txt / html / pdf</div>
      <div class="fname"></div>
      <input type="file" id="fileB" accept=".txt,.html,.htm,.pdf,text/plain">
    </div>
  </div>
  <label class="opt">或者用网址（留空的槽位会用这里填的 URL）</label>
  <div class="row">
    <input type="url" id="urlA" placeholder="https:// 材料 A 的链接" style="width:100%;padding:8px;border:1px solid var(--line);border-radius:6px;">
    <input type="url" id="urlB" placeholder="https:// 材料 B 的链接" style="width:100%;padding:8px;border:1px solid var(--line);border-radius:6px;">
  </div>
</div>
<div class="card">
  <label class="opt">分析模式</label>
  <select id="mode">
    <option value="hybrid">混合（规则基线 + LLM 增强，推荐，需 key）</option>
    <option value="rules">纯规则基线（无需 key，速度快）</option>
  </select>
  <button class="btn" id="go" type="submit">开始分析 →</button>
  <div class="status" id="status"></div>
</div>
</form>
<footer>AI 只搬运证据，不替你裁判。最终判定由你勾选确认。</footer>
<script>
function bindSlot(slotId, inputId){
  var slot=document.getElementById(slotId), input=document.getElementById(inputId);
  slot.onclick=function(){input.click();};
  slot.ondragover=function(e){e.preventDefault();slot.classList.add('drag');};
  slot.ondragleave=function(){slot.classList.remove('drag');};
  slot.ondrop=function(e){e.preventDefault();slot.classList.remove('drag');
    if(e.dataTransfer.files.length){input.files=e.dataTransfer.files;show();}};
  input.onchange=show;
  function show(){var f=input.files[0];if(f){slot.querySelector('.fname').textContent=f.name;
    slot.querySelector('.fname').style.display='block';}}
}
bindSlot('slotA','fileA');bindSlot('slotB','fileB');
document.getElementById('f').onsubmit=function(e){
  e.preventDefault();
  var st=document.getElementById('status');
  var fa=document.getElementById('fileA').files[0];
  var fb=document.getElementById('fileB').files[0];
  var ua=document.getElementById('urlA').value.trim();
  var ub=document.getElementById('urlB').value.trim();
  if(!fa&&!ua){st.textContent='材料 A：请上传文件或填 URL';return;}
  if(!fb&&!ub){st.textContent='材料 B：请上传文件或填 URL';return;}
  var fd=new FormData();
  if(fa)fd.append('file_a',fa); if(fb)fd.append('file_b',fb);
  fd.append('url_a',ua); fd.append('url_b',ub);
  fd.append('mode',document.getElementById('mode').value);
  var btn=document.getElementById('go');btn.disabled=true;
  st.textContent='正在下载 / 解析材料并分析…（LLM 模式约 30~60 秒）';
  fetch('/analyze',{method:'POST',body:fd})
    .then(function(r){return r.json().then(function(j){return {ok:r.ok,j:j};});})
    .then(function(res){
      if(res.ok&&res.j.job_id){location.href='/report/'+res.j.job_id;}
      else{st.textContent='失败：'+(res.j.error||res.j.status||'未知错误');btn.disabled=false;}
    })
    .catch(function(err){st.textContent='失败：'+err;btn.disabled=false;});
};
</script></body></html>"""


def page_report(job):
    rep = job["report"]
    meta = rep["meta"]
    divs = rep["divergences"]
    order = ["数据分歧", "口径分歧", "方法分歧", "引用失真", "待核验", "假分歧"]
    colors = {"数据分歧": ("#d5f5e3", "#1e8449"), "口径分歧": ("#fdebd0", "#c0392b"),
              "方法分歧": ("#d6eaf8", "#1f618d"), "引用失真": ("#f9ebea", "#922b21"),
              "待核验": ("#eaecee", "#7f8c8d"), "假分歧": ("#eaecee", "#95a5a6")}
    cols = {k: [] for k in order}
    for i, d in enumerate(divs):
        cols.setdefault(d["suggestion"], order).append(i) if d["suggestion"] not in order else cols[d["suggestion"]].append(i)

    col_html = ""
    for k in order:
        bg, fg = colors[k]
        cards = ""
        for i in cols[k]:
            d = divs[i]
            clues = "".join(
                f'<div class="clue"><span class="ct">{html_mod.escape(c["type"])}</span>'
                f'{html_mod.escape(str(c["evidence"])[:120])}</div>' for c in d["clues"][:2])
            cards += f'''
<div class="kcard" data-i="{i}">
  <div class="km">{html_mod.escape(d["metric"])}</div>
  <div class="kv"><span class="va">{html_mod.escape(str(d["a_value"]))}</span><span class="vs">vs</span><span class="vb">{html_mod.escape(str(d["b_value"]))}</span></div>
  <div class="kq" title="点击查看原文">{html_mod.escape(str(d["a_quote"])[:60])}…</div>
  {clues}
  <div class="kjudge">
    <span class="chip" onclick="judge({i},'口径分歧',event)">口径</span>
    <span class="chip" onclick="judge({i},'数据分歧',event)">数据</span>
    <span class="chip" onclick="judge({i},'方法分歧',event)">方法</span>
    <span class="chip" onclick="judge({i},'引用失真',event)">失真</span>
    <span class="chip" onclick="judge({i},'假分歧',event)">假分歧</span>
    <span class="ok" id="ok-{i}"></span>
  </div>
  <div class="klink"><a href="/doc/{job["id"]}/a#div-{i}" target="_blank">A 原文 ↗</a>
  <a href="/doc/{job["id"]}/b#div-{i}" target="_blank">B 原文 ↗</a></div>
</div>'''
        col_html += f'''
<div class="col"><div class="colhead" style="background:{bg};color:{fg}">
  {html_mod.escape(k)}<span class="cnt">{len(cols[k])}</span></div>
<div class="colbody">{"<div class='empty'>暂无</div>" if not cols[k] else cards}</div></div>'''

    return f'''<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>对读台 · 问题看板</title>
<style>
:root{{--bg:#f4f2ec;--ink:#1a1a1a;--muted:#8a8a8a;--line:#e5e1d8;--blue:#2c6fb2;}}
*{{box-sizing:border-box;}}
body{{margin:0;background:var(--bg);color:var(--ink);font-family:-apple-system,"Segoe UI","Microsoft YaHei",sans-serif;line-height:1.55;}}
header{{background:#fff;border-bottom:2px solid var(--ink);padding:16px 24px;display:flex;align-items:baseline;gap:16px;flex-wrap:wrap;}}
h1{{font-size:20px;margin:0;}}
.sub{{font-size:12px;color:var(--muted);}}
.spacer{{flex:1;}}
.badge{{font-size:12px;padding:3px 10px;border:1px solid var(--line);border-radius:12px;background:#faf8f2;}}
.badge-mode{{border-color:var(--blue);color:var(--blue);}}
.board{{display:flex;gap:14px;padding:20px;align-items:flex-start;overflow-x:auto;}}
.col{{flex:1;min-width:230px;max-width:320px;}}
.colhead{{padding:10px 14px;border-radius:8px 8px 0 0;font-weight:700;font-size:14px;display:flex;justify-content:space-between;}}
.cnt{{background:rgba(255,255,255,.6);border-radius:10px;padding:0 8px;font-size:12px;}}
.colbody{{background:#fff;border:1px solid var(--line);border-top:none;border-radius:0 0 8px 8px;padding:10px;min-height:80px;}}
.empty{{color:var(--muted);font-size:12px;text-align:center;padding:14px 0;}}
.kcard{{border:1px solid var(--line);border-radius:8px;padding:10px 12px;margin-bottom:10px;background:#fdfcfa;}}
.kcard:hover{{border-color:#bbb;}}
.km{{font-weight:700;font-size:13px;margin-bottom:6px;}}
.kv{{font-size:14px;font-weight:700;display:flex;gap:6px;align-items:baseline;flex-wrap:wrap;}}
.va{{color:#c0392b;}} .vb{{color:#1e8449;}} .vs{{color:var(--muted);font-size:11px;font-weight:400;}}
.kq{{font-size:12px;color:#666;margin-top:6px;cursor:pointer;border-bottom:1px dashed #ccc;}}
.clue{{font-size:12px;color:#555;margin-top:6px;}}
.ct{{display:inline-block;font-size:11px;background:#eee;border-radius:4px;padding:0 6px;margin-right:6px;color:#555;}}
.kjudge{{margin-top:8px;display:flex;gap:4px;flex-wrap:wrap;align-items:center;}}
.chip{{font-size:12px;padding:2px 9px;border:1px solid var(--line);border-radius:12px;cursor:pointer;background:#fff;}}
.chip:hover{{border-color:var(--ink);}}
.chip.on{{background:var(--ink);color:#fff;}}
.ok{{font-size:12px;color:var(--blue);font-weight:600;}}
.klink{{margin-top:6px;font-size:12px;}}
.klink a{{color:var(--blue);text-decoration:none;margin-right:10px;}}
.klink a:hover{{text-decoration:underline;}}
footer{{padding:16px 24px;font-size:12px;color:var(--muted);}}
.exportbar{{position:sticky;bottom:0;background:rgba(244,242,236,.95);padding:10px 24px;border-top:1px solid var(--line);text-align:right;}}
.exportbar button{{background:var(--ink);color:#fff;border:none;padding:9px 18px;border-radius:6px;font-size:14px;cursor:pointer;}}
mark{{background:#ffe082;padding:0 2px;}}
@media(max-width:900px){{.board{{flex-direction:column;align-items:stretch;}}.col{{max-width:none;}}}}
</style></head><body>
<header><h1>对读台 · 问题看板</h1>
<span class="sub">材料A：{html_mod.escape(meta["name_a"])}（{rep["sources"]["a"]["chars"]}字） · 材料B：{html_mod.escape(meta["name_b"])}（{rep["sources"]["b"]["chars"]}字）</span>
<span class="spacer"></span>
<span class="badge badge-mode">{html_mod.escape(meta["mode"])}</span>
<span class="badge">{len(divs)} 处候选分歧</span>
<a class="badge" href="/">＋ 新分析</a></header>

<div class="board">{col_html}</div>

{'' if divs else '''<div style="margin:0 24px 20px;background:#fff;border:1px solid #e5e1d8;border-radius:8px;padding:16px 20px;font-size:14px;">
<b>本次没有检出候选分歧。</b>可能的原因：
<ul style="margin:8px 0 0 20px;color:#555;">
<li>两篇材料的结论其实相容（多数情况）——分歧 ≠ 不同主题，而是同一问题上方向相反；</li>
<li>材料是定性论述类（如政策综述），共同数值命题少；可换一篇含具体数据/实证结论的材料再试；</li>
<li>试试「纯规则基线」模式对比，或检查<a href="/doc/{job["id"]}/a" target="_blank">材料A原文</a>、<a href="/doc/{job["id"]}/b" target="_blank">材料B原文</a>是否被正确解析。</li>
</ul></div>'''}

<div class="exportbar"><button onclick="exportCard()">导出《分歧核对卡》</button></div>
<footer>AI 只搬运证据，不裁判。归因标签是规则/模型给出的<strong>建议</strong>，最终以你的勾选为准。</footer>
<script>
var KEY='duidutai-{job["id"]}';
var judgements=JSON.parse(localStorage.getItem(KEY)||'{{}}');
Object.keys(judgements).forEach(function(i){{paint(i);}});
function judge(i,label,ev){{
  judgements[i]=label;localStorage.setItem(KEY,JSON.stringify(judgements));paint(i);
}}
function paint(i){{
  var card=document.querySelector('.kcard[data-i="'+i+'"]');
  if(!card)return;
  card.querySelectorAll('.chip').forEach(function(c){{
    var lbl=c.getAttribute('onclick').split("'")[1];
    c.classList.toggle('on',lbl===judgements[i]);
  }});
  document.getElementById('ok-'+i).textContent=judgements[i]?'✓ '+judgements[i]:'';
}}
function exportCard(){{
  var lines=['# 对读台 · 分歧核对卡','','材料A：{html_mod.escape(meta["name_a"])}','材料B：{html_mod.escape(meta["name_b"])}',''];
  var data={json.dumps([{"metric": d["metric"], "a_quote": d["a_quote"], "b_quote": d["b_quote"], "suggestion": d["suggestion"], "a_value": d["a_value"], "b_value": d["b_value"]} for d in divs], ensure_ascii=False)};
  data.forEach(function(d,i){{
    lines.push('## '+(i+1)+'. '+d.metric+'（工具建议：'+d.suggestion+'）');
    lines.push('- A：'+d.a_value+'　'+d.a_quote.slice(0,50)+'…');
    lines.push('- B：'+d.b_value+'　'+d.b_quote.slice(0,50)+'…');
    lines.push('- 我的判定：'+(judgements[i]||'未判定'));
    lines.push('');
  }});
  var md=lines.join('\\n');
  var ta=document.createElement('textarea');ta.value=md;document.body.appendChild(ta);ta.select();
  try{{document.execCommand('copy');alert('核对卡已复制到剪贴板，可直接粘贴到笔记');}}
  catch(e){{alert(md);}}
  document.body.removeChild(ta);
}}
</script></body></html>'''


def page_doc(job, side):
    doc = job["doc_a"] if side == "a" else job["doc_b"]
    rep = job["report"]
    meta = rep["meta"]
    name = meta["name_a"] if side == "a" else meta["name_b"]
    other = "b" if side == "a" else "a"
    body = render_doc_html(doc, rep["divergences"], side)
    return f'''<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="UTF-8"><title>原文 · {html_mod.escape(name)}</title>
<style>
body{{margin:0;background:#fffdf8;color:#1a1a1a;font-family:Georgia,"Songti SC","SimSun",serif;line-height:1.9;}}
.bar{{position:sticky;top:0;background:#fff;border-bottom:1px solid #e5e1d8;padding:10px 20px;font-family:-apple-system,sans-serif;font-size:13px;display:flex;gap:12px;align-items:center;}}
.bar b{{font-size:15px;}}
.bar a{{color:#2c6fb2;text-decoration:none;}}
.wrap{{max-width:820px;margin:0 auto;padding:28px 24px 80px;font-size:16px;}}
h2{{font-size:20px;}}
mark{{background:#ffe082;padding:0 2px;scroll-margin-top:80px;}}
.hint{{font-size:12px;color:#999;margin-bottom:16px;}}
</style></head><body>
<div class="bar"><b>材料{side.upper()} · {html_mod.escape(name)}</b>
<span>共 {rep["sources"][side]["chars"]} 字</span><span class="spacer"></span>
<a href="/report/{job["id"]}">← 返回看板</a>
<a href="/doc/{job["id"]}/{other}">看材料{other.upper()} →</a></div>
<div class="wrap"><div class="hint">黄色高亮 = 看板中引用的原句位置；点看板卡片的「原文 ↗」会直接跳到对应位置。</div>
<p>{body}</p></div></body></html>'''


# ------------------------------------------------------------- multipart ----

def parse_multipart(body, boundary):
    """极简 multipart/form-data 解析（stdlib cgi 已移除）。返回 {field: (filename, bytes)}。"""
    fields = {}
    delim = b"--" + boundary
    for part in body.split(delim):
        part = part.strip(b"\r\n")
        if not part or part == b"--":
            continue
        if b"\r\n\r\n" not in part:
            continue
        head, data = part.split(b"\r\n\r\n", 1)
        headers = head.decode("utf-8", "replace")
        m = re.search(r'name="([^"]*)"(?:; filename="([^"]*)")?', headers)
        if not m:
            continue
        name, fname = m.group(1), m.group(2)
        fields[name] = (fname or "", data)
    return fields


# ---------------------------------------------------------------- server ----

class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body, ctype="text/html; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body.encode("utf-8"))))
        self.end_headers()
        self.wfile.write(body.encode("utf-8"))

    def do_GET(self):
        u = urlparse(self.path).path
        if u == "/":
            self._send(200, PAGE_UPLOAD)
            return
        m = re.match(r"^/report/([\w-]+)$", u)
        if m:
            job = self._load_job(m.group(1))
            if job:
                self._send(200, page_report(job))
            else:
                self._send(404, "任务不存在")
            return
        m = re.match(r"^/doc/([\w-]+)/([ab])$", u)
        if m:
            job = self._load_job(m.group(1))
            if job:
                self._send(200, page_doc(job, m.group(2)))
            else:
                self._send(404, "任务不存在")
            return
        self._send(404, "Not Found")

    def do_POST(self):
        if urlparse(self.path).path != "/analyze":
            self._send(404, "Not Found")
            return
        length = int(self.headers.get("Content-Length", 0))
        ctype = self.headers.get("Content-Type", "")
        m = re.search(r'boundary=([^;]+)', ctype)
        body = self.rfile.read(length)
        fields = parse_multipart(body, m.group(1).encode() if m else b"")

        url_a = fields.get("url_a", ("", b""))[0].strip()
        url_b = fields.get("url_b", ("", b""))[0].strip()
        mode = fields.get("mode", ("", b""))[0] or "hybrid"

        job_id = uuid.uuid4().hex[:12]
        job_dir = os.path.join(JOBS_DIR, job_id)
        os.makedirs(job_dir, exist_ok=True)

        def material(field_file, field_url, tag):
            fname, data = fields.get(field_file, ("", b""))
            if fname and data:
                ext = os.path.splitext(fname)[1].lower() or ".txt"
                p = os.path.join(job_dir, f"{tag}{ext}")
                with open(p, "wb") as f:
                    f.write(data)
                return p, fname
            if field_url:
                return field_url, field_url
            return None, None

        pa, na = material("file_a", url_a, "a")
        pb, nb = material("file_b", url_b, "b")
        if not pa or not pb:
            self._send(400, json.dumps({"error": "材料 A/B 缺一不可"}, ensure_ascii=False),
                       "application/json; charset=utf-8")
            return

        t0 = time.time()
        try:
            report, doc_a, doc_b = run_pipeline(
                pa, pb, na or "材料A", nb or "材料B", use_llm=(mode == "hybrid"))
        except Exception as e:
            import traceback
            traceback.print_exc()
            self._send(500, json.dumps({"error": f"{type(e).__name__}: {e}"}, ensure_ascii=False),
                       "application/json; charset=utf-8")
            return

        # 持久化任务
        job = {"id": job_id, "report": report, "doc_a": doc_a, "doc_b": doc_b}
        with open(os.path.join(job_dir, "job.json"), "w", encoding="utf-8") as f:
            json.dump({"id": job_id, "report": report,
                       "text_a": "".join(b["text"] for b in doc_a["blocks"]),
                       "text_b": "".join(b["text"] for b in doc_b["blocks"])}, f,
                      ensure_ascii=False)
        print(f"[webui] 任务 {job_id} 完成：{len(report['divergences'])} 处分歧，"
              f"耗时 {time.time()-t0:.1f}s（{report['meta']['mode']}）")
        self._send(200, json.dumps({"job_id": job_id, "status": "ok",
                                    "n": len(report["divergences"]),
                                    "elapsed": round(time.time() - t0, 1)},
                                   ensure_ascii=False),
                   "application/json; charset=utf-8")

    def _load_job(self, job_id):
        job_dir = os.path.join(JOBS_DIR, job_id)
        jp = os.path.join(job_dir, "job.json")
        if not os.path.exists(jp):
            return None
        data = json.load(open(jp, encoding="utf-8"))
        rep = data["report"]
        doc_a = {"sha256": rep["sources"]["a"]["sha256"], "chars": rep["sources"]["a"]["chars"],
                 "blocks": [{"text": data["text_a"]}], "url": ""}
        doc_b = {"sha256": rep["sources"]["b"]["sha256"], "chars": rep["sources"]["b"]["chars"],
                 "blocks": [{"text": data["text_b"]}], "url": ""}
        return {"id": job_id, "report": rep, "doc_a": doc_a, "doc_b": doc_b}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    args = ap.parse_args()
    os.makedirs(JOBS_DIR, exist_ok=True)
    srv = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"对读台 Web 版已启动：http://127.0.0.1:{args.port}")
    print("浏览器打开上面的地址，上传两篇材料即可开始。Ctrl+C 退出。")
    srv.serve_forever()


if __name__ == "__main__":
    main()
