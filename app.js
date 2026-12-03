/* PromptPrint dashboard.
   Served by backend/server.py it shows your captured prompts (live mode).
   Opened directly as a file, or with nothing captured yet, it shows demo data. */

/* ---------- Estimation factors ----------
   Defaults mirror backend/config.py, which documents where every number comes from; when the
   local server is running, its values are loaded from /api/prompts so both always agree.
   - Per-token energy: facility Wh per 1,000 output tokens for batched, production-style serving
     (Large ~1.0, Medium ~0.27, Small ~0.075); an input token costs 1/181 of an output token
     (ratio from Luccioni, Jernite & Strubell, 2024, Tables 2 and 4).
   - Output tokens cost more as the context grows (x(1 + 1.515e-5 * context)); fresh, uncached
     prompts add a quadratic attention term (1.758e-7 output-token-equivalents per token^2).
   - PUE 1.170, on-site WUE 0.550 L/kWh, off-site EWIF 3.142 L/kWh: Li, Yang, Islam & Ren (2025), Table 1.
   - CO2: U.S. average grid, ~0.81 lb (367 g) per kWh.
   - Goal: 7.4% average reduction from information strategies, Delmas, Fischlein & Asensio (2013). */
let PUE = 1.170;
let RATES = { Small: [0.000413, 0.0747], Medium: [0.001468, 0.2659], Large: [0.005521, 1.0] };
let CONTEXT_SLOPE = 1.515e-5, PREFILL_QUAD = 1.758e-7;
let WATER = 0.550 / 1.170 + 3.142;   // mL per facility Wh, = (WUE / PUE + EWIF)
let CO2 = 0.3674;                    // g CO2 per facility Wh
let GOAL_REDUCTION = 0.074;
// Same formula as backend/estimator.py: context and fresh default to the input token count.
const wh = (size, tin, tout, ctx = tin, fresh = tin) =>
  RATES[size][1] / 1000 * tout * (1 + CONTEXT_SLOPE * ctx) + RATES[size][0] / 1000 * tin + RATES[size][1] / 1000 * PREFILL_QUAD * fresh * fresh;
function useFactors(f) {
  if (!f) return;
  PUE = f.pue; RATES = f.rates; WATER = f.water_ml_per_wh; CO2 = f.co2_g_per_wh; GOAL_REDUCTION = f.goal_reduction;
  if (f.context_slope != null) { CONTEXT_SLOPE = f.context_slope; PREFILL_QUAD = f.prefill_quadratic; }
}
/* Everyday equivalents (phone charge 15 Wh, 10 W LED bulb, 400 g CO2 per mile driven, 500 mL bottle)
   are common reference values for readability; they are not from the project bibliography. */
const TOOLS = ["IDE assistant", "Chat", "API / agent"];
const TOOL_CLASS = {"IDE assistant":"t-ide", "Chat":"t-chat", "API / agent":"t-agent"};
const TOOL_COLOR = {"IDE assistant":"var(--forest-2)", "Chat":"var(--water)", "API / agent":"var(--energy)"};
const DAYS = 90;

let END = new Date(2026, 11, 3, 11, 52);
let prompts = [], days = [], LIVE = false, SERVER = false, STATUS = null, range = 30, maxLog = 1, team = [];

/* ---------- Demo data (seeded so it's the same every load) ---------- */
function demoData() {
  let seed = 42;
  const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
  const pick = a => a[Math.floor(rnd() * a.length)];
  const T = {
    "IDE assistant": [
      ["Complete method: ParseWeightReading()", "Small", [800,2500], [40,200]],
      ["Suggest name for this variable", "Small", [300,900], [10,40]],
      ["Generate XML doc comment for SerialPortService", "Small", [600,1800], [60,180]],
      ["Fix nullable warning CS8602", "Medium", [1200,4000], [80,300]],
      ["Write LINQ query to group calibrations by device", "Medium", [1500,3500], [120,400]],
    ],
    "Chat": [
      ["Explain difference between IAsyncEnumerable and Task<List<T>>", "Medium", [200,600], [500,1100]],
      ["Draft release notes for v4.12 from this changelog", "Large", [3000,7000], [600,1200]],
      ["Why is my Angular change detection firing twice?", "Medium", [800,2500], [400,900]],
      ["Summarize this 30-page requirements PDF", "Large", [18000,32000], [900,1600]],
      ["Regex for ISO 8601 timestamps with offsets", "Small", [100,300], [150,400]],
      ["Review this SQL migration for locking issues", "Large", [2500,6000], [700,1300]],
    ],
    "API / agent": [
      ["Add unit tests for BalanceCalibrationService (xUnit)", "Large", [60000,140000], [8000,16000]],
      ["Migrate DeviceRepository from EF6 to EF Core", "Large", [120000,260000], [14000,26000]],
      ["Fix failing pipeline: integration tests timing out", "Large", [50000,110000], [5000,11000]],
      ["Scaffold REST endpoint for tolerance profiles", "Medium", [40000,90000], [6000,12000]],
    ],
  };
  for (let d = DAYS - 1; d >= 0; d--) {
    const date = new Date(END); date.setDate(END.getDate() - d);
    const dow = date.getDay(), off = dow === 0 || dow === 6 || d === 22 || d === 23;
    const trend = 0.8 + 0.2 * (1 - d / DAYS);
    const counts = off ? {"IDE assistant": Math.floor(rnd()*3), "Chat": Math.floor(rnd()*2), "API / agent": 0}
      : {"IDE assistant": Math.round((28 + rnd()*22)*trend), "Chat": Math.round((5 + rnd()*7)*trend), "API / agent": rnd() < 0.55*trend ? 1 + (rnd()<0.3?1:0) : 0};
    for (const tool in counts) for (let i = 0; i < counts[tool]; i++) {
      const [text, size, ti, to] = pick(T[tool]);
      const tin = Math.round(ti[0] + rnd()*(ti[1]-ti[0])), tout = Math.round(to[0] + rnd()*(to[1]-to[0]));
      const t = new Date(date); t.setHours(8 + Math.floor(rnd()*9), Math.floor(rnd()*60));
      if (d === 0 && t > END) t.setHours(8 + Math.floor(rnd()*3));
      const app = tool === "IDE assistant" ? "VS Code / Copilot" : tool === "Chat" ? "Browser" : (rnd() < 0.5 ? "AI grader" : "Claude Code");
      const cachedShare = tool === "API / agent" ? 0.85 : 0;   // agents re-send mostly cached context
      const fresh = Math.round(tin * (1 - cachedShare)), eff = fresh + Math.round(tin * cachedShare * 0.1);
      prompts.push({ t, tool, text, model: size, size, tin: eff, tout, wh: wh(size, eff, tout, tin, fresh), est: false, app,
                     conv: tool === "Chat" ? null : `demo-${d}-${i}`,
                     steps: tool === "API / agent" ? 12 + Math.floor(rnd()*40) : 1 });
    }
  }
}

