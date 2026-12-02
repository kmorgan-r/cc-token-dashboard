"""Local browser dashboard for per-PR / per-session Claude Code token usage.

Usage:
  python scripts/dashboard.py              # serves on http://127.0.0.1:18765 and opens browser
  python scripts/dashboard.py --port 9000
  python scripts/dashboard.py --no-open

Data sources (merged by ccusage.build_report): transcripts under ~/.claude/projects (live,
including running sessions), ~/.claude/session-log.csv (PR numbers) and, when configured,
Supabase (cloud sessions). Every request re-reads all of them, so Refresh is always live.
Chart.js is vendored locally and served from /vendor/chart.js — no third-party requests.
Plan cost is client-side (a number input persisted to localStorage); the server is stateless.
"""
import argparse
import json
import pathlib
import sys
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import ccusage
import quality_data

VENDOR_CHART_JS = pathlib.Path(__file__).resolve().parent.parent / "vendor" / "chart.umd.min.js"

HTML = r"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<title>Claude Code Token Dashboard</title>
<script src="/vendor/chart.js"></script>
<style>
  * { box-sizing: border-box; }
  body { font: 14px/1.4 -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; margin: 0; background: #0d1117; color: #e6edf3; }
  header { padding: 20px 24px; border-bottom: 1px solid #30363d; }
  header h1 { margin: 0; font-size: 20px; font-weight: 600; }
  header .sub { color: #7d8590; font-size: 13px; margin-top: 4px; }
  header code { background: #161b22; padding: 1px 6px; border-radius: 4px; font-size: 12px; }
  .controls { padding: 14px 24px; display: flex; gap: 12px; align-items: center; border-bottom: 1px solid #30363d; flex-wrap: wrap; }
  .controls label { font-size: 13px; color: #7d8590; }
  .controls select, .controls input { background: #161b22; color: #e6edf3; border: 1px solid #30363d; border-radius: 6px; padding: 6px 10px; font-size: 13px; font-family: inherit; }
  .controls input[type=number] { width: 80px; }
  .controls button { background: #238636; color: white; border: 0; border-radius: 6px; padding: 7px 14px; font-size: 13px; cursor: pointer; font-weight: 500; }
  .controls button:hover { background: #2ea043; }
  .controls button:disabled { opacity: 0.6; cursor: wait; }
  .stats { display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 12px; padding: 20px 24px 8px; }
  .stat { background: #161b22; border: 1px solid #30363d; border-radius: 8px; padding: 14px 16px; }
  .stat .label { color: #7d8590; font-size: 11px; text-transform: uppercase; letter-spacing: 0.06em; }
  .stat .value { font-size: 22px; font-weight: 600; margin-top: 4px; font-variant-numeric: tabular-nums; }
  .chart-wrap { padding: 8px 24px 8px; }
  .chart-wrap .box { background: #161b22; border: 1px solid #30363d; border-radius: 8px; padding: 16px; }
  .chart-wrap canvas { max-height: 300px; }
  section { padding: 12px 24px 24px; }
  section h2 { font-size: 14px; font-weight: 600; color: #e6edf3; margin: 0 0 10px; text-transform: uppercase; letter-spacing: 0.05em; }
  table { width: 100%; border-collapse: collapse; background: #161b22; border: 1px solid #30363d; border-radius: 8px; overflow: hidden; }
  th { text-align: left; padding: 10px 12px; background: #0d1117; color: #7d8590; font-weight: 500; font-size: 11px; text-transform: uppercase; letter-spacing: 0.05em; border-bottom: 1px solid #30363d; }
  td { padding: 9px 12px; border-bottom: 1px solid #21262d; font-variant-numeric: tabular-nums; }
  tr:last-child td { border-bottom: none; }
  tr:hover td { background: #1c2128; }
  td.num, th.num { text-align: right; }
  .muted { color: #7d8590; }
  code { font: 12px/1 'SF Mono', Consolas, monospace; color: #d2a8ff; }
  .pill { display: inline-block; background: #1f6feb22; color: #58a6ff; padding: 1px 8px; border-radius: 10px; font-size: 12px; }
  #status { margin-left: auto; font-size: 12px; }
  #qStatus { margin: 0 0 10px; color: #d29922; font-size: 13px; }
  .q-box { background: #161b22; border: 1px solid #30363d; border-radius: 8px; padding: 16px; margin-bottom: 12px; }
  .q-box h3 { margin: 0 0 8px; font-size: 13px; font-weight: 600; }
  .q-box pre { background: #0d1117; border: 1px solid #21262d; border-radius: 6px; padding: 10px; margin: 8px 0; overflow-x: auto; font: 12px/1.4 'SF Mono', Consolas, monospace; white-space: pre-wrap; }
  .q-box button { background: #21262d; color: #e6edf3; border: 1px solid #30363d; border-radius: 6px; padding: 4px 10px; font-size: 12px; cursor: pointer; }
  .q-box a, td a { color: #58a6ff; }
</style>
</head>
<body>
<header>
  <h1>Claude Code Token Dashboard</h1>
  <div class="sub">Per-PR / per-session attribution from transcripts in <code>~/.claude/projects</code>, PR numbers from <code>~/.claude/session-log.csv</code>, cloud sessions from Supabase &middot; refreshes re-parse live</div>
</header>
<div class="controls">
  <label>Group by</label>
  <select id="by">
    <option value="pr">PR</option>
    <option value="branch">Branch</option>
    <option value="repo" selected>Repo</option>
  </select>
  <label>Billing period</label>
  <select id="period">
    <option value="">— all / custom —</option>
  </select>
  <label>Since</label>
  <input id="since" type="date">
  <label>Until</label>
  <input id="until" type="date">
  <label>Plan $</label>
  <input id="planCost" type="number" min="0" step="1" value="200">
  <button id="refresh">Refresh</button>
  <span id="status" class="muted"></span>
</div>
<div class="stats" id="stats"></div>
<div class="chart-wrap"><div class="box"><canvas id="chart"></canvas></div></div>
<section>
  <h2>Groups</h2>
  <table id="groupsTable">
    <thead><tr><th>Group</th><th class="num">Sessions</th><th class="num">Turns</th><th class="num">Input</th><th class="num">Output</th><th class="num">Cache Read</th><th class="num">Total</th><th class="num">%</th><th class="num">$</th></tr></thead>
    <tbody></tbody>
  </table>
</section>
<section>
  <h2>Top Sessions (by total tokens)</h2>
  <table id="sessionsTable">
    <thead><tr><th>Session</th><th>Source</th><th>Directory</th><th>Repo</th><th>Branch</th><th>PR</th><th>Date (UTC)</th><th class="num">Turns</th><th class="num">Input</th><th class="num">Cache Read</th><th class="num">Total</th><th class="num">Eff.</th><th class="num">Hidden</th></tr></thead>
    <tbody></tbody>
  </table>
</section>
<section id="quality" hidden>
  <h2>Quality</h2>
  <div id="qStatus" hidden></div>
  <div id="qBody">
    <div class="q-box"><canvas id="qualityChart" style="max-height:300px"></canvas></div>
    <div class="q-box"><h3>Recurring patterns</h3>
      <table id="patternsTable">
        <thead><tr><th>Pattern</th><th>Target</th><th class="num">Last 4 wk</th><th>Status</th><th class="num">Before</th><th class="num">After</th></tr></thead>
        <tbody></tbody>
      </table>
    </div>
    <div class="q-box"><h3>Open proposals</h3><div id="proposals"></div></div>
    <div class="q-box"><h3>Weekly note</h3><pre id="note" style="white-space:pre-wrap"></pre></div>
  </div>
</section>

<script>
let chart, qChart, Q = null, loadSeq = 0;

// Cloud rows come from Supabase, where anyone holding the publishable key can insert: escape everything.
function esc(v) {
  return String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}
function fmtN(n) { return (n || 0).toLocaleString(); }
function fmtTokens(n) {
  n = n || 0;
  if (n >= 1e9) return (n / 1e9).toFixed(2) + 'B';
  if (n >= 1e6) return (n / 1e6).toFixed(1) + 'M';
  if (n >= 1e3) return (n / 1e3).toFixed(1) + 'k';
  return String(n);
}
function cwdName(p) {
  if (!p) return '-';
  const parts = p.split(/[\\/]/).filter(Boolean);
  return parts[parts.length - 1] || p;
}

const planCostInput = document.getElementById('planCost');
let PLAN_COST = parseFloat(localStorage.getItem('ccPlanCost'));
if (!PLAN_COST || isNaN(PLAN_COST)) PLAN_COST = 200;
planCostInput.value = PLAN_COST;
planCostInput.addEventListener('change', () => {
  const v = parseFloat(planCostInput.value);
  PLAN_COST = isNaN(v) ? 0 : v;
  localStorage.setItem('ccPlanCost', String(PLAN_COST));
  load();
});

const MONTHS = ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];
function iso(d){ return `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')}`; }

// Billing cycle = 2nd of a month through the 1st of the next month.
// Current (open-ended) period starts on the most recent 2nd <= today.
function billingPeriods() {
  const now = new Date();
  let curStart = new Date(now.getFullYear(), now.getMonth(), 2);
  if (now.getDate() < 2) curStart = new Date(now.getFullYear(), now.getMonth()-1, 2);
  const out = [];
  const curYear = now.getFullYear();
  for (let i = 0; i < 12; i++) {
    const s = new Date(curStart.getFullYear(), curStart.getMonth()-i, 2);
    if (i === 0) {
      out.push({since: iso(s), until: '', label: 'This month', range: `${MONTHS[s.getMonth()]} 2 – present`});
    } else {
      const prevStart = new Date(curStart.getFullYear(), curStart.getMonth()-(i-1), 2);
      const e = new Date(prevStart.getFullYear(), prevStart.getMonth(), prevStart.getDate()-1);
      const yr = (s.getFullYear() !== curYear) ? ` ${s.getFullYear()}` : '';
      out.push({since: iso(s), until: iso(e), label: MONTHS[s.getMonth()] + yr,
                range: `${MONTHS[s.getMonth()]} 2 – ${MONTHS[e.getMonth()]} ${e.getDate()}`});
    }
  }
  return out;
}

function fillPeriods() {
  const sel = document.getElementById('period');
  const periods = billingPeriods();
  periods.forEach(p => {
    const o = document.createElement('option');
    o.value = `${p.since}|${p.until}`;
    o.textContent = p.label;
    o.title = p.range;
    sel.appendChild(o);
  });
  // Default to "This month" (the first billing period) and sync since/until.
  const def = periods[0];
  if (def) {
    sel.value = `${def.since}|${def.until}`;
    document.getElementById('since').value = def.since;
    document.getElementById('until').value = def.until;
  }
}

async function load() {
  const by = document.getElementById('by').value;
  const since = document.getElementById('since').value;
  const until = document.getElementById('until').value;
  const status = document.getElementById('status');
  const btn = document.getElementById('refresh');
  btn.disabled = true;
  status.textContent = 'Loading...';
  const params = new URLSearchParams({ by });
  if (since) params.set('since', since);
  if (until) params.set('until', until);
  const seq = ++loadSeq;
  const qPromise = loadQuality();
  let d;
  try {
    const r = await fetch('/api/report?' + params.toString());
    if (!r.ok) {
      const err = await r.json().catch(() => ({}));
      throw new Error(err.error || ('HTTP ' + r.status));
    }
    d = await r.json();
  } catch (e) {
    status.textContent = 'Error: ' + e.message;
    btn.disabled = false;
    return;
  }
  // Tokens render now; Eff./Hidden fill in when quality arrives (unless a newer load started).
  qPromise.then(q => { Q = q; if (seq === loadSeq) renderSessions(d); });
  const rangeLabel = (d.since || d.until)
    ? `${d.since || 'start'} → ${d.until || 'now'}`
    : 'all time';
  status.textContent = `${d.sessions.length} sessions, ${d.groups.length} groups · ${rangeLabel} · ${new Date().toLocaleTimeString()}`
    + (d.cloud_error ? ` · ⚠ ${d.cloud_error}` : '');
  btn.disabled = false;

  const total = d.totals;
  document.getElementById('stats').innerHTML = `
    <div class="stat"><div class="label">Total tokens</div><div class="value">${fmtTokens(total.total)}</div></div>
    <div class="stat"><div class="label">Input</div><div class="value">${fmtTokens(total.input)}</div></div>
    <div class="stat"><div class="label">Output</div><div class="value">${fmtTokens(total.output)}</div></div>
    <div class="stat"><div class="label">Cache reads</div><div class="value">${fmtTokens(total.cache_read)}</div></div>
    <div class="stat"><div class="label">Sessions</div><div class="value">${fmtN(d.sessions.length)}</div></div>
    <div class="stat"><div class="label">Turns</div><div class="value">${fmtN(total.turns)}</div></div>
  `;

  const grand = d.totals.total || 0;
  const top = d.groups.slice(0, 10);
  const topSum = top.reduce((a, g) => a + g.total, 0);
  const other = Math.max(0, grand - topSum);
  const pieData = top.map(g => g.total);
  const pieLabels = top.map(g => g.key.length > 40 ? g.key.slice(0, 38) + '...' : g.key);
  if (other > 0 && top.length > 0) { pieData.push(other); pieLabels.push('Other'); }
  const PIE_COLORS = ['#58a6ff','#f78166','#3fb950','#d2a8ff','#ffa657','#f778ba','#79c0ff','#7ee787','#ff9e64','#a371f7','#484f58'];
  const pctOf = v => grand > 0 ? (v / grand) * 100 : 0;
  const dollarOf = v => (pctOf(v) / 100 * PLAN_COST);
  const fmtMoney = n => '$' + (n || 0).toFixed(2);

  if (chart) chart.destroy();
  chart = new Chart(document.getElementById('chart'), {
    type: 'pie',
    data: {
      labels: pieLabels,
      datasets: [{
        label: 'Token share',
        data: pieData,
        backgroundColor: pieLabels.map((_, i) => PIE_COLORS[i % PIE_COLORS.length]),
        borderColor: '#0d1117',
        borderWidth: 2
      }]
    },
    options: {
      responsive: true,
      plugins: {
        legend: { position: 'right', labels: { color: '#e6edf3', boxWidth: 14, font: { size: 11 } } },
        title: { display: true, text: `Top ${top.length} by token share — grouped by ${d.by} (of $${PLAN_COST})`, color: '#e6edf3' },
        tooltip: { callbacks: {
          label: c => {
            const v = c.parsed;
            const p = pctOf(v).toFixed(1);
            return ` ${fmtTokens(v)} tokens · ${p}% · ${fmtMoney(dollarOf(v))}`;
          }
        } }
      }
    }
  });

  document.querySelector('#groupsTable tbody').innerHTML = d.groups.map(g => `
    <tr>
      <td>${esc(g.key)}</td>
      <td class="num">${fmtN(g.n_sessions)}</td>
      <td class="num">${fmtN(g.turns)}</td>
      <td class="num">${fmtTokens(g.input)}</td>
      <td class="num">${fmtTokens(g.output)}</td>
      <td class="num">${fmtTokens(g.cache_read)}</td>
      <td class="num"><b>${fmtTokens(g.total)}</b></td>
      <td class="num">${pctOf(g.total).toFixed(1)}%</td>
      <td class="num">${fmtMoney(dollarOf(g.total))}</td>
    </tr>
  `).join('');

  renderSessions(d);
}

function renderSessions(d) {
  const top50 = [...d.sessions].sort((a, b) => b.total - a.total).slice(0, 50);
  document.querySelector('#sessionsTable tbody').innerHTML = top50.map(s => `
    <tr>
      <td><code>${esc(s.session_id.slice(0, 8))}</code></td>
      <td>${esc(s.source)}</td>
      <td title="${esc(s.cwd)}">${esc(cwdName(s.cwd))}</td>
      <td>${s.repo ? '<a href="https://github.com/' + esc(s.repo) + '" target="_blank" rel="noopener">' + esc(s.repo) + '</a>' : '<span class="muted">-</span>'}</td>
      <td>${esc(s.branch || '-')}</td>
      <td>${s.pr_number ? '<span class="pill">#' + esc(s.pr_number) + '</span>' : '<span class="muted">-</span>'}</td>
      <td class="muted">${esc((s.timestamp_utc || '').slice(0, 10))}</td>
      <td class="num">${fmtN(s.turns)}</td>
      <td class="num">${fmtTokens(s.input)}</td>
      <td class="num">${fmtTokens(s.cache_read)}</td>
      <td class="num"><b>${fmtTokens(s.total)}</b></td>
      ${gradeCells(s)}
    </tr>
  `).join('');
}

function r2(v) { const n = Number(v); return v == null || isNaN(n) ? '-' : String(Math.round(n * 100) / 100); }
function gradeCells(s) {
  const g = Q && Q.grades && (Q.grades[s.session_id] || (s.remote_session_id && Q.grades[s.remote_session_id]));
  if (!g) return '<td class="num muted">-</td><td class="num muted">-</td>';
  const e = Number(g.efficiency);
  return `<td class="num">${g.efficiency == null || isNaN(e) ? '-' : esc(e.toFixed(1))}</td><td class="num">${esc(g.hidden_workarounds ?? '-')}</td>`;
}

// Quality never blocks the token view: any failure becomes a warning in the Quality section.
async function loadQuality() {
  const sec = document.getElementById('quality');
  let q = null, msg = null;
  try {
    const r = await fetch('/api/quality');
    q = await r.json();
    if (q.error) msg = q.error;
  } catch (e) {
    msg = 'quality data unavailable: ' + e.message;
  }
  try {
    renderQuality(q, msg);
  } catch (e) {
    msg = 'quality render failed: ' + e.message;
    q = null;
    sec.hidden = false;
    document.getElementById('qBody').hidden = true;
    const st = document.getElementById('qStatus');
    st.hidden = false;
    st.textContent = msg;
  }
  return q && !q.error && q.configured ? q : null;
}

function renderQuality(q, msg) {
  const sec = document.getElementById('quality');
  const st = document.getElementById('qStatus');
  const body = document.getElementById('qBody');
  if (qChart) { qChart.destroy(); qChart = null; }
  if (q && !q.error && !q.configured) { sec.hidden = true; return; }
  sec.hidden = false;
  st.hidden = !msg;
  st.textContent = msg ? '⚠ ' + msg : '';
  body.hidden = !!msg || !q;
  if (body.hidden) return;

  const weekly = q.weekly || [];
  const labels = weekly.map(w => String(w.week));
  const line = (label, key, color, axis) => ({ label, data: weekly.map(w => w[key] == null ? null : Number(w[key])),
    borderColor: color, backgroundColor: color, yAxisID: axis, tension: 0.2 });
  const markers = (q.applied || []).map(a => ({ week: String(a.week), title: String(a.title ?? '') }));
  const markerPlugin = { id: 'appliedMarkers', afterDraw(c) {
    const x = c.scales.x, ctx = c.ctx;
    ctx.save(); ctx.setLineDash([5, 4]); ctx.strokeStyle = '#d29922'; ctx.fillStyle = '#d29922'; ctx.font = '11px sans-serif';
    markers.forEach(m => {
      const i = labels.indexOf(m.week);
      if (i < 0) return;
      const px = x.getPixelForValue(i);
      ctx.beginPath(); ctx.moveTo(px, c.chartArea.top); ctx.lineTo(px, c.chartArea.bottom); ctx.stroke();
      const left = px > c.chartArea.right - 70;
      ctx.textAlign = left ? 'right' : 'left';
      ctx.fillText('fix applied', px + (left ? -4 : 4), c.chartArea.top + 10);
    });
    ctx.restore();
  } };
  const tick = { color: '#7d8590' }, grid = { color: '#21262d' };
  qChart = new Chart(document.getElementById('qualityChart'), {
    type: 'line',
    data: { labels, datasets: [
      line('Efficiency', 'mean_efficiency', '#58a6ff', 'y'),
      line('Pass rate', 'pass_rate', '#3fb950', 'y'),
      line('Hidden / session', 'hidden_per_session', '#f78166', 'y'),
      line('Corrections / session', 'corrections_per_session', '#d2a8ff', 'y'),
      line('Tokens / session', 'tokens_per_session', '#ffa657', 'y1'),
    ] },
    options: {
      responsive: true,
      scales: {
        x: { ticks: tick, grid },
        y: { min: 0, suggestedMax: 1, ticks: tick, grid },
        y1: { position: 'right', ticks: { ...tick, callback: v => fmtTokens(v) }, grid: { drawOnChartArea: false } },
      },
      plugins: {
        legend: { labels: { color: '#e6edf3', boxWidth: 14, font: { size: 11 } } },
        title: { display: true, text: 'Weekly quality trend', color: '#e6edf3' },
        tooltip: { callbacks: {
          label: c => ` ${c.dataset.label}: ${c.dataset.yAxisID === 'y1' ? fmtTokens(c.parsed.y) : r2(c.parsed.y)}`,
          footer: items => items.length ? 'n = ' + (weekly[items[0].dataIndex].graded ?? '-') : '',
        } },
      },
    },
    plugins: [markerPlugin],
  });

  const ba = x => x ? `${esc(x.sessions)}/${esc(x.graded)}` : '<span class="muted">-</span>';
  document.querySelector('#patternsTable tbody').innerHTML = (q.patterns || []).map(p => `
    <tr>
      <td>${esc(p.pattern_key)}</td>
      <td>${esc(p.target || p.fix_target)}</td>
      <td class="num">${esc(p.recent)}</td>
      <td><span class="pill">${esc(p.status)}</span></td>
      <td class="num">${ba(p.before)}</td>
      <td class="num">${ba(p.after)}</td>
    </tr>`).join('') || '<tr><td colspan="6" class="muted">No patterns yet</td></tr>';

  const props = q.proposals || [];
  document.getElementById('proposals').innerHTML = props.map((p, i) => {
    const url = String(p.pr_url || '');
    const link = !url ? '' : url.startsWith('https://github.com/')
      ? ` &middot; <a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(url)}</a>` : ` &middot; ${esc(url)}`;
    return `<div style="margin-bottom:12px"><b>${esc(p.title)}</b> <span class="muted">${esc(p.target)}</span> <span class="pill">${esc(p.status)}</span>${link}
      <pre>${esc(p.proposed_change)}</pre><button data-i="${i}">Copy</button></div>`;
  }).join('') || '<span class="muted">None open</span>';
  document.querySelectorAll('#proposals button').forEach(b => b.addEventListener('click', () => {
    navigator.clipboard.writeText(String(props[+b.dataset.i].proposed_change ?? ''));
    b.textContent = 'Copied';
  }));

  const n = q.note;
  document.getElementById('note').textContent = n ? `Week ${n.week}\n\n${n.summary_md ?? ''}` : 'No weekly note yet';
}

document.getElementById('refresh').addEventListener('click', load);
document.getElementById('by').addEventListener('change', load);
document.getElementById('since').addEventListener('change', () => { document.getElementById('period').value = ''; load(); });
document.getElementById('until').addEventListener('change', () => { document.getElementById('period').value = ''; load(); });
document.getElementById('period').addEventListener('change', () => {
  const v = document.getElementById('period').value;
  if (!v) { load(); return; }
  const [s, u] = v.split('|');
  document.getElementById('since').value = s;
  document.getElementById('until').value = u;
  load();
});
fillPeriods();
load();
</script>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/":
            body = HTML.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif parsed.path == "/vendor/chart.js":
            try:
                body = VENDOR_CHART_JS.read_bytes()
            except Exception:
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/javascript; charset=utf-8")
            self.send_header("Cache-Control", "max-age=86400")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif parsed.path == "/api/report":
            q = parse_qs(parsed.query)
            by = q.get("by", ["pr"])[0]
            if by not in ("pr", "branch", "repo"):
                by = "pr"
            since = q.get("since", [None])[0] or None
            until = q.get("until", [None])[0] or None
            try:
                data = ccusage.build_report(by=by, since=since, until=until)
                body = json.dumps(data).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except Exception as e:
                err = json.dumps({"error": str(e)}).encode("utf-8")
                self.send_response(500)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(err)
        elif parsed.path == "/api/quality":
            try:
                data, error = quality_data.load_quality()
            except Exception as e:  # never let quality break the dashboard
                data, error = None, f"quality data unavailable: {e}"
            body = json.dumps({"configured": data is not None or error is not None,
                               "error": error, **(data or {})}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, format, *args):
        pass


def main():
    ap = argparse.ArgumentParser(description="Local Claude Code token-usage dashboard.")
    ap.add_argument("--port", type=int, default=18765)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--no-open", action="store_true")
    args = ap.parse_args()

    server = ThreadingHTTPServer((args.host, args.port), Handler)
    url = f"http://{args.host}:{args.port}"
    print(f"Token dashboard: {url}   (Ctrl+C to stop)")
    if not args.no_open:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped.")


if __name__ == "__main__":
    main()