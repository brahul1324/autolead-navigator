"""The dashboard's styling and its only script. No external files are loaded.

The script shows, hides and exports what is already on the page. It calculates
no statistics and cannot contact anything.
"""

CSS = """
:root { color-scheme: dark;
  --page:#0a1020; --surface:#111a2e; --raised:#17223a; --line:#24324f; --ink:#eaf0fc;
  --muted:#9aabca; --accent:#4c9aff;
  --success:#22b455; --safety:#4c9aff; --uncertain:#fbb315; --incomplete:#f18a59;
  --error:#e5484d; }
* { box-sizing:border-box; }
[hidden] { display:none !important; }
body { margin:0; background:var(--page); color:var(--ink);
  font:14px/1.5 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; }
.wrap { max-width:1180px; margin:0 auto; padding:0 20px; }
a { color:var(--accent); }
a:focus-visible, button:focus-visible, input:focus-visible, select:focus-visible,
summary:focus-visible, .scroll:focus-visible {
  outline:2px solid var(--accent); outline-offset:2px; }
h1 { font-size:19px; margin:0; letter-spacing:.2px; }
h2 { font-size:15px; margin:0 0 4px; }
h3 { font-size:13px; margin:18px 0 8px; color:var(--muted); }
p { margin:4px 0; }
.muted { color:var(--muted); }

header { background:linear-gradient(180deg,#14213d,#0f1930); border-bottom:1px solid var(--line); }
header .wrap { display:flex; flex-wrap:wrap; align-items:center; gap:12px 20px;
  padding-top:16px; padding-bottom:16px; }
.brand { display:flex; align-items:center; gap:12px; margin-right:auto; }
.brand svg { width:38px; height:38px; flex:none; }
.brand p { margin:0; color:var(--muted); font-size:12.5px; }
.chip { display:inline-block; border:1px solid var(--line); border-radius:999px;
  padding:4px 12px; font-size:12px; background:var(--raised); }
.chip strong { color:var(--uncertain); }
.button { display:inline-block; font:inherit; font-weight:600; font-size:13px; cursor:pointer;
  border:1px solid var(--line); border-radius:8px; padding:7px 14px; background:var(--raised);
  color:var(--ink); text-decoration:none; }
.button:hover { border-color:var(--accent); }

main.wrap { padding-top:16px; padding-bottom:40px; }
.notice { background:var(--surface); border:1px solid var(--line);
  border-left:3px solid var(--accent); border-radius:8px; padding:9px 14px; }
.warn { border-left-color:var(--uncertain); margin-top:8px; }
.toolbar { display:flex; flex-wrap:wrap; align-items:flex-end; gap:10px 14px; margin:14px 0; }
label { display:flex; flex-direction:column; gap:3px; font-size:12px; color:var(--muted); }
select, input[type="search"] { font:inherit; color:var(--ink); background:var(--surface);
  border:1px solid var(--line); border-radius:8px; padding:7px 10px; min-width:170px; }

.kpis { display:grid; grid-template-columns:repeat(auto-fit, minmax(150px, 1fr)); gap:10px; }
.tile { background:var(--surface); border:1px solid var(--line); border-radius:10px;
  padding:11px 14px; }
.tile b { display:block; font-size:24px; font-weight:650; line-height:1.25; }
.tile span { color:var(--muted); font-size:12px; }
.kpis .tile { border-top:3px solid var(--line); }
.kpis .success { border-top-color:var(--success); }
.kpis .safety_stop { border-top-color:var(--safety); }
.kpis .uncertain { border-top-color:var(--uncertain); }
.kpis .not_completed { border-top-color:var(--incomplete); }
.kpis .error { border-top-color:var(--error); }

.panel { background:var(--surface); border:1px solid var(--line); border-radius:12px;
  padding:14px 16px; margin-top:12px; min-width:0; }
.panel .tiles { display:grid; grid-template-columns:repeat(auto-fit, minmax(130px, 1fr));
  gap:8px; margin-top:8px; }
.panel .tile { background:var(--raised); }
.panel .tile b { font-size:19px; }
.grid { display:grid; grid-template-columns:repeat(auto-fit, minmax(min(100%, 380px), 1fr));
  gap:0 12px; }

.donut { display:flex; flex-wrap:wrap; align-items:center; justify-content:center; gap:18px;
  margin-top:10px; }
.donut svg { width:160px; height:160px; flex:none; }
.donut text { fill:var(--ink); font-weight:650; }
.legend { list-style:none; padding:0; margin:0; flex:1; min-width:210px; }
.legend li { display:flex; align-items:center; gap:8px; padding:4px 0;
  border-bottom:1px solid var(--line); }
.legend li b { margin-left:auto; font-variant-numeric:tabular-nums; }
.key { width:10px; height:10px; border-radius:3px; flex:none; }
.key.success, .col.success { background:var(--success); }
.key.safety_stop, .col.safety_stop { background:var(--safety); }
.key.uncertain, .col.uncertain { background:var(--uncertain); }
.key.not_completed, .col.not_completed { background:var(--incomplete); }
.key.error, .col.error { background:var(--error); }

.hbar { display:grid; grid-template-columns:minmax(0, 190px) 1fr auto; align-items:center;
  gap:10px; padding:4px 0; font-size:12.5px; }
.hbar > span:first-child { overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.track { background:var(--raised); border-radius:4px; height:8px; }
.fill { height:8px; border-radius:4px; background:var(--accent); min-width:2px; }
.hbar > b { font-variant-numeric:tabular-nums; font-weight:600; }

.columns { display:flex; align-items:flex-end; gap:2px; height:130px; margin-top:12px;
  border-bottom:1px solid var(--line); }
.col { flex:1; border-radius:4px 4px 0 0; min-height:3px; }
.axis { display:flex; justify-content:space-between; font-size:11.5px; color:var(--muted); }

.scroll { overflow-x:auto; }
table { width:100%; border-collapse:collapse; font-variant-numeric:tabular-nums;
  font-size:13px; }
th, td { text-align:left; padding:6px 8px; border-bottom:1px solid var(--line);
  vertical-align:top; }
th { color:var(--muted); font-weight:600; font-size:12px; }
td { overflow-wrap:break-word; }

.badge { display:inline-flex; align-items:center; gap:6px; white-space:nowrap; font-size:12px;
  font-weight:600; }
.dot { width:18px; height:18px; border-radius:50%; display:inline-flex; align-items:center;
  justify-content:center; font-size:11px; color:#07101f; flex:none; }
.dot.success { background:var(--success); }
.dot.safety_stop { background:var(--safety); }
.dot.uncertain { background:var(--uncertain); }
.dot.not_completed { background:var(--incomplete); }
.dot.error { background:var(--error); }

.history-head { display:flex; flex-wrap:wrap; align-items:flex-end; gap:10px 14px;
  margin:22px 0 8px; }
.history-head > div { margin-right:auto; }
input[type="search"] { width:260px; max-width:100%; }
.run { background:var(--surface); border:1px solid var(--line); border-radius:10px;
  margin-top:6px; }
.run[open] { border-color:#3a5283; }
.run summary { cursor:pointer; list-style:none; display:grid; align-items:center;
  grid-template-columns:220px minmax(0, 1fr) 130px 60px 165px 14px; gap:4px 12px;
  padding:10px 14px; }
.run summary::-webkit-details-marker { display:none; }
.run summary::after { content:"\\25B8"; color:var(--muted); }
.run[open] summary::after { content:"\\25BE"; }
.run summary > span { min-width:0; overflow-wrap:anywhere; }
.run .body { padding:4px 14px 14px; border-top:1px solid var(--line); }
@media (max-width:860px) {
  .run summary { grid-template-columns:1fr auto 14px; }
  .run summary .badge { grid-column:1 / 3; }
  .run summary::after { grid-column:3; grid-row:1; }
  .run summary .title { grid-column:1 / 4; }
  .run summary .when { grid-column:1 / 4; }
}
.explain { background:var(--raised); border-radius:8px; border-left:3px solid var(--line);
  padding:9px 12px; margin-top:10px; }
.explain.safety_stop { border-left-color:var(--safety); }
.explain.uncertain { border-left-color:var(--uncertain); }
.explain.not_completed { border-left-color:var(--incomplete); }
.explain.error { border-left-color:var(--error); }
dl { display:grid; grid-template-columns:minmax(0, 210px) minmax(0, 1fr); gap:0; margin:10px 0 0; }
dt, dd { margin:0; padding:5px 0; border-bottom:1px solid var(--line); overflow-wrap:anywhere; }
dt { color:var(--muted); padding-right:10px; }
.timeline { list-style:none; margin:0; padding:0 0 0 6px; }
.timeline li { position:relative; display:flex; flex-wrap:wrap; gap:2px 10px;
  padding:4px 0 4px 20px; border-left:2px solid var(--line); }
.timeline li::before { content:""; position:absolute; left:-6px; top:10px; width:10px;
  height:10px; border-radius:50%; background:var(--success); }
.timeline li.stopped::before { background:var(--uncertain); }
.timeline li.failed::before { background:var(--error); }
.timeline .time { margin-left:auto; color:var(--muted); font-variant-numeric:tabular-nums; }
footer { color:var(--muted); font-size:12px; margin-top:24px; }

@media (max-width:560px) {
  .wrap { padding:0 12px; }
  .toolbar label, .history-head label { flex:1 1 140px; }
  select, input[type="search"] { width:100%; min-width:0; }
  .kpis { grid-template-columns:1fr 1fr; }
  .hbar { grid-template-columns:minmax(0, 120px) 1fr auto; }
  table { font-size:11.5px; }
  th { font-size:11px; }
  th, td { padding:5px 3px; }
  .panel { padding:12px 10px; }
  dl { grid-template-columns:1fr; }
  dt { border-bottom:0; padding-bottom:0; }
}
"""