/* ---------- Loading ---------- */
async function load() {
  if (location.protocol.startsWith("http")) {
    try {
      const [p, s] = await Promise.all([fetch("/api/prompts?days=90").then(r => r.json()), fetch("/api/status").then(r => r.json())]);
      SERVER = true; STATUS = s; useFactors(p.factors);
      if (p.prompts.length) {
        LIVE = true; END = new Date();
        prompts = p.prompts.map(x => ({ t: new Date(x.ts), tool: x.tool, text: x.preview || "(prompt text not stored)",
          model: x.model || "unknown model", size: x.size, tin: x.tin, tout: x.tout, wh: x.wh, est: !!x.est,
          host: x.host, latency: x.latency_ms, steps: 1, app: x.app || null, conv: x.conv || null }));
      }
    } catch (e) { /* server not running: fall back to demo data */ }
  }
  if (!LIVE) demoData();
  prompts.sort((a, b) => b.t - a.t);
  buildDays();
  maxLog = Math.log10(Math.max(1, ...prompts.map(p => p.wh)) + 1);
  buildTeam();
  renderStatus();
  renderFactors();
  fillAppFilter();
  renderOverview(); renderLog(); renderTeam(); renderCompare(); renderUnmatched();
}

function dayStart(d) { const x = new Date(d); x.setHours(0,0,0,0); return x; }
function buildDays() {
  const end0 = dayStart(END);
  days = [];
  for (let d = DAYS - 1; d >= 0; d--) { const date = new Date(end0); date.setDate(end0.getDate() - d); days.push({ date, "IDE assistant":0, "Chat":0, "API / agent":0, n:0 }); }
  for (const p of prompts) {
    const idx = DAYS - 1 - Math.round((end0 - dayStart(p.t)) / 864e5);
    if (idx >= 0 && idx < DAYS) { days[idx][p.tool] += p.wh; days[idx].n++; }
  }
}

/* ---------- Helpers ---------- */
const $ = s => document.querySelector(s);
const fmt = (n, d=0) => n.toLocaleString("en-US", {minimumFractionDigits:d, maximumFractionDigits:d});
const smart = n => n >= 100 ? fmt(n,0) : n >= 10 ? fmt(n,1) : fmt(n,2);
const fmtE = w => w >= 1000 ? fmt(w/1000,2) + " kWh" : w >= 10 ? fmt(w,0) + " Wh" : w >= 0.1 ? fmt(w,2) + " Wh" : fmt(w,3) + " Wh";
const fmtW = ml => ml >= 1000 ? fmt(ml/1000,1) + " L" : smart(ml) + " mL";
const fmtDay = t => t.toLocaleDateString("en-US", {month:"short", day:"numeric"});
const fmtTime = t => fmtDay(t) + ", " + t.toLocaleTimeString("en-US", {hour:"numeric", minute:"2-digit"});
const sumE = arr => arr.reduce((s, p) => s + p.wh, 0);
const esc = s => String(s).replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const ago = t => { const m = Math.round((Date.now() - t) / 60000); return m < 1 ? "just now" : m < 60 ? `${m} min ago` : m < 1440 ? `${Math.round(m/60)} h ago` : `${Math.round(m/1440)} days ago`; };
function niceTop(max) { if (max <= 0) return 1; const p = Math.pow(10, Math.floor(Math.log10(max))); for (const m of [1, 2, 2.5, 5, 10]) if (m*p >= max) return m*p; return 10*p; }

