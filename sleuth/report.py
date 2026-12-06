"""Static dashboard generator.

Output: docs/index.html with the dataset inlined (no fetches, works offline and
on GitHub Pages) plus docs/data.json for machine use. Mobile-first: this is
designed for an Android phone first, desktop second.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from . import config, db, freeguard, frontier, identity, providers, rankings, sources, util

TEMPLATE = r"""<!doctype html>
<html lang="en"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="color-scheme" content="light dark">
<title>Stealth LLM Intelligence Hub</title>
<style>
:root{--bg:#0d1117;--panel:#161b22;--panel2:#1c2129;--line:#2b333d;--text:#e6edf3;
--dim:#93a1b0;--accent:#2dd4bf;--ok:#3fb950;--warn:#d29922;--bad:#f85149;--blue:#58a6ff;
--violet:#bc8cff;--radius:10px}
@media (prefers-color-scheme:light){:root{--bg:#f6f8fa;--panel:#fff;--panel2:#eef2f5;
--line:#d6dee5;--text:#12181f;--dim:#5b6875;--accent:#0d9488;--ok:#1a7f37;--warn:#9a6700;
--bad:#cf222e;--blue:#0969da;--violet:#8250df}}
*{box-sizing:border-box;-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--text);font:15px/1.5 system-ui,-apple-system,
"Segoe UI",Roboto,sans-serif;padding-bottom:24px}
header{position:sticky;top:0;z-index:20;background:var(--panel);border-bottom:1px solid var(--line);
padding:10px 14px calc(8px + env(safe-area-inset-bottom,0px))}
h1{font-size:16px;margin:0 0 2px;letter-spacing:-.01em}
h1 span{color:var(--accent)}
.sub{color:var(--dim);font-size:11.5px}
nav{display:flex;gap:6px;overflow-x:auto;margin-top:8px;padding-bottom:2px;
scrollbar-width:none;-webkit-overflow-scrolling:touch}
nav::-webkit-scrollbar{display:none}
nav button{flex:0 0 auto;background:var(--panel2);color:var(--dim);border:1px solid var(--line);
border-radius:999px;padding:7px 13px;font-size:12.5px;font-weight:600;white-space:nowrap;
cursor:pointer}
nav button.on{background:var(--accent);border-color:var(--accent);color:#06231f}
main{padding:12px}
section{display:none}section.on{display:block}
.card{background:var(--panel);border:1px solid var(--line);border-radius:var(--radius);
padding:12px;margin-bottom:10px}
.card h2{font-size:13px;margin:0 0 8px;color:var(--dim);text-transform:uppercase;
letter-spacing:.06em;font-weight:700}
.kpis{display:grid;grid-template-columns:repeat(2,1fr);gap:8px}
@media(min-width:560px){.kpis{grid-template-columns:repeat(4,1fr)}}
.kpi{background:var(--panel2);border-radius:8px;padding:10px}
.kpi b{display:block;font-size:22px;line-height:1.15;font-variant-numeric:tabular-nums}
.kpi span{font-size:11px;color:var(--dim)}
table{width:100%;border-collapse:collapse;font-size:12.5px}
th,td{text-align:left;padding:7px 6px;border-bottom:1px solid var(--line);vertical-align:top}
th{color:var(--dim);font-size:10.5px;text-transform:uppercase;letter-spacing:.05em;
cursor:pointer;white-space:nowrap;position:sticky;top:0;background:var(--panel)}
tbody tr:active{background:var(--panel2)}
.mono{font-family:ui-monospace,"SF Mono",Menlo,monospace;font-size:11.5px}
.wrap{overflow-x:auto;-webkit-overflow-scrolling:touch}
.tag{display:inline-block;padding:1px 6px;border-radius:5px;font-size:10px;font-weight:700;
letter-spacing:.03em;white-space:nowrap}
.t-CONFIRMED{background:rgba(63,185,80,.16);color:var(--ok)}
.t-HIGH{background:rgba(45,212,191,.16);color:var(--accent)}
.t-PROBABLE{background:rgba(210,153,34,.18);color:var(--warn)}
.t-UNKNOWN{background:rgba(248,81,73,.15);color:var(--bad)}
.t-stealth{background:rgba(188,140,255,.16);color:var(--violet)}
.t-free{background:rgba(63,185,80,.16);color:var(--ok)}
.t-paid{background:rgba(248,81,73,.14);color:var(--bad)}
.t-ok{background:rgba(63,185,80,.16);color:var(--ok)}
.t-err{background:rgba(248,81,73,.14);color:var(--bad)}
input[type=search],select{width:100%;background:var(--panel2);border:1px solid var(--line);
color:var(--text);border-radius:8px;padding:9px 11px;font-size:14px;margin-bottom:8px}
.row{display:flex;gap:8px}.row>*{flex:1}
.bar{height:5px;background:var(--panel2);border-radius:3px;overflow:hidden;margin-top:4px}
.bar i{display:block;height:100%;background:var(--accent)}
.muted{color:var(--dim)}.small{font-size:11.5px}
.rank{display:flex;justify-content:space-between;gap:8px;padding:6px 0;
border-bottom:1px solid var(--line);font-size:13px}
.rank:last-child{border:0}
.rank b{font-variant-numeric:tabular-nums}
details{border-top:1px solid var(--line);padding-top:8px;margin-top:8px}
summary{cursor:pointer;color:var(--dim);font-size:12px}
code{background:var(--panel2);padding:1px 5px;border-radius:4px;font-size:11.5px}
pre{background:var(--panel2);padding:10px;border-radius:8px;overflow-x:auto;font-size:11.5px;
margin:6px 0}
.empty{color:var(--dim);font-size:13px;padding:14px 0;text-align:center}
.pill{font-size:10.5px;padding:2px 7px;border-radius:999px;background:var(--panel2);
color:var(--dim);display:inline-block;margin:0 4px 4px 0}
a{color:var(--blue)}
</style></head><body>
<header>
  <h1>Stealth LLM <span>Intelligence Hub</span></h1>
  <div class="sub">FREE_ONLY &middot; <span id="hdr-gen"></span> &middot; <span id="hdr-counts"></span></div>
  <nav id="nav"></nav>
</header>
<main id="main"></main>
<script>
const DATA = %%DATA%%;
const D = DATA;                       // one alias, used by boot and by render()
const $ = (s,r=document)=>r.querySelector(s);
const el = (t,c,h)=>{const n=document.createElement(t);if(c)n.className=c;if(h!=null)n.innerHTML=h;return n;};
const esc = s => String(s==null?'':s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const cls = v => 't-'+String(v||'UNKNOWN').split(' ')[0];
const pct = v => (v==null?'&mdash;':(v*100).toFixed(0)+'%');
const num = v => (v==null?'&mdash;':Number(v).toLocaleString());
const dec = (v,d=2)=> (v==null?'&mdash;':Number(v).toFixed(d));

const TABS=[['overview','Overview'],['models','Models'],['stealth','Stealth'],['identity','Identity'],
['deploy','Deployments'],['queue','Queue'],['results','Results'],['frontier','Frontier'],
['quota','Quota'],['history','History'],['settings','Settings'],['export','Export']];

function table(cols, rows, opts={}){
  const w=el('div','wrap');
  const t=el('table');
  const thead=el('thead'); const tr=el('tr');
  cols.forEach(c=>{const th=el('th',null,esc(c.label)); th.onclick=()=>sortBy(c.key); tr.appendChild(th);});
  thead.appendChild(tr); t.appendChild(thead);
  const tb=el('tbody'); tb.id=opts.id||'';
  rows.forEach(r=>{
    const row=el('tr');
    cols.forEach(c=>{
      const td=el('td'); const v=c.render?c.render(r):esc(r[c.key]);
      td.innerHTML=v==null?'&mdash;':v; row.appendChild(td);
    });
    tb.appendChild(row);
  });
  t.appendChild(tb); w.appendChild(t);
  if(!rows.length) w.appendChild(el('div','empty',opts.emptyText||'Nothing here yet.'));
  return w;
}
let sortState={};
function sortBy(k){sortState.k=k;render();}

/* ---------------------------------------------------------------- render */
function render(){
  const tab=(location.hash||'').replace('#','')||'overview';
  const main=$('#main'); main.innerHTML='';
  const S={};
  S.overview=()=>{
    const o=D.overview;
    const k=el('div','card');
    k.appendChild(el('h2',null,'At a glance'));
    const g=el('div','kpis');
    [['Models',o.models],['Free deployments',o.free_deployments],
     ['Stealth, unidentified',o.unidentified_stealth],
     ['Need benchmark',o.need_benchmark],['Benchmarked',o.benchmarked],
     ['Sources ok',o.sources_ok+'/'+o.sources_total],['Requests today',o.requests_today],
     ['Frontier refs',o.frontier_rows]].forEach(([l,v])=>{
      const d=el('div','kpi',`<b>${esc(v)}</b><span>${esc(l)}</span>`); g.appendChild(d);
    });
    k.appendChild(g); main.appendChild(k);

    const n=el('div','card'); n.appendChild(el('h2',null,'What to do next'));
    o.next_actions.forEach(a=>{
      n.appendChild(el('div','small',`<div style="padding:6px 0;border-bottom:1px solid var(--line)">
        <b>${esc(a.title)}</b><div class="muted">${esc(a.detail)}</div></div>`));
    });
    main.appendChild(n);

    if(o.new_stealth.length){
      const s=el('div','card'); s.appendChild(el('h2',null,'Newest stealth models'));
      s.appendChild(table([
        {key:'advertised_name',label:'Model'},
        {key:'identity_confidence',label:'Identity',render:r=>`<span class="tag ${cls(r.identity_confidence)}">${esc(r.identity_confidence)}</span>`},
        {key:'provider_count',label:'Hosts'},
      ],o.new_stealth));
      main.appendChild(s);
    }
    const b=el('div','card'); b.appendChild(el('h2',null,'Best measured (overall)'));
    if(!D.rankings.boards.overall.length) b.appendChild(el('div','empty','No measured results yet. Screening requires explicit authorization and a free API key.'));
    D.rankings.boards.overall.slice(0,8).forEach((r,i)=>{
      b.appendChild(el('div','rank',`<span><b>${i+1}.</b> <a href="#models">${esc(D.modelName[r.model_id]||r.model_id)}</a>
        <span class="tag t-${esc(r.confidence.toUpperCase())}">${esc(r.confidence)}</span></span>
        <b>${dec(r.value*100,0)}</b>`));
    });
    main.appendChild(b);

    const f=el('div','card'); f.appendChild(el('h2',null,'Best free value'));
    D.rankings.boards.free_value.slice(0,8).forEach((r,i)=>{
      f.appendChild(el('div','rank',`<span><b>${i+1}.</b> ${esc(D.modelName[r.model_id]||r.model_id)}</span><b>${dec(r.value,1)}</b>`));
    });
    if(!D.rankings.boards.free_value.length) f.appendChild(el('div','empty','No candidates with free deployments.'));
    main.appendChild(f);
  };

  S.models=()=>{
    const c=el('div','card'); c.appendChild(el('h2',null,'Model directory'));
    c.appendChild(inputs('q-models',[['status','Status',D.statuses],['conf','Identity',['CONFIRMED','HIGH CONFIDENCE','PROBABLE','UNKNOWN']]]));
    main.appendChild(c);
    const rows=filterModels();
    const t=table([
      {key:'advertised_name',label:'Model',render:r=>`<div>${esc(r.advertised_name)}</div>
        <div class="mono muted">${esc(r.id)}</div>`},
      {key:'identity_confidence',label:'Identity',render:r=>`<span class="tag ${cls(r.identity_confidence)}">${esc(r.identity_confidence)}</span>`},
      {key:'developer',label:'Developer',render:r=>esc(r.developer||'&mdash;')},
      {key:'status',label:'Status'},
      {key:'free_deployments',label:'Free'},
      {key:'benchmark_status',label:'Tests'},
      {key:'last_seen',label:'Last seen',render:r=>esc((r.last_seen||'').slice(0,10))},
    ],rows,{emptyText:'Run discovery to populate the registry.'});
    const w=el('div','card'); w.appendChild(t); main.appendChild(w);
  };

  S.stealth=()=>{
    const c=el('div','card'); c.appendChild(el('h2',null,'Stealth discovery'));
    c.appendChild(el('div','small muted',`Models flagged by codename, stealth namespace, or "free + closed-weights + no published mapping". ${D.overview.unidentified_stealth} remain unidentified.`));
    main.appendChild(c);
    const rows=D.models.filter(m=>m.stealth).sort((a,b)=>(b.first_seen||'').localeCompare(a.first_seen||''));
    const w=el('div','card');
    w.appendChild(table([
      {key:'stealth_codename',label:'Codename'},
      {key:'advertised_name',label:'Advertised'},
      {key:'identity_confidence',label:'Identity',render:r=>`<span class="tag ${cls(r.identity_confidence)}">${esc(r.identity_confidence)}</span>`},
      {key:'developer',label:'Dev'},
      {key:'first_seen',label:'First seen',render:r=>esc((r.first_seen||'').slice(0,10))},
      {key:'hosts',label:'Hosts',render:r=>esc(r.hosts.join(', ')||'&mdash;')},
    ],rows,{emptyText:'No stealth models detected yet.'}));
    main.appendChild(w);
  };

  S.identity=()=>{
    const c=el('div','card'); c.appendChild(el('h2',null,'Identity evidence'));
    c.appendChild(el('div','small muted','Evidence is graded by kind and combined as 1-&prod;(1-w). Behavioural similarity alone never reaches CONFIRMED.'));
    main.appendChild(c);
    const w=el('div','card');
    w.appendChild(table([
      {key:'model_id',label:'Model',render:r=>`<a href="#" data-m="${esc(r.model_id)}">${esc(D.modelName[r.model_id]||r.model_id)}</a>`},
      {key:'score',label:'Score',render:r=>`${dec(r.score,2)}<div class="bar"><i style="width:${Math.round(r.score*100)}%"></i></div>`},
      {key:'class',label:'Class',render:r=>`<span class="tag ${cls(r.class)}">${esc(r.class)}</span>`},
      {key:'n',label:'Evidence'},
    ],D.identity,{emptyText:'No evidence collected.'}));
    main.appendChild(w);
    const d=el('div','card'); d.appendChild(el('h2',null,'Evidence detail'));
    D.evidence.slice(0,120).forEach(e=>{
      const x=el('div','small',`<div style="padding:6px 0;border-bottom:1px solid var(--line)">
        <b>${esc(D.modelName[e.model_id]||e.model_id)}</b>
        <span class="tag t-stealth">${esc(e.kind)}</span>
        <div class="muted">${esc(e.claim)}</div>
        <div class="muted mono">${esc(e.source_id||'')} ${e.url?`&middot; <a href="${esc(e.url)}" target="_blank" rel="noopener">source</a>`:''}</div></div>`);
      d.appendChild(x);
    });
    if(!D.evidence.length) d.appendChild(el('div','empty','No evidence yet.'));
    main.appendChild(d);
  };

  S.deploy=()=>{
    const c=el('div','card'); c.appendChild(el('h2',null,'Provider availability matrix'));
    c.appendChild(inputs('q-dep',[['provider','Provider',D.providers],['free','Cost',['free','paid']]]));
    main.appendChild(c);
    const rows=filterDeps();
    const w=el('div','card');
    w.appendChild(table([
      {key:'provider',label:'Provider'},
      {key:'provider_model_id',label:'Model id',render:r=>`<span class="mono">${esc(r.provider_model_id)}</span>`},
      {key:'free',label:'Cost',render:r=>r.free==1?'<span class="tag t-free">free</span>':'<span class="tag t-paid">paid</span>'},
      {key:'context_limit',label:'Ctx',render:r=>num(r.context_limit)},
      {key:'output_limit',label:'Out',render:r=>num(r.output_limit)},
      {key:'supports_tools',label:'Tools',render:r=>r.supports_tools==1?'yes':'&mdash;'},
      {key:'availability',label:'State'},
      {key:'last_seen',label:'Seen',render:r=>esc((r.last_seen||'').slice(0,10))},
    ],rows,{emptyText:'No deployments discovered.'}));
    main.appendChild(w);
  };

  S.queue=()=>{
    const c=el('div','card'); c.appendChild(el('h2',null,'Testing queue'));
    c.appendChild(el('div','small muted','Priority = sum of documented reasons. "Already tested recently" is heavily negative, so quota is not spent twice.'));
    main.appendChild(c);
    const rows=[...D.queue].sort((a,b)=>b.priority-a.priority);
    const w=el('div','card');
    w.appendChild(table([
      {key:'rank',label:'#',render:r=>esc(rows.indexOf(r)+1)},
      {key:'model',label:'Model',render:r=>`${esc(D.modelName[r.model_id]||r.model_id)}<div class="mono muted">${esc(r.model_id)}</div>`},
      {key:'status',label:'Status'},
      {key:'priority',label:'Prio',render:r=>`<b>${dec(r.priority,0)}</b>`},
      {key:'reasons',label:'Why',render:r=>r.reasons.map(x=>`<span class="pill">${esc(x)}</span>`).join('')},
    ],rows,{emptyText:'Queue is empty.'}));
    main.appendChild(w);
  };

  S.results=()=>{
    const c=el('div','card'); c.appendChild(el('h2',null,'Measured results'));
    c.appendChild(el('div','small muted',`Independently measured by this project (suite v${esc(D.suite_version)}). Published figures live under Frontier and are never mixed in.`));
    main.appendChild(c);
    const board=key=>{
      const b=D.rankings.boards[key]||[];
      if(!b.length) return;
      const card=el('div','card'); card.appendChild(el('h2',null,key.replace(/_/g,' ')));
      b.slice(0,10).forEach((r,i)=>{
        card.appendChild(el('div','rank',`<span><b>${i+1}.</b> ${esc(D.modelName[r.model_id]||r.model_id)}
          <span class="tag t-${esc((r.confidence||'').toUpperCase())}">${esc(r.confidence)}</span>
          <span class="muted small">n=${r.n_results}</span></span><b>${dec(r.value,2)}</b>`));
      });
      main.appendChild(card);
    };
    ['overall','reasoning','math','coding','debugging','instruction_following',
     'structured_output','context_retrieval','tool_calling','agentic','speed','efficiency']
      .forEach(board);
    if(!D.results.length){
      const e=el('div','card'); e.appendChild(el('div','empty',
        'No benchmark results yet. Results appear here after an authorized run against a verified free deployment.'));
      main.appendChild(e);
    }
    const w=el('div','card'); w.appendChild(el('h2',null,'Result rows'));
    w.appendChild(table([
      {key:'model_id',label:'Model',render:r=>esc(D.modelName[r.model_id]||r.model_id)},
      {key:'prompt_id',label:'Prompt'},
      {key:'dimension',label:'Dimension'},
      {key:'score',label:'Score',render:r=>dec(r.score,2)},
      {key:'passed',label:'Pass',render:r=>r.passed==1?'<span class="tag t-ok">yes</span>':'<span class="tag t-err">no</span>'},
      {key:'latency_ms',label:'ms',render:r=>r.latency_ms?dec(r.latency_ms,0):'&mdash;'},
      {key:'executed_at',label:'When',render:r=>esc((r.executed_at||'').slice(0,16).replace('T',' '))},
    ],D.results.slice(0,200)));
    main.appendChild(w);
  };

  S.frontier=()=>{
    const c=el('div','card'); c.appendChild(el('h2',null,'Frontier comparisons'));
    c.appendChild(el('div','small muted','Grouped strictly by benchmark: incompatible versions are never averaged. Kinds are labelled.'));
    main.appendChild(c);
    if(!D.frontier.length){
      const e=el('div','card'); e.appendChild(el('div','empty','No published reference collected yet. Use frontier refresh, or import JSON.'));
      main.appendChild(e);
    }
    D.frontier.forEach(g=>{
      const card=el('div','card');
      card.appendChild(el('h2',null,esc(g.label)));
      card.appendChild(el('div','small muted',`metric: ${esc(g.metric)} &middot; kinds: ${esc(g.kinds_present.join(', '))} &middot; <a href="${esc(g.url)}" target="_blank" rel="noopener">source</a>`));
      card.appendChild(table([
        {key:'model_label',label:'Model'},
        {key:'value',label:'Value',render:r=>`<b>${dec(r.value,2)}</b>`},
        {key:'kind',label:'Kind',render:r=>`<span class="tag ${r.kind==='independent'?'t-ok':(r.kind==='published'?'t-HIGH':'t-PROBABLE')}">${esc(r.kind)}</span>`},
        {key:'as_of',label:'As of'},
        {key:'verified',label:'Verified',render:r=>r.verified?'yes':'no'},
      ],g.rows.slice(0,25)));
      main.appendChild(card);
    });
  };

  S.quota=()=>{
    const c=el('div','card'); c.appendChild(el('h2',null,'Free quota tracking'));
    c.appendChild(el('div','small muted',`Soft cap = ${(D.soft_cap_fraction*100).toFixed(0)}% of the published daily free quota. This project never exhausts a quota.`));
    main.appendChild(c);
    const w=el('div','card');
    w.appendChild(table([
      {key:'label',label:'Provider'},
      {key:'published_daily_quota',label:'Free/day',render:r=>r.published_daily_quota==null?'unpublished':num(r.published_daily_quota)},
      {key:'soft_cap',label:'Our cap',render:r=>r.soft_cap==null?'&mdash;':num(r.soft_cap)},
      {key:'requests_used_today',label:'Used today'},
      {key:'remaining_today',label:'Left',render:r=>r.remaining_today==null?'&mdash;':num(r.remaining_today)},
      {key:'has_key',label:'Key',render:r=>r.has_key?'<span class="tag t-ok">yes</span>':'<span class="tag t-err">no</span>'},
      {key:'requires_card',label:'Card',render:r=>r.requires_card==null?'?':(r.requires_card?'required':'no')},
    ],D.quota));
    main.appendChild(w);
    const l=el('div','card'); l.appendChild(el('h2',null,'Ledger (recent)'));
    l.appendChild(table([
      {key:'ts',label:'When',render:r=>esc((r.ts||'').slice(0,16).replace('T',' '))},
      {key:'provider',label:'Provider'},
      {key:'model',label:'Model'},
      {key:'tokens_in',label:'In',render:r=>num(r.tokens_in)},
      {key:'tokens_out',label:'Out',render:r=>num(r.tokens_out)},
      {key:'status',label:'Status',render:r=>`<span class="tag ${r.status==='ok'?'t-ok':'t-err'}">${esc(r.status)}</span>`},
    ],D.ledger.slice(0,60),{emptyText:'No inference requests have been made.'}));
    main.appendChild(l);
  };

  S.history=()=>{
    const c=el('div','card'); c.appendChild(el('h2',null,'Historical changes'));
    c.appendChild(el('div','small muted','Every tracked field change is appended here. Nothing is overwritten, so identity and availability history survive renames.'));
    main.appendChild(c);
    const w=el('div','card');
    w.appendChild(table([
      {key:'changed_at',label:'When',render:r=>esc((r.changed_at||'').slice(0,16).replace('T',' '))},
      {key:'model_id',label:'Model',render:r=>esc(D.modelName[r.model_id]||r.model_id)},
      {key:'field',label:'Field'},
      {key:'old_value',label:'From',render:r=>esc(r.old_value)},
      {key:'new_value',label:'To',render:r=>esc(r.new_value)},
    ],D.history.slice(0,300),{emptyText:'No changes recorded yet.'}));
    main.appendChild(w);
    const s=el('div','card'); s.appendChild(el('h2',null,'Scan runs'));
    s.appendChild(table([
      {key:'source_id',label:'Source'},
      {key:'finished_at',label:'Finished',render:r=>esc((r.finished_at||'').slice(0,16).replace('T',' '))},
      {key:'status',label:'Status',render:r=>`<span class="tag ${r.status==='ok'?'t-ok':'t-err'}">${esc(r.status)}</span>`},
      {key:'items_found',label:'Items'},
      {key:'items_new',label:'New'},
      {key:'note',label:'Note',render:r=>esc((r.note||'').slice(0,60))},
    ],D.scans.slice(0,40)));
    main.appendChild(s);
  };

  S.settings=()=>{
    const c=el('div','card'); c.appendChild(el('h2',null,'Ranking weights'));
    c.appendChild(el('div','small muted','Default general-purpose weighting. Change them with the weights command.'));
    Object.entries(D.rankings.weights).forEach(([k,v])=>{
      c.appendChild(el('div','rank',`<span>${esc(k.replace(/_/g,' '))}</span><b>${(v*100).toFixed(0)}%</b>`));
    });
    main.appendChild(c);

    const p=el('div','card'); p.appendChild(el('h2',null,'FREE_ONLY protections'));
    ['No paid API, subscription or hosting is used anywhere in this project.',
     'Every inference is gated: deployment must be recorded free with price 0/0, and the guard is re-checked immediately before traffic.',
     'Runs are capped by request and token budgets, and by 50% of the provider\u2019s published daily free quota.',
     'Benchmarks never run automatically or on a schedule; they require an explicit authorization flag.',
     'Discovery performs no inference at all.'
    ].forEach(t=>p.appendChild(el('div','small',`<div style="padding:5px 0;border-bottom:1px solid var(--line)">&#10003; ${esc(t)}</div>`)));
    main.appendChild(p);

    const src=el('div','card'); src.appendChild(el('h2',null,'Sources'));
    src.appendChild(table([
      {key:'name',label:'Source',render:r=>`<a href="${esc(r.url)}" target="_blank" rel="noopener">${esc(r.name)}</a>`},
      {key:'category',label:'Kind'},
      {key:'status',label:'State',render:r=>`<span class="tag ${r.status==='ok'?'t-ok':(r.status==='error'?'t-err':'t-PROBABLE')}">${esc(r.status)}</span>`},
      {key:'items_seen',label:'Items'},
      {key:'last_success',label:'Last ok',render:r=>esc((r.last_success||'').slice(0,16).replace('T',' '))},
      {key:'adapter',label:'Adapter',render:r=>r.adapter?`<code>${esc(r.adapter)}</code>`:'&mdash;'},
      {key:'limitations',label:'Limitations',render:r=>`<span class="small muted">${esc(r.limitations)}</span>`},
    ],D.sources));
    main.appendChild(src);
  };

  S.export=()=>{
    const c=el('div','card'); c.appendChild(el('h2',null,'Data export'));
    c.appendChild(el('div','small muted','The committed JSON in data/export/ is the durable source of truth and restores the database exactly.'));
    const blob='data:application/json;charset=utf-8,'+encodeURIComponent(JSON.stringify(D));
    const a=el('div',null,`<a href="${blob}" download="stealth-llm-hub-${new Date().toISOString().slice(0,10)}.json"
      style="display:block;background:var(--accent);color:#06231f;text-align:center;padding:12px;
      border-radius:9px;font-weight:700;text-decoration:none">Download full dataset (JSON)</a>`);
    c.appendChild(a);
    main.appendChild(c);
    const cmd=el('div','card'); cmd.appendChild(el('h2',null,'Commands'));
    cmd.appendChild(el('pre',null,esc(
`# A: refresh research data (no inference at all)
python -m sleuth discover && python -m sleuth site

# B: benchmark highest-priority models on verified free APIs
python -m sleuth bench next --level l1 --authorize

# restore / backup
python -m sleuth import
python -m sleuth export
python -m sleuth backup`)));
    main.appendChild(cmd);
    const cnt=el('div','card'); cnt.appendChild(el('h2',null,'Record counts'));
    const g=el('div','kpis');
    Object.entries(D.counts).forEach(([k,v])=>{g.appendChild(el('div','kpi',`<b>${esc(v)}</b><span>${esc(k)}</span>`));});
    cnt.appendChild(g); main.appendChild(cnt);
  };

  if(S[tab]) S[tab](); else S.overview();
  [...$('#nav').children].forEach(b=>b.classList.toggle('on', b.dataset.t===tab));
  if(sortState.k){/* sorting handled per-render below */}
}

/* ------------------------------------------------------------- filtering */
let F={};
function inputs(id, defs){
  const row=el('div','row');
  const q=el('input'); q.type='search'; q.placeholder='Filter\u2026'; q.id=id;
  q.value=F[id]||''; q.oninput=()=>{F[id]=q.value; render();};
  const wrap=el('div'); wrap.appendChild(q); row.appendChild(wrap);
  defs.forEach(([key,label,opts])=>{
    const s=el('select'); s.id=id+'-'+key;
    s.appendChild(el('option',null,'All '+label.toLowerCase()));
    (opts||[]).forEach(o=>{const op=el('option',null,esc(o)); op.value=o;
      if(F[id+'-'+key]===o) op.selected=true; s.appendChild(op);});
    s.onchange=()=>{F[id+'-'+key]=s.value; render();};
    const w2=el('div'); w2.appendChild(s); row.appendChild(w2);
  });
  return row;
}
function matchQ(q,obj){ return !q || JSON.stringify(obj).toLowerCase().includes(q.toLowerCase()); }
function filterModels(){
  const q=F['q-models']||'', st=F['q-models-status']||'', cf=F['q-models-conf']||'';
  return D.models.filter(m=>(!st||m.status===st)&&(!cf||m.identity_confidence===cf)&&matchQ(q,m))
    .sort((a,b)=>(a.advertised_name||'').localeCompare(b.advertised_name||''));
}
function filterDeps(){
  const q=F['q-dep']||'', pr=F['q-dep-provider']||'', fr=F['q-dep-free']||'';
  return D.deployments.filter(d=>
    (!pr||d.provider===pr)&&(!fr||(fr==='free'?d.free==1:d.free!==1))&&matchQ(q,d));
}

/* ---------------------------------------------------------------- boot */
$('#hdr-gen').textContent='updated '+D.generated_at.replace('T',' ').replace('Z',' UTC');
$('#hdr-counts').textContent=D.overview.models+' models \u00b7 '+D.overview.free_deployments+' free endpoints';
const nav=$('#nav');
TABS.forEach(([id,label])=>{const b=el('button',null,label);b.dataset.t=id;
  b.onclick=()=>{location.hash=id;render();window.scrollTo({top:0});};nav.appendChild(b);});
window.addEventListener('hashchange',render);
render();
</script></body></html>
"""


def build_payload(conn: sqlite3.Connection) -> dict:
    # Deployment rows carry `raw_json` (the upstream payload, kept for provenance).
    # It is excluded here: it dominates the page weight and a phone does not need it.
    models = db.rows(conn, "SELECT * FROM models ORDER BY first_seen DESC")
    deps = db.rows(conn, """SELECT id, model_id, provider, provider_model_id, endpoint,
        availability, free, requires_card, daily_quota, rpm_limit, tpm_limit, context_limit,
        output_limit, supports_tools, supports_streaming, exposes_usage, privacy,
        price_in_per_mtok, price_out_per_mtok, free_evidence, source_id, first_seen,
        last_seen, last_verified FROM deployments ORDER BY provider, provider_model_id""")
    queue = db.rows(conn, "SELECT * FROM queue ORDER BY priority DESC")
    evidence = db.rows(conn, "SELECT * FROM evidence ORDER BY observed_at DESC")
    hist = db.rows(conn, "SELECT * FROM model_history ORDER BY changed_at DESC LIMIT 400")
    scans = db.rows(conn, "SELECT * FROM scan_runs ORDER BY id DESC LIMIT 80")
    srcs = db.rows(conn, "SELECT * FROM sources ORDER BY category, name")
    results = db.rows(conn, """SELECT id, model_id, provider, suite_id, suite_version, level,
        prompt_id, dimension, score, max_score, grader, passed, output_excerpt, latency_ms,
        tokens_in, tokens_out, executed_at FROM bench_results
        ORDER BY executed_at DESC LIMIT 500""")
    ledger = db.rows(conn, "SELECT * FROM quota_ledger ORDER BY id DESC LIMIT 200")

    model_name = {m["id"]: (m.get("advertised_name") or m["id"]) for m in models}
    import json as _json

    hosts: dict[str, list[str]] = {}
    free_counts: dict[str, int] = {}
    for d in deps:
        if d["availability"] == "available":
            hosts.setdefault(d["model_id"], []).append(d["provider"])
            if d["free"] == 1:
                free_counts[d["model_id"]] = free_counts.get(d["model_id"], 0) + 1

    id_scores = {r["model_id"]: r for r in identity.recompute_all(conn)}
    stealth_ids = {m["id"] for m in models
                   if m.get("stealth_codename")}
    for e in evidence:
        if e["kind"] in ("CIRCUMSTANTIAL_TIMING",) and "anonymous" in (e["claim"] or "").lower():
            stealth_ids.add(e["model_id"])
    for m in models:
        if (m.get("identity_confidence") in ("UNKNOWN", "PROBABLE")
                and m.get("identity_score", 0) < 0.5
                and free_counts.get(m["id"])
                and not m.get("canonical_slug")):
            stealth_ids.add(m["id"])

    enriched_models = []
    for m in models:
        row = dict(m)
        row["stealth"] = m["id"] in stealth_ids
        row["hosts"] = sorted(set(hosts.get(m["id"], [])))
        row["free_deployments"] = free_counts.get(m["id"], 0)
        row["developer"] = m.get("confirmed_developer") or m.get("suspected_developer") or ""
        enriched_models.append(row)

    rk = rankings.build(conn)
    queue_ext = []
    for q in queue:
        row = dict(q)
        row["reasons"] = _json.loads(q.get("reasons") or "[]")
        row["priority"] = round(q.get("priority") or 0, 1)
        queue_ext.append(row)

    q_rep = freeguard.quota_report(conn)
    fr = frontier.comparisons(conn)

    unidentified = [m for m in enriched_models
                    if m["stealth"] and m["identity_confidence"] in ("UNKNOWN", "PROBABLE")]
    need_bench = [q for q in queue_ext if q["status"] in
                  ("NEEDS_BENCHMARK", "NEEDS_IDENTITY_RESEARCH")]
    benchmarked = [r for r in rk["models"] if r["benchmarked"]]
    free_deployments = sum(1 for d in deps if d["free"] == 1 and d["availability"] == "available")

    # --- actionable next steps, generated from the data ---------------------
    actions: list[dict] = []
    if unidentified:
        names = ", ".join(m["advertised_name"] or m["id"] for m in unidentified[:3])
        actions.append({"title": f"{len(unidentified)} stealth model(s) unidentified",
                        "detail": f"Needs identity research: {names}."})
    untested_free = [q for q in queue_ext if q["status"] == "NEEDS_BENCHMARK"
                     and any(d["model_id"] == q["model_id"] and d["free"] == 1 for d in deps)]
    if untested_free:
        actions.append({"title": f"{len(untested_free)} free model(s) never screened",
                        "detail": "Run: python -m sleuth bench next --level l1 --authorize"})
    broken = [s for s in srcs if s["status"] == "error"]
    if broken:
        actions.append({"title": f"{len(broken)} source(s) failing",
                        "detail": ", ".join(s["name"] for s in broken)})
    if not benchmarked:
        actions.append({"title": "No measured results yet",
                        "detail": "Discovery is free; screening needs one API key in an env var "
                                  "(e.g. OPENROUTER_API_KEY) and an explicit --authorize run."})
    if not fr:
        actions.append({"title": "No frontier baseline collected",
                        "detail": "Run: python -m sleuth frontier refresh"})
    actions.append({"title": "Refresh discovery",
                    "detail": "python -m sleuth discover && python -m sleuth site (zero inference)"})

    return {
        "generated_at": util.utcnow(),
        "soft_cap_fraction": config.DEFAULT_SOFT_CAP_FRACTION,
        "suite_version": __import__("sleuth.bench.suites", fromlist=["VERSION"]).VERSION,
        "counts": {
            "models": len(models), "deployments": len(deps), "evidence": len(evidence),
            "results": len(results), "queue": len(queue_ext), "sources": len(srcs),
            "history": len(hist), "frontier": sum(len(g["rows"]) for g in fr),
        },
        "overview": {
            "models": len(models),
            "free_deployments": free_deployments,
            "unidentified_stealth": len(unidentified),
            "need_benchmark": len(need_bench),
            "benchmarked": len(benchmarked),
            "sources_ok": sum(1 for s in srcs if s["status"] == "ok"),
            "sources_total": len([s for s in srcs if s.get("adapter")]),
            "requests_today": sum(r["requests_used_today"] for r in q_rep),
            "frontier_rows": sum(len(g["rows"]) for g in fr),
            "next_actions": actions,
            "new_stealth": sorted(
                [{"advertised_name": m["advertised_name"], "identity_confidence": m["identity_confidence"],
                  "provider_count": len(m["hosts"])} for m in unidentified],
                key=lambda x: -x["provider_count"])[:6],
        },
        "models": enriched_models,
        "modelName": model_name,
        "deployments": deps,
        "providers": sorted({d["provider"] for d in deps}),
        "statuses": sorted({m["status"] for m in models if m.get("status")}),
        "queue": queue_ext,
        "evidence": evidence,
        "identity": [{"model_id": k, "score": v["score"], "class": v["class"],
                      "n": v["n_evidence"]} for k, v in id_scores.items()],
        "history": hist,
        "scans": scans,
        "sources": srcs,
        "quota": q_rep,
        "ledger": ledger,
        "rankings": {"boards": rk["boards"], "weights": rk["weights"]},
        "frontier": fr,
        "results": results,
    }


def build_site(conn: sqlite3.Connection, out_dir: Path | None = None) -> dict:
    out = out_dir or config.SITE_DIR
    out.mkdir(parents=True, exist_ok=True)
    payload = build_payload(conn)
    blob = json.dumps(payload, separators=(",", ":"), ensure_ascii=False, default=str)
    (out / "data.json").write_text(json.dumps(payload, indent=1, default=str), encoding="utf-8")
    # A model named `</script>` would terminate the inline block early. `<` can
    # only appear inside JSON strings, so escaping it is always safe.
    blob = (blob.replace("<", "\\u003c")
                .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))
    html = TEMPLATE.replace("%%DATA%%", blob)
    (out / "index.html").write_text(html, encoding="utf-8")
    (out / ".nojekyll").write_text("", encoding="utf-8")
    return {"index": str(out / "index.html"), "data": str(out / "data.json"),
            "bytes": len(html), "counts": payload["counts"]}