SCRIPT = r"""
const byId = id => document.getElementById(id);
const env = byId('env'), mode = byId('mode'), result = byId('result'), search = byId('search');
const runs = Array.from(document.querySelectorAll('.run'));

function apply() {
  document.querySelectorAll('.view').forEach(el => {
    el.hidden = !(el.dataset.env === env.value && el.dataset.mode === mode.value);
  });
  const words = search.value.toLowerCase().split(/\s+/).filter(Boolean);
  let shown = 0, total = 0;
  runs.forEach(el => {
    const inView = el.dataset.env === env.value &&
      (mode.value === 'all' || el.dataset.mode === mode.value);
    if (inView) total += 1;
    el.hidden = !(inView &&
      (result.value === 'all' || el.dataset.group === result.value) &&
      words.every(word => el.dataset.search.includes(word)));
    if (!el.hidden) shown += 1;
  });
  byId('shown').textContent = shown;
  byId('total').textContent = total;
  byId('empty').hidden = shown > 0;
  byId('export').disabled = shown === 0;
}

// Rows were made spreadsheet-safe when the page was built; they are only joined here.
byId('export').addEventListener('click', () => {
  const rows = runs.filter(el => !el.hidden).map(el => el.dataset.csv);
  const text = '﻿' + [byId('export').dataset.header, ...rows].join('\r\n') + '\r\n';
  const url = URL.createObjectURL(new Blob([text], {type: 'text/csv'}));
  const link = document.createElement('a');
  link.href = url;
  link.download = 'executions-shown.csv';
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
});

[env, mode, result].forEach(el => el.addEventListener('change', apply));
search.addEventListener('input', apply);
apply();
"""