function inRange(r) { const c = dayStart(END); c.setDate(c.getDate() - r + 1); return prompts.filter(p => p.t >= c); }
function prevRange(r) { const a = dayStart(END); a.setDate(a.getDate() - 2*r + 1); const b = dayStart(END); b.setDate(b.getDate() - r + 1); return prompts.filter(p => p.t >= a && p.t < b); }

/* ---------- Status ---------- */
function renderStatus() {
  const h = new Date().getHours();
  $("#greeting").textContent = h < 12 ? "Good morning" : h < 18 ? "Good afternoon" : "Good evening";
  if (LIVE) {
    $("#liveTitle").textContent = "Capturing locally";
    $("#liveText").textContent = `${fmt(STATUS.prompts)} prompts recorded. Last one ${ago(new Date(STATUS.last_capture))}.`;
    $("#foot").textContent = "PromptPrint prototype · your prompts are live data stored in a local SQLite file · teammates are demo data";
  } else {
    $("#liveDot").classList.add("off");
    $("#liveText").innerHTML = !SERVER ? "Run start.ps1 and open http://127.0.0.1:8787 to see your own prompts."
      : STATUS.tls_failures_last_hour ? `<b style="color:#ffd27a">An app rejected the proxy certificate ${STATUS.tls_failures_last_hour}×</b> in the last hour. Run scripts\\trust-cert.ps1, then fully restart the app.`
      : STATUS.requests_last_hour ? `The proxy saw ${STATUS.requests_last_hour} AI requests in the last hour but none were recognized as prompts. Check the capture log under How we estimate.`
      : "No AI traffic has reached the proxy yet. Is start.ps1 running, proxy-on.ps1 run, and the browser fully restarted?";
  }
}

/* ---------- Overview ---------- */
function renderOverview() {
  const cur = inRange(range), prev = prevRange(range);
  const E = sumE(cur), Ep = prev.length ? sumE(prev) : null, n = Math.max(1, cur.length);
  const start = dayStart(END); start.setDate(start.getDate() - range + 1);
  $("#rangeLabel").textContent = `${LIVE ? "Live" : "Demo"} data · ${fmtDay(start)} – ${fmtDay(END)}, ${END.getFullYear()}`;
  const delta = (a, b) => {
    if (b == null || b === 0) return `<span class="muted" style="font-size:12.5px">No earlier data to compare</span>`;
    const p = (a - b) / b * 100;
    return `<span class="delta ${p > 0 ? "up" : "down"}">${p > 0 ? "▲" : "▼"} ${fmt(Math.abs(p),0)}%</span> <span class="muted" style="font-size:12.5px">vs previous ${range} days</span>`;
  };
  const split = s => { const i = s.lastIndexOf(" "); return [s.slice(0, i), s.slice(i + 1)]; };
  const k = [
    ["Energy", "var(--energy)", ...split(fmtE(E)), delta(E, Ep), `${smart(E/n)} Wh per prompt`],
    ["Water", "var(--water)", ...split(fmtW(E*WATER)), delta(E, Ep), `${smart(E*WATER/n)} mL per prompt`],
    ["Carbon", "var(--carbon)", smart(E*CO2), "g CO₂e", delta(E, Ep), `${smart(E*CO2/n)} g per prompt`],
    ["Prompts", "var(--forest-2)", fmt(cur.length), "", delta(cur.length, prev.length || null), `${fmt(cur.filter(p => p.tool === "API / agent").length)} API / agent requests`],
  ];
  $("#kpis").innerHTML = k.map(([l,c,v,u,d,per]) => `<div class="card kpi"><div class="label"><span class="dot" style="background:${c}"></span>${l}</div><div class="val">${v}<span>${u}</span></div>${d}<div class="per">${per}</div></div>`).join("");

  const eq = [[smart(E/15), "smartphone charges"], [smart(E/10), "hours of a 10 W LED bulb"], [smart(E*CO2/400), "miles driven in a gas car"], [smart(E*WATER/500), "half-liter bottles of water"]];
  $("#equiv").innerHTML = eq.map(([v,t]) => `<div><div class="n">${v}</div><div class="t">${t}</div></div>`).join("");

  // Nudge: the tool whose share of energy most exceeds its share of prompts
  const stats = TOOLS.map(t => { const ps = cur.filter(p => p.tool === t); return { t, n: ps.length, e: sumE(ps) }; }).filter(s => s.n);
  const worst = stats.sort((a, b) => (b.e/E)/(b.n/n) - (a.e/E)/(a.n/n))[0];
  const cheap = stats[stats.length - 1];
  if (worst && stats.length > 1) {
    const label = { "IDE assistant": "IDE assistant requests", "Chat": "Chat prompts", "API / agent": "API and agent requests" }[worst.t];
    $("#nudge").innerHTML = `<b>${label} are ${smart(worst.n/n*100)}% of your prompts but ${fmt(worst.e/E*100,0)}% of your energy.</b>On average, one uses as much energy as ${fmt((worst.e/worst.n)/(cheap.e/cheap.n),0)} ${cheap.t === "IDE assistant" ? "IDE completions" : cheap.t + " prompts"}. Sending less context (specific files instead of a whole repo or long thread) usually cuts this by more than half.`;
  } else {
    $("#nudge").innerHTML = `<b>${fmt(cur.length)} prompts captured so far.</b>Once more than one tool shows up, this space compares them.`;
  }

  $("#toolSplit").innerHTML = TOOLS.map(t => {
    const ps = cur.filter(p => p.tool === t), pp = ps.length/n*100, pe = E ? sumE(ps)/E*100 : 0;
    return `<div class="row" style="grid-template-columns:96px 1fr 44px"><span>${t}</span><div><div class="track" style="height:7px;margin-bottom:3px"><div class="fill" style="width:${pp}%;background:#c9c2b2"></div></div><div class="track" style="height:7px"><div class="fill" style="width:${pe}%;background:${TOOL_COLOR[t]}"></div></div></div><span class="v">${fmt(pe,0)}%</span></div>`;
  }).join("") + `<div class="legend" style="margin-top:8px"><span><i style="background:#c9c2b2"></i>share of prompts</span><span><i style="background:var(--ink)"></i>share of energy</span></div>`;

  renderApps(cur, E);
  renderGoal(); renderDaily();
  const recent = prompts.slice(0, 6);
  $("#recentTable").innerHTML = promptHead() + (recent.length ? recent.map(promptRow).join("") : "");
  bindRows("#recentTable", recent);
}

