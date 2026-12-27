#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
generate_site.py —— 把 cases/cases.json + cases/verify_result.json 生成自包含 index.html

数据内嵌原因：index.html 要能双击直接打开（file:// 下 fetch 本地 JSON 会被 CORS 拦），
所以把案例数据 + 回链校验结果（含原文上下文与 char offset）一并注入 HTML 的 <script>。

三大能力（本版新增）：
  1. 点"核对原文"：展开该句原文上下文（前段/本段/后段），<mark> 高亮原句，标
     "第 N 段 · 快照文件"，另给 Ctrl+F 定位串。
  2. 视图切换：「只看分歧」只列冲突行并并排高亮数字差异；「对齐全表」保留全部行。
  3. 判断依据勾选 → 固定规则给建议标签 → 用户确认/覆盖 → 全部写进核对卡。

用法：python generate_site.py
产物：index.html（单文件，零依赖，双击即开）
"""

import json
import os

BASE = os.path.dirname(os.path.abspath(__file__))
CASES = json.load(open(os.path.join(BASE, "cases", "cases.json"), encoding="utf-8"))
VR = os.path.join(BASE, "cases", "verify_result.json")
verify = json.load(open(VR, encoding="utf-8")) if os.path.exists(VR) else {"total": 0, "ok": 0, "details": []}

DATA_JSON = json.dumps(CASES, ensure_ascii=False)
VR_JSON = json.dumps(verify, ensure_ascii=False)
N_TOTAL = verify["total"]
N_OK = verify["ok"]
GOLD_N = len(CASES["cases"])

HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>对读台 · 找出结论分歧，点回原文核对</title>
<style>
:root{
  --ink:#1b1b1a; --ink2:#3d3c39; --muted:#6f6b63; --faint:#96918a;
  --line:#e2ded4; --line2:#d4cfc3; --bg:#f4f2ec; --card:#fffdf9; --soft:#f9f7f2;
  --green:#14523c; --green-soft:#e7f0eb;
  --amber:#9a5b12; --amber-soft:#fbf1e2;
  --red:#9e2f26; --red-soft:#f8e9e7;
  --blue:#1f4e72; --blue-soft:#e9f0f6;
  --gray:#6f6b63; --gray-soft:#efede6;
  --radius:10px;
}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Hiragino Sans GB","Microsoft YaHei",sans-serif;font-size:15px;line-height:1.7;-webkit-font-smoothing:antialiased}
.wrap{max-width:1200px;margin:0 auto;padding:0 28px}
a{color:var(--green);text-decoration:none;border-bottom:1px solid rgba(20,82,60,.3)}
a:hover{border-bottom-color:var(--green)}
code{font-family:Consolas,"Liberation Mono",monospace;font-size:.86em;background:#efece4;padding:1px 5px;border-radius:4px;color:#3c3a36}
strong{font-weight:650}
mark{background:#ffe9a8;color:inherit;padding:0 1px;border-radius:2px}
.diffnum{font-weight:700;color:var(--red);background:var(--red-soft);padding:0 2px;border-radius:3px}
.diffnum.g{color:var(--green);background:var(--green-soft)}
.qual{font-weight:650;color:var(--blue)}

header{padding:40px 0 18px;border-bottom:1px solid var(--line)}
.kicker{font-size:12px;letter-spacing:.12em;color:var(--muted);margin-bottom:12px;display:flex;gap:10px;align-items:center;flex-wrap:wrap}
.kicker .tag{border:1px solid var(--line2);border-radius:999px;padding:2px 10px;letter-spacing:.04em}
h1{font-size:30px;line-height:1.2;margin:0 0 8px;font-weight:700;letter-spacing:-.01em}
h1 small{font-size:13px;font-weight:400;color:var(--muted);letter-spacing:.04em;margin-left:10px}
.sub{font-size:14px;color:var(--muted);max-width:800px;margin:0}

.badges{display:flex;gap:10px;flex-wrap:wrap;margin:16px 0 4px}
.badge{display:inline-flex;align-items:center;gap:7px;font-size:12.5px;padding:5px 12px;border-radius:8px;border:1px solid var(--line2);background:var(--card)}
.badge .dot{width:8px;height:8px;border-radius:50%;flex:none}
.badge.machine .dot{background:var(--green)}
.badge.gold .dot{background:var(--amber)}
.badge .lbl{color:var(--muted)}

.disclose{margin:12px 0 4px;font-size:12.5px;color:var(--amber);background:var(--amber-soft);border:1px solid #ecd9b8;border-radius:8px;padding:8px 12px}

.tabs{display:flex;gap:6px;margin:22px 0 6px;flex-wrap:wrap;align-items:center}
.tab{border:1px solid var(--line2);background:var(--card);color:var(--ink2);padding:7px 15px;border-radius:8px;cursor:pointer;font-size:14px}
.tab.active{background:var(--ink);color:#fff;border-color:var(--ink)}
.tab .tt{font-size:12px;color:var(--muted);margin-left:6px}
.tab.active .tt{color:#c9c6bf}
.tab.cross::after{content:"↔";margin-left:6px;font-size:12px;color:var(--green)}
.view-switch{margin-left:auto;display:flex;gap:6px}
.vs-btn{border:1px solid var(--line2);background:var(--card);color:var(--ink2);padding:5px 12px;border-radius:7px;cursor:pointer;font-size:12.5px}
.vs-btn.active{background:var(--blue);color:#fff;border-color:var(--blue)}

.verdict-bar{margin:14px 0;padding:12px 14px;border-radius:8px;font-size:13.5px;background:var(--blue-soft);border:1px solid #c8dcea}
.verdict-bar b{color:var(--blue)}

.panels{display:grid;grid-template-columns:1fr 1.3fr 1fr;gap:14px;margin-top:18px;align-items:start}
.src-col{background:var(--card);border:1px solid var(--line);border-radius:var(--radius);padding:14px}
.src-head{font-size:12px;letter-spacing:.06em;color:var(--muted);text-transform:uppercase;margin-bottom:8px}
.src-title{font-size:14.5px;font-weight:600;margin-bottom:4px}
.src-url{font-size:12px;color:var(--faint);word-break:break-all;margin-bottom:10px}
.quote-card{border:1px solid var(--line);border-radius:8px;padding:10px 12px;margin-bottom:8px;background:var(--soft);cursor:pointer;transition:border-color .12s}
.quote-card:hover{border-color:var(--green)}
.quote-card.hl{border-color:var(--green);background:var(--green-soft)}
.quote-card .m{font-size:12px;color:var(--muted);margin-bottom:4px}
.quote-card .val{font-size:18px;font-weight:700;margin-bottom:2px}
.quote-card .chg{font-size:13px;font-weight:600}
.chg.up{color:var(--red)}
.chg.down{color:var(--green)}
.quote-card .q{font-size:12.5px;color:var(--ink2);margin-top:6px;line-height:1.6}
.quote-card .scope{font-size:12px;color:var(--muted);margin-top:5px;font-style:italic}
.ctx-panel{display:none;margin-top:8px;border:1px solid var(--line2);border-radius:8px;padding:10px;background:#fff;font-size:12.5px}
.ctx-panel.show{display:block}
.ctx-panel .ctx-h{font-size:11.5px;color:var(--muted);margin-bottom:6px}
.ctx-panel .ctx-before{color:var(--faint)}
.ctx-panel .ctx-hit{color:var(--ink2);line-height:1.7;background:#fdf6e0;padding:2px 4px;border-radius:3px}
.ctx-panel .ctx-after{color:var(--faint)}
.ctx-panel .locate{font-size:11.5px;color:var(--blue);margin-top:6px;word-break:break-all}

.mid-col{background:var(--card);border:1px solid var(--line);border-radius:var(--radius);padding:14px}
.mid-title{font-size:12px;letter-spacing:.06em;color:var(--muted);text-transform:uppercase;margin-bottom:10px}
.judge-row{border:1px solid var(--line);border-radius:8px;padding:12px;margin-bottom:10px;background:#fff}
.judge-row .metric{font-weight:600;font-size:14px;margin-bottom:8px}
.judge-row .compare{display:flex;justify-content:space-between;align-items:center;gap:8px;font-size:13.5px;margin-bottom:10px}
.judge-row .cmp-a{color:var(--red);font-weight:600}
.judge-row .cmp-b{color:var(--green);font-weight:600}
.judge-row .vs{color:var(--faint);font-size:12px}
.judge-btns{display:flex;gap:6px}
.jbtn{flex:1;border:1px solid var(--line2);background:var(--soft);color:var(--ink2);padding:6px 0;border-radius:6px;cursor:pointer;font-size:12.5px;text-align:center}
.jbtn:hover{border-color:var(--muted)}
.jbtn.sel-agree{background:var(--green-soft);border-color:var(--green);color:var(--green);font-weight:600}
.jbtn.sel-diff{background:var(--amber-soft);border-color:var(--amber);color:var(--amber);font-weight:600}
.jbtn.sel-none{background:var(--gray-soft);border-color:var(--gray);color:var(--gray);font-weight:600}

.evidence{margin-top:10px;border-top:1px dashed var(--line);padding-top:8px}
.evidence .ev-h{font-size:12px;color:var(--muted);margin-bottom:6px}
.ev-opts{display:flex;flex-wrap:wrap;gap:5px}
.ev-chip{border:1px solid var(--line2);background:var(--soft);color:var(--ink2);padding:3px 9px;border-radius:999px;cursor:pointer;font-size:11.5px}
.ev-chip.on{background:var(--blue);color:#fff;border-color:var(--blue)}
.suggest{margin-top:8px;font-size:12.5px;padding:6px 10px;border-radius:6px;background:var(--blue-soft);color:var(--blue);display:none}
.suggest.show{display:block}
.suggest b{font-weight:650}

.counter{margin-top:14px;border:1px solid #e6c9a8;background:var(--amber-soft);border-radius:8px;padding:12px;display:none}
.counter.show{display:block}
.counter .ct{font-weight:600;color:var(--amber);font-size:13px;margin-bottom:6px}
.counter .cb{font-size:13px;color:var(--ink2);line-height:1.65}

.bridge{margin-top:14px;border:1px solid var(--line);border-radius:8px;padding:12px;background:var(--soft)}
.bridge .bt{font-size:12px;letter-spacing:.06em;color:var(--muted);text-transform:uppercase;margin-bottom:6px}
.bridge .formula{font-family:Consolas,monospace;font-size:14px;font-weight:600;color:var(--blue);margin-bottom:6px}
.bridge .detail{font-size:12.5px;color:var(--ink2);line-height:1.65}

.card-actions{display:flex;gap:10px;margin-top:18px;align-items:center;flex-wrap:wrap}
.btn{background:var(--ink);color:#fff;border:none;padding:9px 18px;border-radius:8px;cursor:pointer;font-size:13.5px;font-weight:600}
.btn:hover{opacity:.88}
.btn.ghost{background:transparent;color:var(--ink2);border:1px solid var(--line2)}
.card-out{margin-top:14px;display:none}
.card-out.show{display:block}
.card-out textarea{width:100%;height:240px;border:1px solid var(--line2);border-radius:8px;padding:12px;font-family:Consolas,monospace;font-size:12.5px;background:#fff;color:var(--ink)}

.framework{margin-top:30px;border-top:1px solid var(--line);padding-top:18px}
.framework h2{font-size:15px;font-weight:600;margin:0 0 10px}
.framework ol{margin:0;padding-left:20px;font-size:13.5px;color:var(--ink2);line-height:2}
.framework li b{color:var(--ink)}

footer{margin:30px 0 50px;padding-top:16px;border-top:1px solid var(--line);font-size:12.5px;color:var(--faint);line-height:1.8}
</style>
</head>
<body>
<div class="wrap">

<header>
  <div class="kicker">
    <span class="tag">对读台 · Duidutai</span>
    <span>两篇材料 → 找结论分歧 → 点回原文核对 → 人下判断</span>
  </div>
  <h1 id="case-title">找出结论分歧<small>不替你做裁判</small></h1>
  <p class="sub">工具搬运两边原文证据，把「分歧来自数据还是口径」的判断权交还给你。点「核对原文」可在快照内定位原句；勾选依据后由固定规则给出建议标签，最终由你确认。</p>

  <div class="badges">
    <span class="badge machine"><span class="dot"></span><span class="lbl">证据回链 <b style="color:var(--ink)">__N_OK__/__N_TOTAL__</b>（机器复算，运行 verify.py）</span></span>
    <span class="badge gold"><span class="dot"></span><span class="lbl">归因复核 <b style="color:var(--ink)">__GOLD_N__/__GOLD_N__</b>（离线人工金标）</span></span>
  </div>
  <div class="disclose">Demo 模式：候选分歧卡片来自离线人工标注（gold labels），本页零依赖、无 key、无后端。仓库内 <code>pipeline/</code> 可对任意新材料自动复现抽取（需自备模型 key）。判断依据勾选由确定性规则给建议，不调用模型。</div>
</header>

<div class="tabs" id="tabs"></div>
<div class="verdict-bar" id="verdict-bar"></div>

<div class="panels">
  <div class="src-col" id="src-a"></div>
  <div class="mid-col" id="mid"></div>
  <div class="src-col" id="src-b"></div>
</div>

<div class="card-actions">
  <button class="btn" onclick="genCard()">生成《分歧核对卡》</button>
  <button class="btn ghost" onclick="copyCard()">复制为 Markdown</button>
  <button class="btn ghost" onclick="resetJudge()">重置</button>
</div>
<div class="card-out" id="card-out"><textarea id="card-ta" readonly></textarea></div>

<div class="framework">
  <h2>五道核对关（顺序是刻意的：先确认是否在量同一个东西，再比数字）</h2>
  <ol id="framework-ol"></ol>
</div>

<footer id="footer"></footer>

</div>

<script>
var DATA = __DATA__;
var VR = __VR__;
var state = {};
var currentCase = 0;
var viewMode = 'all';

var ctxByQuote = {};
(function(){
  VR.details.forEach(function(d){
    if(d.matched && d.quote){ ctxByQuote[d.quote] = {start:d.char_start, end:d.char_end, snapshot:d.snapshot, context:d.context}; }
  });
})();

function esc(s){return (s||'').replace(/[&<>"]/g,function(c){return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]})}
function chgCls(v){
  if(v==null||v==='')return '';
  var s=String(v);
  if(s.indexOf('+')===0||s.indexOf('增')>=0||s.indexOf('提升')>=0||s.indexOf('突破')>=0)return 'up';
  if(s.indexOf('−')===0||s.indexOf('-')===0||s.indexOf('降')>=0||s.indexOf('下滑')>=0)return 'down';
  return '';
}
function hlNums(s, cls){
  if(s==null)return '';
  return esc(s).replace(/(\\d+(?:\\.\\d+)?%?)/g, '<span class="diffnum '+cls+'">$1</span>');
}
function hlQual(s){
  if(s==null)return '';
  var t = esc(s);
  var words = ['批发','零售','出口','含','不含','含税','不含税','名义','实际','渗透率','全口径','规模以上','单月','累计','同比','环比','厂商','终端','渠道'];
  words.forEach(function(w){ t = t.replace(new RegExp(w,'g'), '<span class="qual">'+w+'</span>'); });
  return t;
}

function render(){
  var c = DATA.cases[currentCase];
  document.getElementById('case-title').innerHTML = c.title + '<small>' + c.type + '</small>';
  document.getElementById('verdict-bar').innerHTML = '<b>A 主张：</b>' + esc(c.thesis_a) + '　<b>B 主张：</b>' + esc(c.thesis_b);

  var tabsHtml = DATA.cases.map(function(x,i){
    var a = i===currentCase?'active':'';
    var cross = x.cross_doc ? ' cross' : '';
    return '<div class="tab '+a+cross+'" onclick="switchCase('+i+')">' + (i+1) + '. ' + esc(x.title.slice(0,18)) + '<span class="tt">' + esc(x.type) + '</span></div>';
  }).join('');
  var vsHtml = '<span class="view-switch">' +
    '<span class="vs-btn '+(viewMode==='all'?'active':'')+'" onclick="setView(\\'all\\')">对齐全表</span>' +
    '<span class="vs-btn '+(viewMode==='diff'?'active':'')+'" onclick="setView(\\'diff\\')">只看分歧</span></span>';
  document.getElementById('tabs').innerHTML = tabsHtml + vsHtml;

  document.getElementById('src-a').innerHTML = renderSrc(c, 'a');
  document.getElementById('src-b').innerHTML = renderSrc(c, 'b');
  document.getElementById('mid').innerHTML = renderMid(c);

  document.getElementById('framework-ol').innerHTML = DATA.meta.framework.map(function(f){
    return '<li>' + esc(f) + '</li>';
  }).join('');

  document.getElementById('footer').innerHTML = '数据快照：cases/snapshots/（含 url + fetched_at + sha256，verify.py 只对快照跑，不依赖线上页面）。<br>' +
    '理念：AI 不裁判。参考 StudyDiff（grounding 先行、不做归因排序）、dissonance（offset+哈希回链）、ornaml（点引用跳原文）。详见 README 与 docs/why-not-ai-judge.md。';
}

function renderSrc(c, side){
  var s = c.sources[side];
  var rows = c.rows.map(function(r, i){
    var v = side==='a' ? r.a_value : r.b_value;
    var ch = side==='a' ? r.a_change : r.b_change;
    var q = side==='a' ? r.a_quote : r.b_quote;
    var sc = side==='a' ? r.a_scope : r.b_scope;
    var cc = chgCls(ch);
    return '<div class="quote-card" id="q-'+side+'-'+i+'" onclick="toggleCtx('+i+',\\''+side+'\\')">' +
      '<div class="m">'+esc(r.metric)+'</div>' +
      '<div class="val">'+hlNums(v)+'</div>' +
      '<div class="chg '+cc+'">'+hlNums(ch)+'</div>' +
      '<div class="q">“'+esc(q)+'”</div>' +
      '<div class="scope">'+hlQual(sc)+'</div>' +
      '<div class="ctx-panel" id="ctx-'+side+'-'+i+'"></div>' +
      '</div>';
  }).join('');
  var crossNote = c.cross_doc ? '' : '<div style="font-size:11.5px;color:var(--faint);margin-bottom:8px">（本例为同一篇材料的两段，演示假分歧）</div>';
  return '<div class="src-head">来源 ' + side.toUpperCase() + '</div>' +
    '<div class="src-title">'+esc(s.name)+'</div>' +
    '<div class="src-url"><a href="'+esc(s.url)+'" target="_blank">'+esc(s.url)+'</a></div>' +
    crossNote + rows;
}

function toggleCtx(i, side){
  var c = DATA.cases[currentCase];
  var q = side==='a' ? c.rows[i].a_quote : c.rows[i].b_quote;
  var panel = document.getElementById('ctx-'+side+'-'+i);
  var info = ctxByQuote[q];
  if(!panel) return;
  if(panel.classList.contains('show')){ panel.classList.remove('show'); return; }
  if(info && info.context){
    var ctx = info.context;
    var qEsc = esc(q);
    var qRe = new RegExp(qEsc.replace(/[.*+?^${}()|[\\]\\\\]/g, '\\\\$&'));
    var locate = q.replace(/\\s+/g,'');
    panel.innerHTML = '<div class="ctx-h">原文上下文 · 第 ' + (ctx.para_idx>=0?ctx.para_idx:'?') + ' 段 · ' + esc(info.snapshot) + '</div>' +
      '<div class="ctx-before">…' + esc(ctx.before) + '</div>' +
      '<div class="ctx-hit">' + esc(ctx.hit).replace(qRe, function(m){return '<mark>'+m+'</mark>'}) + '</div>' +
      '<div class="ctx-after">' + esc(ctx.after) + '…</div>' +
      '<div class="locate">Ctrl+F 定位串：<code>' + esc(locate.slice(0,40)) + '</code></div>';
  } else {
    panel.innerHTML = '<div class="ctx-h">未在快照中定位到该句</div>';
  }
  panel.classList.add('show');
}

function renderMid(c){
  var idxs = c.rows.map(function(r, i){ return i; });
  if(viewMode==='diff'){
    idxs = c.rows.map(function(r, i){ return i; }).filter(function(i){
      return state[c.id] && state[c.id][i] && state[c.id][i].judge==='diff';
    });
    if(idxs.length===0){
      return '<div class="mid-title">只看分歧</div>' +
        '<div style="font-size:13px;color:var(--muted);padding:14px 4px">还没有判定为「不同」的行。回到「对齐全表」逐行判定后，这里只显示你标记的冲突点。</div>' +
        renderBridgeAndCounter(c);
    }
  }
  var rows = idxs.map(function(i){
    var r = c.rows[i];
    var sel = (state[c.id]&&state[c.id][i]) || {};
    return '<div class="judge-row" data-row="'+i+'">' + renderRow(c, i, sel) + '</div>';
  }).join('');
  return '<div class="mid-title">'+(viewMode==='diff'?'只看分歧 · 你标记的冲突点':'逐项判定 · 依据勾选 · 规则建议')+'</div>' + rows + renderBridgeAndCounter(c);
}

function renderBridgeAndCounter(c){
  var bridge = '';
  if(c.bridge && c.bridge.formula){
    bridge = '<div class="bridge"><div class="bt">'+esc(c.bridge.label)+'</div>' +
      '<div class="formula">'+esc(c.bridge.formula)+'</div>' +
      '<div class="detail">'+esc(c.bridge.detail)+'</div></div>';
  }
  var counter = '<div class="counter" id="counter"><div class="ct">反证卡 · 别急着下结论</div>' +
    '<div class="cb">'+esc(c.verdict_hint)+'</div></div>';
  return bridge + counter;
}

function renderRow(c, i, sel){
  var r = c.rows[i];
  var judge = sel.judge || '';
  return '<div class="metric">'+esc(r.metric)+'</div>' +
    '<div class="compare"><span class="cmp-a">A '+hlNums(r.a_value)+'</span><span class="vs">vs</span><span class="cmp-b">B '+hlNums(r.b_value)+'</span></div>' +
    '<div class="judge-btns">' +
      '<div class="jbtn '+(judge==='agree'?'sel-agree':'')+'" onclick="judge('+i+',\\'agree\\')">一致</div>' +
      '<div class="jbtn '+(judge==='diff'?'sel-diff':'')+'" onclick="judge('+i+',\\'diff\\')">不同</div>' +
      '<div class="jbtn '+(judge==='none'?'sel-none':'')+'" onclick="judge('+i+',\\'none\\')">未报告</div>' +
    '</div>' + renderEvidence(c, i, sel);
}

function renderEvidence(c, i, sel){
  var opts = DATA.meta.decision_rules.evidence_options;
  var checked = sel.evidence || [];
  var chips = opts.map(function(o){
    var on = checked.indexOf(o.key)>=0 ? 'on' : '';
    return '<span class="ev-chip '+on+'" onclick="toggleEv('+i+',\\''+o.key+'\\')">'+esc(o.label)+'</span>';
  }).join('');
  var sg = suggestLabel(checked);
  return '<div class="evidence"><div class="ev-h">判断依据（勾选后由规则给建议标签）</div>' +
    '<div class="ev-opts">'+chips+'</div>' +
    '<div class="suggest '+(sg?'show':'')+'" id="suggest-'+i+'">建议标签：<b>'+esc(sg||'')+'</b>（由你确认）</div>' +
    '</div>';
}

function suggestLabel(ev){
  var mapping = DATA.meta.decision_rules.mapping;
  var priority = DATA.meta.decision_rules.priority;
  for(var p=0;p<priority.length;p++){
    if(ev.indexOf(priority[p])>=0) return mapping[priority[p]];
  }
  if(ev.indexOf('unclear')>=0) return '待核验';
  return '';
}

function toggleEv(i, key){
  var c = DATA.cases[currentCase];
  if(!state[c.id]) state[c.id]={};
  if(!state[c.id][i]) state[c.id][i]={judge:'',evidence:[]};
  var ev = state[c.id][i].evidence;
  var idx = ev.indexOf(key);
  if(idx>=0) ev.splice(idx,1); else ev.push(key);
  var row = document.querySelector('[data-row="'+i+'"]');
  if(row){ row.innerHTML = renderRow(c, i, state[c.id][i]); }
}

function setView(mode){ viewMode = mode; render(); }
function switchCase(i){ currentCase=i; render(); }

function judge(i, v){
  var c = DATA.cases[currentCase];
  if(!state[c.id]) state[c.id]={};
  if(!state[c.id][i]) state[c.id][i]={judge:'',evidence:[]};
  state[c.id][i].judge = v;
  var row = document.querySelector('[data-row="'+i+'"]');
  if(row){ row.innerHTML = renderRow(c, i, state[c.id][i]); }
  var hasDiff = Object.keys(state[c.id]||{}).some(function(k){ return state[c.id][k].judge==='diff'; });
  var counter = document.getElementById('counter');
  if(counter) counter.classList.toggle('show', hasDiff);
}

function resetJudge(){ state={}; render(); }

function genCard(){
  var c = DATA.cases[currentCase];
  var rules = DATA.meta.decision_rules;
  var lines = [];
  lines.push('# 分歧核对卡 · ' + c.title);
  lines.push('');
  lines.push('类型（金标）：' + c.type + '　|　A 主张：' + c.thesis_a + '　|　B 主张：' + c.thesis_b);
  lines.push('');
  lines.push('## 逐项判定');
  c.rows.forEach(function(r, i){
    var sel = (state[c.id]&&state[c.id][i]) || {};
    var judgeLabel = {'agree':'一致','diff':'不同','none':'未报告'}[sel.judge] || '未判定';
    var ev = (sel.evidence||[]).map(function(k){
      var o = rules.evidence_options.filter(function(x){return x.key===k})[0];
      return o?o.label:k;
    }).join('；');
    var sg = suggestLabel(sel.evidence||[]);
    lines.push('- ' + r.metric + '：判定=' + judgeLabel + '　依据=' + (ev||'（未勾选）') + '　规则建议=' + (sg||'—'));
  });
  lines.push('');
  if(c.bridge && c.bridge.formula){
    lines.push('## ' + c.bridge.label);
    lines.push(c.bridge.formula);
    lines.push(c.bridge.detail);
    lines.push('');
  }
  lines.push('## 一句话结论');
  lines.push(c.verdict_hint);
  lines.push('');
  lines.push('## 还差什么没核实');
  lines.push('（使用者自行补充，如“新能源子集库存差原文未单列”）');
  var md = lines.join('\\n');
  document.getElementById('card-ta').value = md;
  document.getElementById('card-out').classList.add('show');
  return md;
}

function copyCard(){
  var md = genCard();
  if(navigator.clipboard){ navigator.clipboard.writeText(md); }
}

render();
</script>
</body>
</html>
"""

html = HTML.replace("__DATA__", DATA_JSON).replace("__VR__", VR_JSON)
html = html.replace("__N_OK__", str(N_OK)).replace("__N_TOTAL__", str(N_TOTAL)).replace("__GOLD_N__", str(GOLD_N))

out = os.path.join(BASE, "index.html")
open(out, "w", encoding="utf-8").write(html)
print(f"已生成 {out}")
print(f"证据回链 {N_OK}/{N_TOTAL}，金标 {GOLD_N} 例")