function renderApps(cur, E) {
  const groups = {};
  for (const p of cur) (groups[p.app || "Other"] ||= []).push(p);
  const rows = Object.entries(groups).map(([app, ps]) => {
    const e = sumE(ps), runs = new Set(ps.map(p => p.conv).filter(Boolean)).size;
    return { app, n: ps.length, e, runs, tin: ps.reduce((s, p) => s + p.tin, 0), tout: ps.reduce((s, p) => s + p.tout, 0) };
  }).sort((a, b) => b.e - a.e);
  $("#appTable").innerHTML = rows.length ? `<tr><th>App</th><th class="num">Requests</th><th class="num">Runs</th><th class="num">Tokens in / out</th><th class="num">Energy</th><th class="num">Per run</th><th class="num">Water</th><th class="num">CO₂e</th><th style="width:22%">Share of energy</th></tr>` +
    rows.map(r => `<tr><td><b>${esc(r.app)}</b></td><td class="num">${fmt(r.n)}</td><td class="num">${r.runs ? fmt(r.runs) : "–"}</td><td class="num">${fmt(r.tin)} / ${fmt(r.tout)}</td><td class="num">${fmtE(r.e)}</td><td class="num">${r.runs ? fmtE(r.e / r.runs) : "–"}</td><td class="num">${fmtW(r.e*WATER)}</td><td class="num">${smart(r.e*CO2)} g</td><td><div class="track" style="height:8px;background:#f0ebe0;border-radius:4px"><div style="height:100%;border-radius:4px;background:var(--energy);width:${E ? r.e/E*100 : 0}%"></div></div></td></tr>`).join("")
    : `<tr><td class="muted">Nothing in this period.</td></tr>`;
}

function renderGoal() {
  // Goal: last month minus the 7.4% average saving from information feedback (Delmas et al., 2013).
  const m0 = new Date(END.getFullYear(), END.getMonth(), 1), last0 = new Date(END.getFullYear(), END.getMonth() - 1, 1);
  const dim = new Date(END.getFullYear(), END.getMonth() + 1, 0).getDate(), day = END.getDate();
  const used = sumE(prompts.filter(p => p.t >= m0)), lastMonth = sumE(prompts.filter(p => p.t >= last0 && p.t < m0));
  const month = END.toLocaleDateString("en-US", {month: "long"});
  if (!lastMonth) {
    $("#goalHint").textContent = `Your ${month} goal is set once there's a full month to compare against.`;
    $("#goalFill").style.width = "0%"; $("#goalPace").style.left = "0%";
    $("#goalUsed").innerHTML = `<b style="color:var(--ink)">${fmtE(used)}</b> used so far`;
    $("#goalStatus").textContent = "";
    return;
  }
  const goal = lastMonth * (1 - GOAL_REDUCTION), pace = goal * day / dim;
  $("#goalHint").textContent = `Goal: ${fmtE(goal)} for ${month}, ${fmt(GOAL_REDUCTION*100,1)}% below last month's ${fmtE(lastMonth)} (the average saving from energy feedback, Delmas et al., 2013)`;
  $("#goalFill").style.width = Math.min(100, used/goal*100) + "%";
  $("#goalPace").style.left = (pace/goal*100) + "%";
  $("#goalUsed").innerHTML = `<b style="color:var(--ink)">${fmtE(used)}</b> used (${day} of ${dim} days)`;
  $("#goalStatus").innerHTML = used <= pace ? `<span style="color:var(--good)">On pace ✓</span>` : `<span style="color:var(--bad);font-weight:600">${fmt((used/pace-1)*100,0)}% over pace</span>`;
}

function renderDaily() {
  const ds = days.slice(-range);
  const W = 760, H = 240, pl = 42, pb = 26, pt = 10;
  const top = niceTop(Math.max(...ds.map(d => d["IDE assistant"] + d.Chat + d["API / agent"])));
  const bw = (W - pl) / ds.length;
  let s = `<svg viewBox="0 0 ${W} ${H}" width="100%" role="img" aria-label="Daily energy chart">`;
  for (let i = 0; i <= 4; i++) { const y = pt + (H-pt-pb)*(1-i/4); s += `<line x1="${pl}" x2="${W}" y1="${y}" y2="${y}" stroke="#ece6d9"/><text x="${pl-6}" y="${y+4}" font-size="10.5" fill="#8a918b" text-anchor="end">${smart(top*i/4).replace(/\.00$/,"")}</text>`; }
  ds.forEach((d, i) => {
    let y = H - pb; const x = pl + i*bw + bw*0.18, w = bw*0.64;
    TOOLS.forEach(t => {
      const h = d[t]/top*(H-pt-pb); if (h <= 0) return; y -= h;
      s += `<rect x="${x}" y="${y}" width="${w}" height="${Math.max(h, 0.8)}" fill="${TOOL_COLOR[t]}" rx="1.5"><title>${d.date.toDateString()} · ${t}: ${smart(d[t])} Wh</title></rect>`;
    });
    const every = range > 30 ? 14 : range > 7 ? 5 : 1;
    if ((ds.length-1-i) % every === 0) s += `<text x="${i === ds.length-1 ? x+w : x+w/2}" y="${H-8}" font-size="10.5" fill="#8a918b" text-anchor="${i === ds.length-1 ? "end" : "middle"}">${fmtDay(d.date)}</text>`;
  });
  $("#dailyChart").innerHTML = s + "</svg>";
}

/* ---------- Prompt table ---------- */
const promptHead = () => `<tr><th>When</th><th>Tool</th><th>Prompt</th><th>Model</th><th class="num">Tokens</th><th class="num">Energy</th><th class="num">Water</th><th class="num">CO₂e</th><th style="width:90px"></th></tr>`;
const promptRow = p => `<tr class="click"><td class="muted" style="white-space:nowrap">${fmtTime(p.t)}</td><td><span class="tag ${TOOL_CLASS[p.tool]}">${p.tool}</span>${p.app ? `<span class="applabel">${esc(p.app)}</span>` : ""}</td><td>${esc(p.text)}</td><td>${esc(p.model)}</td><td class="num" title="${p.est ? "Estimated from text length" : "Reported by the provider"}">${p.est ? "≈" : ""}${fmt(p.tin + p.tout)}</td><td class="num">${fmtE(p.wh)}</td><td class="num">${smart(p.wh*WATER)} mL</td><td class="num">${smart(p.wh*CO2)} g</td><td><div class="minibar" style="width:${Math.max(3, Math.log10(p.wh+1)/maxLog*100)}%"></div></td></tr>`;
function bindRows(sel, list) { document.querySelectorAll(sel + " tr.click").forEach((tr, i) => tr.onclick = () => openDrawer(list[i])); }

function renderLog() {
  const q = $("#q").value.toLowerCase(), ft = $("#fTool").value, fm = $("#fModel").value, fa = $("#fApp").value;
  const list = inRange(30).filter(p => (!ft || p.tool === ft) && (!fm || p.size === fm) && (!fa || (p.app || "Other") === fa) &&
    (!q || (p.text + p.model + (p.app || "")).toLowerCase().includes(q))).slice(0, 300);
  $("#logCount").textContent = `${list.length} prompts · ${fmtE(sumE(list))} total`;
  $("#logTable").innerHTML = promptHead() + list.map(promptRow).join("");
  bindRows("#logTable", list);
}
["#q", "#fTool", "#fModel", "#fApp"].forEach(s => $(s).addEventListener("input", renderLog));
function fillAppFilter() {
  const apps = [...new Set(prompts.map(p => p.app || "Other"))].sort();
  const keep = $("#fApp").value;
  $("#fApp").innerHTML = `<option value="">All apps</option>` + apps.map(a => `<option${a === keep ? " selected" : ""}>${esc(a)}</option>`).join("");
}

function openDrawer(p) {
  const ide = prompts.filter(x => x.tool === "IDE assistant"), avgIde = ide.length ? sumE(ide)/ide.length : 0;
  $("#drawer").innerHTML = `
    <button class="btn ghost" style="float:right" onclick="closeDrawer()">Close</button>
    <span class="tag ${TOOL_CLASS[p.tool]}">${p.tool}</span>
    <h2>${esc(p.text.length > 90 ? p.text.slice(0, 90) + "…" : p.text)}</h2>
    <div class="muted">${fmtTime(p.t)} · ${esc(p.model)} (${p.size} size class)${p.steps > 1 ? ` · ${p.steps} agent steps` : ""}${p.host ? ` · ${esc(p.host)}` : ""}${p.latency ? ` · ${fmt(p.latency/1000,1)} s` : ""}</div>
    <div class="kv">
      <div><div class="k">Energy</div><div class="v">${fmtE(p.wh)}</div></div>
      <div><div class="k">Water</div><div class="v">${smart(p.wh*WATER)} mL</div></div>
      <div><div class="k">Carbon</div><div class="v">${smart(p.wh*CO2)} g</div></div>
      <div><div class="k">Tokens in / out</div><div class="v" style="font-size:16px">${p.est ? "≈ " : ""}${fmt(p.tin)} / ${fmt(p.tout)}</div></div>
    </div>
    ${p.est ? `<p class="muted" style="font-size:12.5px">This site doesn't report token counts, so they're estimated from text length.</p>` : ""}
    <p>That's about ${avgIde && p.tool !== "IDE assistant" ? `<b>${smart(p.wh/avgIde)}×</b> an average IDE completion, or ` : ""}<b>${smart(p.wh/10*60)} minutes</b> of an LED bulb.</p>
    ${p.tin > 20000 ? `<div class="banner" style="margin:12px 0"><div class="ic">💡</div><div><b>Large context</b>${fmt(p.tin/(p.tin+p.tout)*100,0)}% of the tokens were input. Sending only the relevant files would cut this cost roughly in proportion.</div></div>` : ""}
    <h3 style="font-size:14px;margin:16px 0 6px">Prompt${LIVE ? " (preview)" : ""}</h3>
    <div class="prompt">${esc(p.text)}</div>`;
  $("#drawer").classList.add("open"); $("#drawerBg").classList.add("open");
}
function closeDrawer() { $("#drawer").classList.remove("open"); $("#drawerBg").classList.remove("open"); }
$("#drawerBg").onclick = closeDrawer;
document.addEventListener("keydown", e => { if (e.key === "Escape") closeDrawer(); });

/* ---------- Team (demo teammates + your real numbers) ---------- */
let anon = true;
function buildTeam() {
  let seed = 7;
  const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
  const first = ["You","Priya","Marcus","Jenna","Tomás","Hannah","Wei","Derek","Olivia","Sam","Nadia","Chris","Grace","Ryan","Mei","Jordan","Ethan","Leah","Kofi","Brooke"];
  const lastI = "RSKMOBLTHDPWFCNGVAEJ";
  const roles = Array(12).fill("Developer").concat(["Business analyst","Business analyst","Business analyst","Business analyst","Manager","Manager","QA engineer","QA engineer"]);
  const mine = inRange(30);
  const myPer = mine.length ? sumE(mine) / mine.length : 1;
  team = first.map((f, i) => {
    if (i === 0) return { name: "You", role: "Developer", me: true, n: mine.length, e: sumE(mine), agent: mine.filter(p => p.tool === "API / agent").length };
    const r = roles[i];
    const base = r === "Developer" ? [700,1500] : r === "QA engineer" ? [350,800] : r === "Manager" ? [120,320] : [180,450];
    // Demo teammates: per-prompt energy scaled from your own average so the comparison stays meaningful.
    const n = Math.round(base[0] + rnd()*(base[1]-base[0])), per = myPer * (r === "Developer" ? 0.5 + rnd()*1.2 : 0.15 + rnd()*0.4);
    return { name: `${f} ${lastI[i]}.`, role: r, n, e: n*per, agent: r === "Developer" ? Math.round(8 + rnd()*30) : r === "QA engineer" ? Math.round(rnd()*8) : 0 };
  });
}
function renderTeam() {
  const tE = team.reduce((s, m) => s + m.e, 0), tN = team.reduce((s, m) => s + m.n, 0);
  const kp = [
    ["Team energy", "var(--energy)", ...fmtE(tE).split(" "), `<span class="delta up">▲ 11%</span> <span class="muted" style="font-size:12.5px">vs last month</span>`],
    ["Team water", "var(--water)", fmt(tE*WATER/1000,1), "L", `<span class="muted" style="font-size:12.5px">≈ ${fmt(tE*WATER/500,0)} water bottles</span>`],
    ["Team carbon", "var(--carbon)", fmt(tE*CO2/1000,1), "kg CO₂e", `<span class="muted" style="font-size:12.5px">≈ ${fmt(tE*CO2/400,0)} miles driven</span>`],
    ["Prompts", "var(--forest-2)", fmt(tN), "", `<span class="muted" style="font-size:12.5px">${fmt(tN/20/21,0)} per person per workday</span>`],
  ];
  $("#teamKpis").innerHTML = kp.map(([l,c,v,u,d]) => `<div class="card kpi"><div class="label"><span class="dot" style="background:${c}"></span>${l}</div><div class="val">${v}<span>${u}</span></div>${d}</div>`).join("");

  const byRole = {}; team.forEach(m => (byRole[m.role] ||= []).push(m.e));
  const rAvg = Object.entries(byRole).map(([r, a]) => [r, a.reduce((s, x) => s + x, 0)/a.length, a.length]).sort((a, b) => b[1] - a[1]);
  $("#roleBars").innerHTML = rAvg.map(([r, v, c]) => `<div class="row"><span>${r} <span class="muted">(${c})</span></span><div class="track"><div class="fill" style="width:${v/rAvg[0][1]*100}%;background:var(--energy)"></div></div><span class="v">${fmtE(v)}</span></div>`).join("");

  const sorted = [...team].sort((a, b) => a.e/Math.max(1,a.n) - b.e/Math.max(1,b.n)), teamAvg = tE/tN;
  let k = 0;
  $("#teamTable").innerHTML = `<tr><th>#</th><th>Person</th><th>Role</th><th class="num">Prompts</th><th class="num">API / agent</th><th class="num">Energy</th><th class="num">Wh / prompt</th><th style="width:28%">vs. team average (${fmt(teamAvg,2)} Wh)</th></tr>` +
    sorted.map((m, i) => {
      const per = m.e/Math.max(1, m.n), pct = (per/teamAvg - 1)*100, label = m.me ? "You" : anon ? `Teammate ${++k}` : m.name;
      return `<tr class="${m.me ? "me-row" : ""}"><td class="muted">${i+1}</td><td>${label}</td><td>${m.role}</td><td class="num">${fmt(m.n)}</td><td class="num">${m.agent}</td><td class="num">${fmtE(m.e)}</td><td class="num">${fmt(per,2)}</td><td><div style="display:flex;align-items:center;gap:8px"><div style="flex:1;height:8px;position:relative;background:#f0ebe0;border-radius:4px"><div style="position:absolute;left:50%;top:-2px;bottom:-2px;width:1px;background:#9aa19b"></div><div style="position:absolute;top:0;bottom:0;border-radius:4px;background:${pct > 0 ? "var(--bad)" : "var(--good)"};${pct > 0 ? `left:50%;width:${Math.min(50, pct/2)}%` : `right:50%;width:${Math.min(50, -pct/2)}%`}"></div></div><span style="width:44px;text-align:right;font-size:12px;color:${pct > 0 ? "var(--bad)" : "var(--good)"}">${pct > 0 ? "+" : ""}${fmt(pct,0)}%</span></div></td></tr>`;
    }).join("");

  const shape = [0.84,0.89,0.82,0.95,1.0,0.99,1.05,1.03,1.11,0.75,1.14,1.18];   // demo trend, scaled to the team total
  const weekly = tE / 1000 / 4.3, weeks = shape.map(v => v * weekly);
  const W = 520, H = 220, pl = 40, pb = 26, pt = 12, max = niceTop(Math.max(...weeks));
  const x = i => pl + i*(W-pl-12)/(weeks.length-1), y = v => pt + (H-pt-pb)*(1-v/max);
  let s = `<svg viewBox="0 0 ${W} ${H}" width="100%">`;
  [0,0.25,0.5,0.75,1].map(f => f*max).forEach(v => s += `<line x1="${pl}" x2="${W}" y1="${y(v)}" y2="${y(v)}" stroke="#ece6d9"/><text x="${pl-6}" y="${y(v)+4}" font-size="10.5" fill="#8a918b" text-anchor="end">${smart(v)}</text>`);
  s += `<path d="M${weeks.map((v,i) => `${x(i)},${y(v)}`).join(" L")} L${x(weeks.length-1)},${y(0)} L${x(0)},${y(0)}Z" fill="var(--energy-soft)"/>`;
  s += `<polyline points="${weeks.map((v,i) => `${x(i)},${y(v)}`).join(" ")}" fill="none" stroke="var(--energy)" stroke-width="2.5"/>`;
  weeks.forEach((v, i) => s += `<circle cx="${x(i)}" cy="${y(v)}" r="3.5" fill="#fff" stroke="var(--energy)" stroke-width="2"><title>${fmt(v,1)} kWh</title></circle>`);
  ["Sep 14","","","Oct 5","","","Oct 26","","","Nov 16","","Nov 30"].forEach((l, i) => { if (l) s += `<text x="${x(i)}" y="${H-8}" font-size="10.5" fill="#8a918b" text-anchor="middle">${l}</text>`; });
  s += `<text x="${x(9)}" y="${y(weeks[9])+18}" font-size="10.5" fill="#8a918b" text-anchor="middle">Thanksgiving</text>`;
  $("#weeklyChart").innerHTML = s + "</svg>";
}
$("#anonToggle").onclick = () => { anon = !anon; $("#anonSwitch").classList.toggle("on", anon); renderTeam(); };

/* ---------- Compare (illustrative) ---------- */
const TASKS = [
  [ ["Write by hand", "No AI", 0, 0, ["~25 min of your time","No inference cost"]],
    ["IDE assistant, one file", "Small model", 4200, 1800, ["Open parser + test file only","Accept suggestions inline"]],
    ["Chat, pasted class", "Medium model", 6500, 2400, ["Paste CsvParser.cs into chat","Copy tests back"]],
    ["Coding agent, whole repo", "Large model", 118000, 14500, ["Agent reads the repo, runs tests","31 steps, 4 retries"]] ],
  [ ["Read it yourself", "No AI", 0, 0, ["~5 min","Usually enough for familiar errors"]],
    ["Chat, trace only", "Small model", 900, 450, ["Paste only the stack trace"]],
    ["Chat, trace + 3 files", "Medium model", 9000, 800, ["Include the files in the trace"]],
    ["Coding agent, investigate", "Large model", 64000, 6200, ["Agent searches the repo for the cause","18 steps"]] ],
  [ ["Refactor by hand", "No AI", 0, 0, ["~2 hours","Full control"]],
    ["IDE assistant, method by method", "Medium model", 22000, 7500, ["12 targeted requests","You review each change"]],
    ["Chat, whole class", "Large model", 9000, 6000, ["One big request","Manual merge"]],
    ["Coding agent, unsupervised", "Large model", 210000, 24000, ["Agent edits and tests","46 steps, 2 rollbacks"]] ],
];
function renderCompare() {
  const t = TASKS[$("#taskPick").value];
  const vals = t.map(([n, m, ti, to]) => m === "No AI" ? 0 : wh(m.split(" ")[0], ti, to));
  const best = vals.indexOf(Math.min(...vals.filter(v => v > 0))), worst = Math.max(...vals);
  $("#compareCards").innerHTML = t.map(([n, m, ti, to, notes], i) => `<div class="compare-card ${i === best ? "best" : ""}"><h4>${n}${i === best ? '<span class="badge">Lowest</span>' : ""}</h4><div class="muted" style="font-size:12.5px">${m}${ti ? ` · ${fmt((ti+to)/1000,1)}k tokens` : ""}</div><div class="big">${vals[i] ? fmtE(vals[i]) : "0 Wh"}</div><div class="muted" style="font-size:12.5px">${fmt(vals[i]*WATER,0)} mL water · ${fmt(vals[i]*CO2,1)} g CO₂e</div><div style="height:6px;background:#f0ebe0;border-radius:3px;margin-top:10px"><div style="height:100%;border-radius:3px;background:var(--energy);width:${vals[i]/worst*100}%"></div></div><ul>${notes.map(x => `<li>${x}</li>`).join("")}</ul></div>`).join("");
}
$("#taskPick").onchange = renderCompare;
const DRIVERS = [["2k context", wh("Medium",2000,500)], ["20k context", wh("Medium",20000,500)], ["100k context", wh("Medium",100000,500)], ["Small model", wh("Small",8000,1000)], ["Large model", wh("Large",8000,1000)], ["Agent, 30 steps", wh("Large",90000,11000)]];
const dMax = Math.max(...DRIVERS.map(d => d[1]));
$("#drivers").innerHTML = DRIVERS.map(([l, v]) => `<div class="row"><span>${l}</span><div class="track"><div class="fill" style="width:${Math.max(1.5, v/dMax*100)}%;background:var(--energy)"></div></div><span class="v">${fmtE(v)}</span></div>`).join("");

function renderFactors() {
  for (const [k, id] of [["Small", "rS"], ["Medium", "rM"], ["Large", "rL"]]) {
    $(`#${id}0`).textContent = fmt(RATES[k][0], 4); $(`#${id}1`).textContent = fmt(RATES[k][1], 3);
  }
  $("#ratio").textContent = fmt(RATES.Small[1] / RATES.Small[0], 0);
  $("#pue").textContent = fmt(PUE, 2); $("#waterF").textContent = fmt(WATER, 2);
  $("#ctx32").textContent = fmt(1 + CONTEXT_SLOPE * 32000, 1); $("#ctx128").textContent = fmt(1 + CONTEXT_SLOPE * 128000, 1);
}

/* ---------- Capture log ---------- */
async function renderUnmatched() {
  if (!SERVER) return;
  try {
    const { requests } = await fetch("/api/unmatched").then(r => r.json());
    $("#unmatchedTable").innerHTML = requests.length
      ? `<tr><th>When</th><th>Host</th><th>Path</th><th class="num">Status</th><th class="num">Request</th><th class="num">Response</th></tr>` +
        requests.map(r => `<tr><td class="muted" style="white-space:nowrap">${fmtTime(new Date(r.ts))}</td><td>${esc(r.host)}</td><td style="font-family:Consolas,monospace;font-size:12px">${esc(r.path)}</td><td class="num">${r.status}</td><td class="num">${fmt(r.req_bytes)} B</td><td class="num">${fmt(r.resp_bytes)} B</td></tr>`).join("")
      : `<tr><td class="muted">Nothing unrecognized so far.</td></tr>`;
    const { events } = await fetch("/api/events").then(r => r.json());
    const KIND = { request: "Request", stream_start: "Stream started", response: "Response", tls_fail: "Cert rejected", websocket: "WebSocket", timeline: "Claude stream", other_host: "Not decrypted" };
    $("#eventsTable").innerHTML = events.length
      ? `<tr><th>When</th><th>What</th><th>Host</th><th>Detail</th></tr>` +
        events.map(e => `<tr><td class="muted" style="white-space:nowrap">${fmtTime(new Date(e.ts))}</td><td style="white-space:nowrap">${KIND[e.kind] || e.kind}</td><td>${esc(e.host)}</td><td style="font-family:Consolas,monospace;font-size:12px">${esc(e.detail)}</td></tr>`).join("")
      : `<tr><td class="muted">No activity yet.</td></tr>`;
  } catch (e) {}
}

/* ---------- Navigation ---------- */
function go(page) {
  document.querySelectorAll(".page").forEach(p => p.classList.toggle("show", p.id === "page-" + page));
  document.querySelectorAll("#nav button").forEach(b => b.classList.toggle("active", b.dataset.page === page));
  window.scrollTo(0, 0);
}
document.querySelectorAll("#nav button").forEach(b => b.onclick = () => go(b.dataset.page));
document.querySelectorAll("#rangeSeg button").forEach(b => b.onclick = () => { range = +b.dataset.r; document.querySelectorAll("#rangeSeg button").forEach(x => x.classList.toggle("on", x === b)); renderOverview(); });

// Refresh live data every 15 seconds
load();
setInterval(async () => {
  if (!LIVE && !SERVER) return;
  const before = STATUS && STATUS.prompts;
  try {
    const s = await fetch("/api/status").then(r => r.json());
    if (s.prompts !== before) { prompts = []; LIVE = false; await load(); } else { STATUS = s; renderStatus(); }
  } catch (e) {}
}, 15000);
