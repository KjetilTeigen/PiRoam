// SPDX-License-Identifier: AGPL-3.0-only
// PiRoam, Copyright (C) 2026 Kjetil Teigen Hansen (TeigenRF) and PiRoam contributors. See LICENSE.
// PiRoam live dashboard: Grafana-style charts, roam timeline, runs. No external libraries.
const $ = (id) => document.getElementById(id);
const getColor = (v) => getComputedStyle(document.documentElement).getPropertyValue(v).trim() || "#fff";

// ---------- tabs ----------
const showTab = (name) => document.querySelector(`.tab[data-tab="${name}"]`)?.click();
document.querySelectorAll(".tab").forEach(t => t.onclick = () => {
  document.querySelectorAll(".tab").forEach(x => x.classList.remove("on"));
  document.querySelectorAll(".view").forEach(x => x.classList.remove("on"));
  t.classList.add("on");
  $(t.dataset.tab).classList.add("on");
  if (t.dataset.tab === "live") drawChartsNow();
  if (t.dataset.tab === "runs") loadRuns();
  if (t.dataset.tab === "explore") { if (!X.name) xRunList(); else xRender(); }
});

// ---------- live charts (time based, Grafana-style panels) ----------
let roams = 0;
// every metric the dashboard can plot: which event kind carries it and how to read it
const METRICS = {
  rssi:      { label: "RSSI", unit: "dBm", color: "#58a6ff", kind: "stats", get: (d) => d.rssi },
  snr:       { label: "SNR", unit: "dB", color: "#3fb950", kind: "stats", get: (d) => d.snr },
  noise:     { label: "Noise", unit: "dBm", color: "#8b949e", kind: "stats", get: (d, x) => x.noise },
  chain0:    { label: "RSSI ant 0", unit: "dBm", color: "#a5d6ff", kind: "stats", get: (d, x) => chainV(x, 0) },
  chain1:    { label: "RSSI ant 1", unit: "dBm", color: "#388bfd", kind: "stats", get: (d, x) => chainV(x, 1) },
  cca:       { label: "CCA", unit: "%", color: "#d29922", kind: "stats", get: (d) => d.cca },
  cca_self:  { label: "CCA self", unit: "%", color: "#e3b341", kind: "stats", get: (d, x) => x.cca_self },
  cca_other: { label: "CCA other", unit: "%", color: "#f0883e", kind: "stats", get: (d, x) => x.cca_other },
  cca_intf:  { label: "CCA interference", unit: "%", color: "#ff7b72", kind: "stats", get: (d, x) => x.cca_intf },
  bcn:       { label: "Beacon loss", unit: "%", color: "#f85149", kind: "stats", get: (d, x) => x.bcn_per },
  tx_retry:  { label: "Tx retry", unit: "%", color: "#bc8cff", kind: "stats", get: (d, x) => x.tx_retry_ratio != null ? Math.min(100, x.tx_retry_ratio) : null },
  rx_retry:  { label: "Rx retry", unit: "%", color: "#d2a8ff", kind: "stats", get: (d, x) => x.rx_retry_ratio != null ? Math.min(100, x.rx_retry_ratio) : null },
  tx_per:    { label: "Tx PER", unit: "%", color: "#f778ba", kind: "stats", get: (d, x) => x.tx_per },
  tx:        { label: "Tx PHY", unit: "Mbps", color: "#79c0ff", kind: "stats", get: (d) => d.tx_mbps },
  rx:        { label: "Rx PHY", unit: "Mbps", color: "#56d364", kind: "stats", get: (d) => d.rx_mbps },
  fb:        { label: "Fallback PHY", unit: "Mbps", color: "#6e7681", kind: "stats", get: (d, x) => x.fb_mbps },
  p50:       { label: "Latency p50", unit: "ms", color: "#39c5cf", kind: "lqa", get: (d, x) => x.p50_lat },
  p95:       { label: "Latency p95", unit: "ms", color: "#ffa657", kind: "lqa", get: (d, x) => x.p95_lat },
  lqa:       { label: "Link score", unit: "/5", color: "#7ee787", kind: "lqa", get: (d, x) => x.lqa },
};
// axis per unit: fixed range, or auto (0 .. max seen, at least `min`)
const UNITS = {
  dBm: { lo: -100, hi: -20 }, dB: { lo: 0, hi: 60 }, "/5": { lo: 0, hi: 5 },
  "%": { lo: 0, min: 10, auto: true }, Mbps: { lo: 0, min: 100, auto: true }, ms: { lo: 0, min: 20, auto: true },
};
// each series holds [unix_ts, value]; keep 2 h so every window can be shown
const S = Object.fromEntries(Object.keys(METRICS).map(k => [k, []]));
const KEEP_S = 2 * 3600;
let windowS = 300;                 // chart window, picked with the 1m/5m/... buttons (0 = all)
let lastTs = 0;                    // newest event time (drives the replay clock)
const fmtTime = (ts) => new Date(ts * 1000).toLocaleTimeString();
const push = (arr, t, v) => {
  if (v == null || isNaN(v)) return;
  arr.push([t, v]);
  // live: keep 2 h; a replay keeps the whole run
  if (!replaying) while (arr.length && arr[0][0] < t - KEEP_S) arr.shift();
};
// per-antenna RSSI: iOS writes 0 for a receive chain that is switched off (power save, one
// spatial stream); that is no reading, not 0 dBm. Older runs still have the 0s.
function chainV(x, i) { const v = x.chains?.[i]; return v == null || v >= 0 ? null : v; }
const chainsTxt = (x) => `${x.chains.map(v => v == null || v >= 0 ? "off" : v).join(" / ")} dBm`;
function ingestMetrics(env) {
  const d = env.data, x = d.extra || {};
  for (const [k, m] of Object.entries(METRICS)) if (m.kind === env.kind) push(S[k], env.ts, m.get(d, x));
}
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const set = (id, v) => { const el = $(id); if (el) el.textContent = v; };

function paintCanvas(cv, draw) {
  // logical (CSS px) height lives in data-h; the backing store is scaled by dpr
  const dpr = window.devicePixelRatio || 1, w = cv.clientWidth;
  const h = +(cv.dataset.h || cv.getAttribute("height") || 150); cv.dataset.h = h;
  cv.width = w * dpr; cv.height = h * dpr; cv.style.height = h + "px";
  const ctx = cv.getContext("2d"); ctx.scale(dpr, dpr); ctx.clearRect(0, 0, w, h);
  draw(ctx, w, h);
}
const PAD_B = 14;                  // room for the time axis
// the window picked with 1 min / 5 min / ... (follows "now" while live)
function liveRange() {
  const now = replaying ? lastTs : Math.max(Date.now() / 1000, lastTs);
  if (windowS) return [now - windowS, now];
  let first = now;
  Object.values(S).forEach(a => { if (a.length && a[0][0] < first) first = a[0][0]; });
  if (TL.segs.length && TL.segs[0].start < first) first = TL.segs[0].start;
  if (TL.marks.length && TL.marks[0].t < first) first = TL.marks[0].t;
  return [Math.min(first, now - 60), now];
}
const timeRange = () => ZOOM || liveRange();

// ---------- zoom (Grafana style) ----------
// drag across a chart or the timeline to zoom in; pinch, Ctrl + scroll or a
// trackpad pinch zooms around the pointer; sideways scroll pans; every chart
// and the timeline share one time range. Changes animate.
let ZOOM = null;                   // [t0, t1] while zoomed, null = follow the window
const ZSTACK = [];                 // earlier ranges, for Back
let SEL = null;                    // {a, b} times while a drag selection is open
let zAnim = 0, zDone = 0, zGestureAt = 0;
const MIN_SPAN = 2;                // seconds: the deepest zoom
function clampRange(a, b) {
  if (b - a < MIN_SPAN) { const c = (a + b) / 2; a = c - MIN_SPAN / 2; b = c + MIN_SPAN / 2; }
  return [a, b];
}
function pushZoom() { ZSTACK.push(ZOOM ? ZOOM.slice() : null); if (ZSTACK.length > 50) ZSTACK.shift(); }
function animateTo(to) {           // to = [t0, t1], or null for the live window
  const from = timeRange().slice(), start = performance.now(), D = 260;
  cancelAnimationFrame(zAnim); clearTimeout(zDone);
  const finish = () => { cancelAnimationFrame(zAnim); clearTimeout(zDone); zAnim = 0; ZOOM = to ? to.slice() : null; syncZoomBar(); drawChartsNow(); };
  const step = (now) => {
    const k = Math.min(1, (now - start) / D), e = 1 - Math.pow(1 - k, 3);
    const target = to || liveRange();
    ZOOM = [from[0] + (target[0] - from[0]) * e, from[1] + (target[1] - from[1]) * e];
    drawChartsNow();
    if (k < 1) zAnim = requestAnimationFrame(step); else finish();
  };
  zAnim = requestAnimationFrame(step);
  zDone = setTimeout(finish, D + 120);      // a hidden tab gets no animation frames
}
function zoomTo(r) { pushZoom(); animateTo(r ? clampRange(r[0], r[1]) : null); }
function zoomBack() { if (ZSTACK.length) animateTo(ZSTACK.pop()); else animateTo(null); }
function zoomOut() {
  const [a, b] = timeRange(), c = (a + b) / 2, sp = (b - a) * 2, L = liveRange();
  if (!ZOOM) return;
  if (sp >= L[1] - L[0] && windowS) { zoomTo(null); return; }
  zoomTo([c - sp / 2, c + sp / 2]);
}
// immediate change for continuous gestures (pinch, wheel); one Back step per gesture
function zoomNow(a, b) {
  if (performance.now() - zGestureAt > 600) pushZoom();
  zGestureAt = performance.now();
  cancelAnimationFrame(zAnim); zAnim = 0;
  ZOOM = clampRange(a, b); syncZoomBar(); redrawSoon();
}
function syncZoomBar() {
  const bar = $("zoombar"); if (!bar) return;
  bar.hidden = !ZOOM;
  if (ZOOM) set("zoom-txt", `${fmtTime(ZOOM[0])} to ${fmtTime(ZOOM[1])} (${dur(ZOOM[1] - ZOOM[0])})`);
  $("btn-zback").disabled = !ZSTACK.length;
}
let rsFrame = 0;
const redrawSoon = () => { if (!rsFrame) rsFrame = requestAnimationFrame(() => { rsFrame = 0; drawChartsNow(); }); };
function selection(ctx, w, h, t0, t1) {
  if (!SEL) return;
  const xa = ((Math.min(SEL.a, SEL.b) - t0) / (t1 - t0)) * w, xb = ((Math.max(SEL.a, SEL.b) - t0) / (t1 - t0)) * w;
  ctx.fillStyle = "rgba(88,166,255,.16)"; ctx.fillRect(xa, 0, xb - xa, h - PAD_B);
  ctx.strokeStyle = "rgba(88,166,255,.8)"; ctx.lineWidth = 1;
  ctx.beginPath(); ctx.moveTo(xa + .5, 0); ctx.lineTo(xa + .5, h - PAD_B); ctx.moveTo(xb - .5, 0); ctx.lineTo(xb - .5, h - PAD_B); ctx.stroke();
  ctx.fillStyle = "#e6edf3"; ctx.font = "11px sans-serif"; ctx.textBaseline = "alphabetic";
  ctx.fillText(dur(Math.abs(SEL.b - SEL.a)), Math.min(w - 50, xa + 4), 13);
}
// first index with time >= t (binary search; series are in time order)
function lowerIdx(a, t) { let lo = 0, hi = a.length; while (lo < hi) { const m = (lo + hi) >> 1; if (a[m][0] < t) lo = m + 1; else hi = m; } return lo; }
const GAP_S = 30;                  // break the line across gaps (phone unplugged, log quiet)
function line(ctx, w, h, s, lo, hi, color, t0, t1) {
  const ph = h - PAD_B, span = t1 - t0;
  if (!s.length || span <= 0) return;
  const i0 = Math.max(0, lowerIdx(s, t0) - 1), i1 = Math.min(s.length - 1, lowerIdx(s, t1));
  const X = (t) => ((t - t0) / span) * w, Y = (v) => ph - ((Math.max(lo, Math.min(hi, v)) - lo) / (hi - lo)) * ph;
  const n = i1 - i0 + 1, segs = [];
  let seg = null, prevT = null;
  const add = (t, x, y) => { if (prevT === null || t - prevT > GAP_S) { seg = []; segs.push(seg); } seg.push([x, y]); prevT = t; };
  if (n > w * 1.5) {
    // more samples than pixels: first / min / max / last per pixel column keeps every spike
    let col = null, c = null;
    const flush = () => { if (!c) return; add(c.tf, col, Y(c.f)); if (c.mn !== c.f) add(c.tf, col, Y(c.mn)); if (c.mx !== c.mn) add(c.tf, col, Y(c.mx)); add(c.tl, col, Y(c.l)); };
    for (let i = i0; i <= i1; i++) {
      const [t, v] = s[i], x = Math.round(X(t));
      if (x !== col || (c && t - c.tl > GAP_S)) { flush(); col = x; c = { f: v, l: v, mn: v, mx: v, tf: t, tl: t }; }
      else { c.l = v; c.tl = t; if (v < c.mn) c.mn = v; if (v > c.mx) c.mx = v; }
    }
    flush();
  } else for (let i = i0; i <= i1; i++) add(s[i][0], X(s[i][0]), Y(s[i][1]));
  ctx.save(); ctx.lineJoin = "round"; ctx.lineCap = "round";
  // soft fill under the line, then the line
  const grad = ctx.createLinearGradient(0, 0, 0, ph);
  grad.addColorStop(0, color + "30"); grad.addColorStop(1, color + "00");
  for (const g of segs) {
    if (g.length < 2) continue;
    ctx.beginPath(); ctx.moveTo(g[0][0], ph); g.forEach(([x, y]) => ctx.lineTo(x, y)); ctx.lineTo(g[g.length - 1][0], ph); ctx.closePath();
    ctx.fillStyle = grad; ctx.globalAlpha = 0.6; ctx.fill(); ctx.globalAlpha = 1;
  }
  ctx.strokeStyle = color; ctx.lineWidth = 1.6;
  for (const g of segs) { ctx.beginPath(); g.forEach(([x, y], j) => j ? ctx.lineTo(x, y) : ctx.moveTo(x, y)); ctx.stroke(); }
  // zoomed in far enough to tell samples apart: show each one
  if (n > 0 && w / n > 9) {
    ctx.fillStyle = color;
    for (const g of segs) for (const [x, y] of g) { ctx.beginPath(); ctx.arc(x, y, g.length === 1 ? 3 : 2.2, 0, 7); ctx.fill(); }
  } else for (const g of segs) if (g.length === 1) { ctx.fillStyle = color; ctx.beginPath(); ctx.arc(g[0][0], g[0][1], 2.5, 0, 7); ctx.fill(); }
  ctx.restore();
}
// value grid (lo < hi) plus time axis; the timeline calls it with lo > hi for the time axis only
function grid(ctx, w, h, lo, hi, step, unit, t0, t1) {
  const ph = h - PAD_B;
  ctx.strokeStyle = getColor("--line"); ctx.fillStyle = getColor("--mut"); ctx.lineWidth = 1; ctx.font = "10px sans-serif";
  for (let v = Math.ceil(lo / step) * step; v <= hi; v += step) {
    const y = ph - ((v - lo) / (hi - lo)) * ph;
    ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(w, y); ctx.stroke(); ctx.fillText(v + unit, 2, y < 12 ? y + 11 : y - 2);
  }
  // time axis: ~5 ticks on round seconds / minutes
  const span = t1 - t0;
  const tick = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 14400].find(x => span / x <= Math.max(3, Math.min(8, w / 90))) || 21600;
  for (let t = Math.ceil(t0 / tick) * tick; t <= t1; t += tick) {
    const x = ((t - t0) / span) * w;
    ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, ph); ctx.stroke();
    const d = new Date(t * 1000);
    const lab = tick < 60 ? d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" })
                          : d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    ctx.textBaseline = "alphabetic"; ctx.fillText(lab, Math.min(w - 50, Math.max(0, x - 22)), h - 2);
  }
}
function niceStep(span) {
  const raw = span / 4, p = 10 ** Math.floor(Math.log10(raw)), n = raw / p;
  return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 2.5 ? 2.5 : n <= 5 ? 5 : 10) * p;
}
function scaleFor(unit, keys, t0, t1 = Infinity) {
  const u = UNITS[unit] || { lo: 0, min: 1, auto: true };
  if (!u.auto) return { unit, lo: u.lo, hi: u.hi, step: niceStep(u.hi - u.lo) };
  let m = u.min;
  for (const k of keys) for (let i = lowerIdx(S[k], t0); i < S[k].length && S[k][i][0] <= t1; i++) if (S[k][i][1] > m) m = S[k][i][1];
  const step = niceStep(m * 1.1), hi = Math.ceil((m * 1.1) / step) * step;
  if (unit === "%" && hi > 100 && m <= 100) return { unit, lo: u.lo, hi: 100, step: 25 };   // a percentage tops out at 100
  return { unit, lo: u.lo, hi, step };
}
// right-hand axis labels (second unit on a chart); the left axis draws through grid()
function rightAxis(ctx, w, h, a) {
  const ph = h - PAD_B;
  ctx.fillStyle = getColor("--mut"); ctx.font = "10px sans-serif"; ctx.textAlign = "right";
  for (let v = Math.ceil(a.lo / a.step) * a.step; v <= a.hi; v += a.step) {
    const y = ph - ((v - a.lo) / (a.hi - a.lo)) * ph;
    ctx.fillText(+v.toFixed(1) + a.unit, w - 2, y < 12 ? y + 11 : y - 2);
  }
  ctx.textAlign = "left";
}
// last sample at or before t, if it is recent enough to still describe t
function valueAt(k, t) {
  const a = S[k]; let lo = 0, hi = a.length - 1, best = -1;
  while (lo <= hi) { const mid = (lo + hi) >> 1; if (a[mid][0] <= t) { best = mid; lo = mid + 1; } else hi = mid - 1; }
  if (best < 0) return a.length && a[0][0] - t < 3 ? a[0] : null;
  return t - a[best][0] <= 12 ? a[best] : null;
}
const fmtV = (v, unit) => unit === "Mbps" || unit === "ms" || unit.startsWith("dB") ? `${Math.round(v)} ${unit}`
  : unit === "%" ? `${v < 10 ? +v.toFixed(1) : Math.round(v)}%` : `${+v.toFixed(1)}${unit}`;
const segAt = (t) => { for (let i = TL.segs.length - 1; i >= 0; i--) { const s = TL.segs[i]; if (t >= s.start && (t <= s.end || s === TL.cur)) return s; } return null; };

// ---------- chart panels: configurable, saved in the browser ----------
const DEFAULT_CHARTS = [
  { series: ["rssi", "snr"], hidden: [] },
  { series: ["cca", "bcn", "tx_retry"], hidden: [] },
  { series: ["tx", "rx", "cca"], hidden: [] },
];
// the charts of the Full layout: Wide, with six charts two per row
const FULL_CHARTS = [
  { series: ["rssi", "snr"] }, { series: ["chain0", "chain1"] },
  { series: ["tx", "rx", "cca"] }, { series: ["cca", "bcn", "tx_retry"] },
  { series: ["cca_self", "cca_intf", "cca_other"] }, { series: ["p50", "p95", "lqa"] },
];
const CHART_KEY = "rl.charts.v1";
// each chart keeps an id, so the layout remembers where it goes
const newId = () => "c" + Math.random().toString(36).slice(2, 8);
let CHARTS = loadCharts();
function loadCharts() {
  try {
    const c = JSON.parse(localStorage.getItem(CHART_KEY));
    if (Array.isArray(c) && c.length) return c.map(x => ({ id: x.id || newId(), series: x.series.filter(k => METRICS[k]), hidden: (x.hidden || []).filter(k => METRICS[k]) }));
  } catch (e) { /* fall back to defaults */ }
  return DEFAULT_CHARTS.map(c => ({ id: newId(), series: [...c.series], hidden: [...c.hidden] }));
}
const saveCharts = () => { localStorage.setItem(CHART_KEY, JSON.stringify(CHARTS.map(c => ({ id: c.id, series: c.series, hidden: c.hidden })))); pushSetup(); };
const unitsOf = (c) => [...new Set(c.series.map(k => METRICS[k].unit))];
const shown = (c) => c.series.filter(k => !c.hidden.includes(k));
function chartsChanged() { saveCharts(); buildCharts(); }

function buildCharts() {
  const box = $("charts"); if (!box) return;
  box.innerHTML = "";
  CHARTS.forEach((c, i) => {
    const units = unitsOf(c);
    const opts = Object.entries(METRICS).filter(([k]) => !c.series.includes(k)).map(([k, m]) => {
      const fits = units.length < 2 || units.includes(m.unit);
      return `<option value="${k}"${fits ? "" : " disabled"}>${m.label} (${m.unit})${fits ? "" : ", 2 axes in use"}</option>`;
    }).join("");
    const f = document.createElement("figure"); f.className = "chart"; f.dataset.panel = c.id;
    f.innerHTML = `<figcaption>`
      + c.series.map(k => `<span class="chip${c.hidden.includes(k) ? " off" : ""}" data-k="${k}" title="Click to show / hide">`
        + `<i style="background:${METRICS[k].color}"></i>${METRICS[k].label}<b></b><u data-rm="${k}" title="Remove from chart">&times;</u></span>`).join("")
      + `<select class="add" title="Add a metric to this chart"><option value="">+ metric</option>${opts}</select>`
      + `<button class="rmchart" title="Remove chart">&times;</button>`
      + `<button class="expand" title="Full screen (or double-tap the chart)">${FULL && FULL.i === i ? "Close" : "&#x2922;"}</button></figcaption>`
      + `<div class="cwrap"><canvas height="160"></canvas><div class="ctip" hidden></div></div>`;
    f.querySelectorAll(".chip").forEach(ch => ch.onclick = (e) => {
      const k = ch.dataset.k;
      if (e.target.dataset.rm) { c.series = c.series.filter(x => x !== k); c.hidden = c.hidden.filter(x => x !== k); }
      else c.hidden = c.hidden.includes(k) ? c.hidden.filter(x => x !== k) : [...c.hidden, k];
      chartsChanged();
    });
    f.querySelector(".add").onchange = (e) => { if (e.target.value) { c.series.push(e.target.value); chartsChanged(); } };
    f.querySelector(".rmchart").onclick = () => { if (FULL) closeFull(); CHARTS.splice(i, 1); chartsChanged(); };
    f.querySelector(".expand").onclick = () => toggleFull({ i });
    const cv = f.querySelector("canvas");
    wirePointer(cv, i, () => toggleFull({ i }));
    box.appendChild(f);
    if (FULL && FULL.i === i) markFull(f);
    c.el = f; c.cv = cv; c.tip = f.querySelector(".ctip");
  });
  syncTiles();
  if (typeof Layout !== "undefined") Layout.afterBuild();      // size the new panels
  drawChartsNow();
}
function addChart() { CHARTS.push({ id: newId(), series: [], hidden: [] }); chartsChanged(); }
// a fresh set of charts (new ids), saved; the caller builds them
function setCharts(set) { CHARTS = set.map(c => ({ id: newId(), series: [...c.series], hidden: [] })); saveCharts(); }
// back to the charts of the layout in use: the Full layout has its own six
function resetCharts() { setCharts(Layout.name() === "full" ? FULL_CHARTS : DEFAULT_CHARTS); buildCharts(); }

// tiles: click to show / hide that metric; if no chart has it, add it where its unit fits
function toggleMetric(k) {
  const has = CHARTS.filter(c => c.series.includes(k));
  if (has.some(c => !c.hidden.includes(k))) has.forEach(c => { if (!c.hidden.includes(k)) c.hidden.push(k); });
  else if (has.length) has.forEach(c => { c.hidden = c.hidden.filter(x => x !== k); });
  else {
    const u = METRICS[k].unit;
    const c = CHARTS.find(c => unitsOf(c).includes(u)) || CHARTS.find(c => unitsOf(c).length < 2);
    if (c) c.series.push(k); else CHARTS.push({ id: newId(), series: [k], hidden: [] });
  }
  chartsChanged();
}
function syncTiles() {
  document.querySelectorAll(".tile[data-m]").forEach(el => {
    const k = el.dataset.m, on = CHARTS.some(c => shown(c).includes(k));
    el.classList.toggle("plotted", on);
    el.style.borderTopColor = on ? METRICS[k].color : "";
  });
}

// ---------- full screen: one chart (or the timeline) fills the screen ----------
// FULL = { i: chart index } or { tl: true }; browser Back / Esc / Close returns
let FULL = null;
const fullFig = () => FULL ? (FULL.tl ? document.querySelector(".tl figure") : CHARTS[FULL.i]?.el) : null;
function markFull(fig) {
  fig.classList.add("full"); document.body.classList.add("has-full");
  const b = fig.querySelector(".expand"); if (b) b.textContent = "Close";
  sizeFull(fig);
}
function sizeFull(fig) {
  const cv = fig.querySelector("canvas");
  if (!cv.dataset.h0) cv.dataset.h0 = cv.dataset.h || cv.getAttribute("height");
  const cs = getComputedStyle(fig);
  const pad = parseFloat(cs.paddingTop) + parseFloat(cs.paddingBottom);
  const room = Math.floor(window.innerHeight - fig.querySelector("figcaption").offsetHeight - pad - 8 - (FULL.tl ? 90 : 0));
  cv.dataset.h = FULL.tl ? Math.max(168, Math.min(420, room)) : Math.max(180, room);
}
function toggleFull(target) {
  if (FULL) { closeFull(); return; }
  FULL = target;
  const fig = fullFig(); if (!fig) { FULL = null; return; }
  markFull(fig);
  history.pushState({ full: 1 }, "");
  drawChartsNow();
}
function closeFull(fromHistory) {
  const fig = fullFig();
  if (fig) {
    fig.classList.remove("full");
    const cv = fig.querySelector("canvas");
    if (cv.dataset.h0) { cv.dataset.h = cv.dataset.h0; delete cv.dataset.h0; }
    const b = fig.querySelector(".expand"); if (b) b.innerHTML = "&#x2922;";
  }
  document.body.classList.remove("has-full");
  FULL = null;
  if (!fromHistory && history.state && history.state.full) history.back();
  if (typeof Layout !== "undefined") Layout.apply(false);     // back to its panel size
  drawChartsNow();
}
window.addEventListener("popstate", () => { if (FULL) closeFull(true); });
window.addEventListener("keydown", (e) => { if (e.key === "Escape" && FULL) closeFull(); });

// mouse and touch: hover follows the pointer, a finger drag scrubs the time
// axis, double-tap opens / closes full screen
function wirePointer(cv, chart, onDouble) {
  let lastTap = 0, drag = null, pinch = null;
  const touches = new Map();
  const tAt = (x) => { const [t0, t1] = timeRange(); return t0 + (x / cv.clientWidth) * (t1 - t0); };
  const relX = (e) => e.clientX - cv.getBoundingClientRect().left;
  cv.addEventListener("pointerdown", (e) => {
    if (e.pointerType === "mouse") {
      if (e.button !== 0) return;
      drag = { x0: relX(e) }; SEL = null;
      cv.setPointerCapture(e.pointerId);
    } else {
      touches.set(e.pointerId, relX(e));
      if (touches.size === 2) {
        const [a, b] = [...touches.values()];
        pinch = { d0: Math.max(20, Math.abs(a - b)), m0: (a + b) / 2, r0: timeRange().slice() };
        setHover(null); return;
      }
    }
    setHover(e, cv, chart);
  });
  cv.addEventListener("pointermove", (e) => {
    if (e.pointerType !== "mouse" && touches.has(e.pointerId)) {
      touches.set(e.pointerId, relX(e));
      if (pinch && touches.size === 2) {
        const [a, b] = [...touches.values()], w = cv.clientWidth;
        const d = Math.max(20, Math.abs(a - b)), m = (a + b) / 2;
        const sp0 = pinch.r0[1] - pinch.r0[0], sp = sp0 * (pinch.d0 / d);
        const tc = pinch.r0[0] + (pinch.m0 / w) * sp0;     // time under the fingers at the start
        const t0 = tc - (m / w) * sp;
        zoomNow(t0, t0 + sp);
        return;
      }
    }
    if (drag && Math.abs(relX(e) - drag.x0) > 4) {
      SEL = { a: tAt(drag.x0), b: tAt(relX(e)) };
      cv.style.cursor = "col-resize";
    }
    setHover(e, cv, chart);
  });
  const end = (e) => {
    if (e.pointerType === "mouse") {
      cv.style.cursor = "";
      if (drag && SEL && Math.abs(relX(e) - drag.x0) > 6) { const r = [Math.min(SEL.a, SEL.b), Math.max(SEL.a, SEL.b)]; SEL = null; drag = null; zoomTo(r); return; }
      drag = null; SEL = null; return;
    }
    touches.delete(e.pointerId);
    if (touches.size < 2 && pinch) { pinch = null; lastTap = 0; return; }
    if (e.type !== "pointerup") return;
    const t = Date.now();
    if (t - lastTap < 320) { lastTap = 0; onDouble(); } else lastTap = t;
  };
  cv.addEventListener("pointerup", end);
  cv.addEventListener("pointercancel", end);
  cv.addEventListener("pointerleave", (e) => { if (e.pointerType === "mouse" && !drag) setHover(null); });
  cv.addEventListener("dblclick", (e) => { e.preventDefault(); onDouble(); });
  // Ctrl / Cmd + wheel or a trackpad pinch: zoom around the pointer; sideways scroll: pan
  cv.addEventListener("wheel", (e) => {
    const [t0, t1] = timeRange(), w = cv.clientWidth, x = relX(e), sp = t1 - t0;
    if (e.ctrlKey || e.metaKey) {
      e.preventDefault();
      const k = Math.exp(Math.max(-1, Math.min(1, e.deltaY * 0.01))), tc = t0 + (x / w) * sp;
      zoomNow(tc - (tc - t0) * k, tc + (t1 - tc) * k);
    } else if (Math.abs(e.deltaX) > Math.abs(e.deltaY) && Math.abs(e.deltaX) > 1) {
      e.preventDefault();
      const dt = (e.deltaX / w) * sp; zoomNow(t0 + dt, t1 + dt);
    }
  }, { passive: false });
}
// a touch outside the charts clears the sticky crosshair
document.addEventListener("pointerdown", (e) => {
  if (HOVER && e.pointerType !== "mouse" && !e.target.closest("canvas")) setHover(null);
});

// ---------- shared hover (one crosshair across every chart and the timeline) ----------
let HOVER = null, hoverFrame = 0;
function setHover(e, cv, chart) {
  if (!e) HOVER = null;
  else {
    const r = cv.getBoundingClientRect(), [t0, t1] = timeRange();
    HOVER = { t: t0 + ((e.clientX - r.left) / r.width) * (t1 - t0), chart, x: e.clientX - r.left, y: e.clientY - r.top, w: r.width };
  }
  if (!hoverFrame) hoverFrame = requestAnimationFrame(() => { hoverFrame = 0; drawChartsNow(); });
}
const TIP_EXTRA = ["rssi", "snr", "cca", "bcn", "tx_retry", "tx", "p95"];
function showTip(c, i) {
  if (!HOVER || HOVER.chart !== i) { c.tip.hidden = true; return; }
  const t = HOVER.t, sg = segAt(t);
  const rows = shown(c).map(k => {
    const p = valueAt(k, t), m = METRICS[k];
    return `<div class="row"><i style="background:${m.color}"></i>${m.label}<b>${p ? fmtV(p[1], m.unit) : "-"}</b></div>`;
  }).join("");
  const other = TIP_EXTRA.filter(k => !shown(c).includes(k)).map(k => {
    const p = valueAt(k, t); return p ? `${METRICS[k].label} ${fmtV(p[1], METRICS[k].unit)}` : null;
  }).filter(Boolean).join(", ");
  c.tip.innerHTML = `<div class="tt">${fmtTime(t)}</div>`
    + (sg ? `<div class="ap"><i style="background:${apColor(sg.bssid)}"></i>${esc(sg.ssid || "?")} ${shortMac(sg.bssid)}, ${sg.band ?? "?"}G ch${sg.channel ?? "?"}</div>` : "")
    + rows + (other ? `<div class="oth">${other}</div>` : "");
  c.tip.hidden = false;
  const tw = c.tip.offsetWidth;
  c.tip.style.left = Math.max(0, HOVER.x + 14 + tw > HOVER.w ? HOVER.x - tw - 14 : HOVER.x + 14) + "px";
  c.tip.style.top = Math.max(0, HOVER.y - 20) + "px";
}
function crosshair(ctx, w, h, t0, t1) {
  if (!HOVER || HOVER.t < t0 || HOVER.t > t1) return null;
  const x = ((HOVER.t - t0) / (t1 - t0)) * w;
  ctx.strokeStyle = "rgba(230,237,243,.5)"; ctx.setLineDash([3, 3]); ctx.lineWidth = 1;
  ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, h - PAD_B); ctx.stroke(); ctx.setLineDash([]);
  return x;
}

function drawChart(c, i, t0, t1) {
  const units = unitsOf(c), vis = shown(c);
  const axes = units.map(u => scaleFor(u, vis.filter(k => METRICS[k].unit === u), t0, t1));
  paintCanvas(c.cv, (ctx, w, h) => {
    if (!axes.length) {
      grid(ctx, w, h, 1, 0, 1, "", t0, t1);
      ctx.fillStyle = getColor("--mut"); ctx.font = "12px sans-serif"; ctx.fillText("Add a metric with + metric", 12, 24);
    } else {
      grid(ctx, w, h, axes[0].lo, axes[0].hi, axes[0].step, axes[0].unit === "%" ? "%" : "", t0, t1);
      if (axes[1]) rightAxis(ctx, w, h, axes[1]);
    }
    for (const k of vis) { const a = axes[units.indexOf(METRICS[k].unit)]; line(ctx, w, h, S[k], a.lo, a.hi, METRICS[k].color, t0, t1); }
    selection(ctx, w, h, t0, t1);
    const x = crosshair(ctx, w, h, t0, t1);
    if (x != null) for (const k of vis) {
      const p = valueAt(k, HOVER.t); if (!p) continue;
      const a = axes[units.indexOf(METRICS[k].unit)], ph = h - PAD_B;
      const y = ph - ((Math.max(a.lo, Math.min(a.hi, p[1])) - a.lo) / (a.hi - a.lo)) * ph;
      ctx.fillStyle = METRICS[k].color; ctx.beginPath(); ctx.arc(x, y, 3.5, 0, 7); ctx.fill();
    }
  });
  // legend chips show the value at the cursor, or the latest value
  c.el.querySelectorAll(".chip").forEach(ch => {
    const k = ch.dataset.k, a = S[k];
    const p = HOVER ? valueAt(k, HOVER.t) : a[a.length - 1];
    const b = ch.querySelector("b");
    b.textContent = p ? fmtV(p[1], METRICS[k].unit) : "";
    // the chip keeps the width of its widest value, so the caption does not wrap back and forth while hovering
    const n = b.textContent.length;
    if (n > (+b.dataset.n || 0)) { b.dataset.n = n; b.style.minWidth = n + "ch"; }
  });
  showTip(c, i);
}
function drawChartsNow() {
  const [t0, t1] = timeRange();
  CHARTS.forEach((c, i) => { if (c.cv) drawChart(c, i, t0, t1); });
  drawTimeline(t0, t1);
}
let chartTimer = null;
function redrawCharts() {            // coalesce: many events arrive per second
  if (chartTimer) return;
  chartTimer = setTimeout(() => { chartTimer = null; drawChartsNow(); }, 200);
}
function setWindow(sec) {
  windowS = sec;
  document.querySelectorAll(".win[data-s]").forEach(b => b.classList.toggle("on", +b.dataset.s === sec));
  redrawCharts();
}

// ---------- roam timeline (Grafana-style state lanes) ----------
// segs: one per stay on a BSSID; marks: roams, joins, link drops
const TL = { segs: [], cur: null, marks: [], colors: new Map(), hit: [] };
const AP_PALETTE = ["#58a6ff", "#3fb950", "#d29922", "#bc8cff", "#f778ba", "#39c5cf", "#e3b341", "#ff7b72", "#7ee787", "#a5d6ff"];
const BAND_COLOR = { "2.4": "#d29922", "5": "#58a6ff", "6": "#bc8cff" };
const apColor = (b) => {
  if (!TL.colors.has(b)) TL.colors.set(b, AP_PALETTE[TL.colors.size % AP_PALETTE.length]);
  return TL.colors.get(b);
};
const dur = (s) => s < 60 ? `${Math.round(s)} s` : s < 3600 ? `${Math.floor(s / 60)} m ${Math.round(s % 60)} s` : `${Math.floor(s / 3600)} h ${Math.round((s % 3600) / 60)} m`;
const shortMac = (b) => b ? b.slice(-8) : "?";

function tlFeed(env) {
  const d = env.data, x = d.extra || {}, k = env.kind, t = env.ts;
  if (!t) return;
  const cur = TL.cur;
  if (cur && t > cur.end) cur.end = t;
  if (k === "link_state" && ["DEAUTH", "LINK_DOWN"].includes(x.state)) {
    if (cur) { cur.end = t; TL.cur = null; }
    if (x.state === "LINK_DOWN") TL.marks.push({ t, type: "down", text: "link down", env });
    return;
  }
  if (["bss", "assoc", "roam_done"].includes(k) && d.bssid && !d.bssid.startsWith("00:00")) {
    if (!cur || cur.bssid !== d.bssid) {
      if (cur) cur.end = t;
      TL.cur = { bssid: d.bssid, ssid: d.ssid, channel: d.channel, band: d.band, width: d.width_mhz,
                 start: t, end: t, via: k === "roam_done" ? env : null };
      TL.segs.push(TL.cur);
      if (TL.segs.length > 5000) TL.segs.shift();
    } else {
      if (d.ssid) cur.ssid = d.ssid;
      if (d.channel) cur.channel = d.channel;
      if (d.band) cur.band = d.band;
      if (d.width_mhz) cur.width = d.width_mhz;
    }
  } else if ((k === "stats" || k === "rssi") && cur) {
    // channel / band / SSID updates for the AP we are on (these lines carry no BSSID)
    if (d.channel) cur.channel = d.channel;
    if (d.band) cur.band = d.band;
    if (d.width_mhz) cur.width = d.width_mhz;
    if (k === "stats" && d.ssid && !cur.ssid) cur.ssid = d.ssid;
  }
  if (k === "roam_done") {
    TL.marks.push({ t, type: "roam", env,
      text: x.roam_ms != null ? `${x.roam_ms} ms ${x.reason_text || REASONS[d.reason] || ""}`.trim() : "roam" });
  } else if (k === "join") TL.marks.push({ t, type: "join", text: `join ${d.ssid}`, env });
  if (TL.marks.length > 5000) TL.marks.shift();
}

function avgRssi(a, b) {
  let n = 0, sum = 0;
  for (const [t, v] of S.rssi) if (t >= a && t <= b) { n++; sum += v; }
  return n ? Math.round(sum / n) : null;
}

function drawTimeline(t0, t1) {
  const cv = $("c-tl"); if (!cv) return;
  const nowEnd = replaying ? lastTs : Math.max(Date.now() / 1000, lastTs);
  TL.hit = [];
  paintCanvas(cv, (ctx, w, h) => {
    const X = (t) => ((t - t0) / (t1 - t0)) * w;
    // lanes scale with the canvas (taller in full screen); base layout is for 168 px
    const k = (h - PAD_B) / 154;
    const rows = [{ y: 4, h: 40, name: "AP" }, { y: 48, h: 24, name: "Band" }, { y: 76, h: 22, name: "RSSI" }, { y: 102, h: 48, name: "Events" }]
      .map(r => ({ ...r, y: Math.round(r.y * k), h: Math.round(r.h * k) }));
    ctx.font = "12px sans-serif"; ctx.textBaseline = "middle";
    // lane backgrounds
    rows.forEach(r => { ctx.fillStyle = getColor("--bg"); ctx.fillRect(0, r.y, w, r.h); });
    // AP + band lanes
    for (const sg of TL.segs) {
      const end = sg === TL.cur ? nowEnd : sg.end;
      if (end < t0 || sg.start > t1) continue;
      const xa = Math.max(0, X(sg.start)), xb = Math.min(w, X(end)), sw = Math.max(1.5, xb - xa);
      ctx.fillStyle = apColor(sg.bssid); ctx.globalAlpha = 0.85;
      ctx.fillRect(xa, rows[0].y, sw, rows[0].h);
      ctx.fillStyle = BAND_COLOR[sg.band] || "#8b949e"; ctx.globalAlpha = 0.6;
      ctx.fillRect(xa, rows[1].y, sw, rows[1].h);
      ctx.globalAlpha = 1;
      // labels clipped to the bar
      const lab = `${sg.ssid || ""} ${shortMac(sg.bssid)}`.trim(), lab2 = sg.channel ? `${sg.band || "?"}G ch${sg.channel}${sg.width ? "/" + sg.width : ""}` : "";
      ctx.save(); ctx.beginPath(); ctx.rect(xa, 0, sw - 2, h); ctx.clip();
      // wide bar (zoomed in): name on top, time on the AP and average RSSI below
      ctx.fillStyle = "#0d1117"; ctx.font = "600 12px sans-serif";
      if (sw > 150 && rows[0].h >= 34) {
        ctx.fillText(lab, xa + 6, rows[0].y + rows[0].h * 0.32);
        const a = avgRssi(sg.start, end);
        ctx.font = "11px sans-serif"; ctx.fillText(`${dur(end - sg.start)}${a != null ? `, avg ${a} dBm` : ""}`, xa + 6, rows[0].y + rows[0].h * 0.72);
      } else ctx.fillText(lab, xa + 5, rows[0].y + rows[0].h / 2);
      ctx.font = "11px sans-serif"; ctx.fillStyle = "#e6edf3"; ctx.fillText(lab2, xa + 5, rows[1].y + rows[1].h / 2);
      ctx.restore();
      TL.hit.push({ x0: xa, x1: xa + sw, y0: rows[0].y, y1: rows[1].y + rows[1].h, seg: sg, end });
    }
    // RSSI lane: signal strength as a colour strip (green strong, red weak)
    {
      const s = S.rssi, i0 = Math.max(0, lowerIdx(s, t0) - 1);
      for (let i = i0; i < s.length && s[i][0] <= t1; i++) {
        const nx = s[i + 1] && s[i + 1][0] - s[i][0] <= GAP_S ? s[i + 1][0] : s[i][0] + 2;
        const xa = Math.max(0, X(s[i][0])), xb = Math.min(w, X(nx));
        if (xb < 0 || xa > w) continue;
        ctx.fillStyle = rssiColor(s[i][1]); ctx.fillRect(xa, rows[2].y, Math.max(1, xb - xa + 0.5), rows[2].h);
      }
      TL.hit.push({ x0: 0, x1: w, y0: rows[2].y, y1: rows[2].y + rows[2].h, rssi: true });
    }
    // events lane
    const ER = rows[3], ry = ER.y + ER.h / 2, mk = Math.max(6, Math.min(9, ER.h / 6));
    const vis = TL.marks.filter(m => m.t >= t0 && m.t <= t1);
    let labelEnd = -1;
    for (const [i, m] of vis.entries()) {
      if (m.t < t0 || m.t > t1) continue;
      const x = X(m.t);
      ctx.strokeStyle = getColor("--line"); ctx.beginPath(); ctx.moveTo(x, rows[0].y); ctx.lineTo(x, rows[2].y + rows[2].h); ctx.stroke();
      if (m.type === "roam") {
        ctx.fillStyle = getColor("--ok"); ctx.beginPath(); ctx.moveTo(x, ry - mk); ctx.lineTo(x + mk * .85, ry + mk * .8); ctx.lineTo(x - mk * .85, ry + mk * .8); ctx.closePath(); ctx.fill();
      } else if (m.type === "join") {
        ctx.fillStyle = getColor("--alt"); ctx.fillRect(x - mk * .7, ry - mk * .7, mk * 1.4, mk * 1.4);
      } else {
        ctx.strokeStyle = getColor("--bad"); ctx.lineWidth = 2.2; const q = mk * .7; ctx.beginPath(); ctx.moveTo(x - q, ry - q); ctx.lineTo(x + q, ry + q); ctx.moveTo(x + q, ry - q); ctx.lineTo(x - q, ry + q); ctx.stroke(); ctx.lineWidth = 1;
      }
      // label only if it fits before the next mark and after the previous label
      const next = vis[i + 1] ? X(vis[i + 1].t) - 10 : w - 56;
      ctx.font = "11px sans-serif";
      const tw = ctx.measureText(m.text).width;
      if (x + mk + 4 > labelEnd && x + mk + 4 + tw < next) {
        ctx.fillStyle = getColor("--fg"); ctx.fillText(m.text, x + mk + 4, ry); labelEnd = x + mk + 4 + tw + 4;
      }
      TL.hit.push({ x0: x - mk - 1, x1: x + mk + 1, y0: ER.y, y1: ER.y + ER.h, mark: m });
    }
    // lane names
    ctx.fillStyle = getColor("--mut"); ctx.font = "10px sans-serif";
    rows.forEach(r => {
      const tw = ctx.measureText(r.name).width;
      ctx.fillStyle = "#0d1117b0"; ctx.fillRect(w - tw - 10, r.y + r.h / 2 - 7, tw + 8, 14);
      ctx.fillStyle = getColor("--mut"); ctx.fillText(r.name, w - tw - 6, r.y + r.h / 2);
    });
    // time axis
    grid(ctx, w, h, 1, 0, 1, "", t0, t1);
    selection(ctx, w, h, t0, t1);
    crosshair(ctx, w, h, t0, t1);
  });
  drawTlSummary();
}

function drawTlSummary() {
  const el = $("tl-summary"); if (!el) return;
  const nowEnd = replaying ? lastTs : Math.max(Date.now() / 1000, lastTs);
  const by = new Map();
  for (const sg of TL.segs) {
    const end = sg === TL.cur ? nowEnd : sg.end, s = by.get(sg.bssid) || { sg, time: 0, visits: 0, n: 0, sum: 0 };
    s.time += Math.max(0, end - sg.start); s.visits++; s.sg = sg;
    for (const [t, v] of S.rssi) if (t >= sg.start && t <= end) { s.n++; s.sum += v; }
    by.set(sg.bssid, s);
  }
  const total = [...by.values()].reduce((a, s) => a + s.time, 0) || 1;
  const roamsN = TL.marks.filter(m => m.type === "roam").length;
  const rt = TL.marks.filter(m => m.type === "roam" && m.env.data.extra?.roam_ms != null).map(m => m.env.data.extra.roam_ms);
  el.innerHTML = [...by.values()].sort((a, b) => b.time - a.time).map(s => {
    const g = s.sg;
    return `<span class="ap"><i style="background:${apColor(g.bssid)}"></i><b>${esc(g.ssid || "?")}</b> ${esc(g.bssid)} ${g.band ? g.band + "G" : ""} ch${g.channel ?? "?"}${g.width ? "/" + g.width : ""}`
      + ` <b>${dur(s.time)}</b> (${Math.round(100 * s.time / total)}%), ${s.visits} visit${s.visits > 1 ? "s" : ""}${s.n ? `, avg ${Math.round(s.sum / s.n)} dBm` : ""}</span>`;
  }).join("") + (roamsN ? `<span class="ap">${roamsN} roam${roamsN > 1 ? "s" : ""}${rt.length ? `, roam time avg ${Math.round(rt.reduce((a, b) => a + b, 0) / rt.length)} ms, max ${Math.max(...rt)} ms` : ""}</span>` : "");
}

function tlHover(e) {
  const cv = $("c-tl"), tip = $("tl-tip"), r = cv.getBoundingClientRect();
  const x = e.clientX - r.left, y = e.clientY - r.top;
  const hit = TL.hit.slice().reverse().find(h => x >= h.x0 && x <= h.x1 && y >= h.y0 && y <= h.y1);
  if (!hit) { tip.hidden = true; return; }
  let html;
  if (hit.rssi) {
    const [t0, t1] = timeRange(), t = t0 + (x / r.width) * (t1 - t0), p = valueAt("rssi", t);
    if (!p) { tip.hidden = true; return; }
    html = `${fmtTime(p[0])}<br>RSSI <b>${Math.round(p[1])} dBm</b>`;
  } else if (hit.seg) {
    const g = hit.seg, a = avgRssi(g.start, hit.end), via = g.via?.data.extra;
    html = `<b>${esc(g.ssid || "?")}</b> ${esc(g.bssid)}<br>${g.band ?? "?"} GHz ch${g.channel ?? "?"}${g.width ? "/" + g.width + " MHz" : ""}`
      + `<br>${fmtTime(g.start)} - ${g === TL.cur ? "now" : fmtTime(hit.end)} (<b>${dur(hit.end - g.start)}</b>)`
      + (a != null ? `<br>avg RSSI ${a} dBm` : "")
      + (via ? `<br>roamed in: ${esc(via.reason_text || "")} from ${esc(via.from_bssid || "?")} ch${via.from_channel ?? "?"} (${via.from_rssi ?? "?"} dBm), ${via.roam_ms ?? "?"} ms` : "");
  } else {
    html = `${fmtTime(hit.mark.t)}<br>${eventText(hit.mark.env)}`;
  }
  tip.innerHTML = html; tip.hidden = false;
  tip.style.left = Math.min(r.width - 320, Math.max(0, x + 12)) + "px"; tip.style.top = (y + 14) + "px";
}

// live: keep the time axis scrolling even between samples
setInterval(() => { if (!replaying && $("live").classList.contains("on")) redrawCharts(); }, 1000);

// RSSI -> colour (green strong, red weak)
function rssiColor(rssi) {
  if (rssi == null) return "#888";
  const t = Math.max(0, Math.min(1, (rssi + 90) / 50));
  const r = Math.round(255 * (1 - t)), g = Math.round(200 * t);
  return `rgb(${r},${g},60)`;
}

const REASONS = { 1: "Low RSSI" };
function eventText(env) {
  const d = env.data, x = d.extra || {};
  switch (env.kind) {
    case "roam_done": {
      if (x.from_bssid !== undefined || x.roam_ms !== undefined) {
        const c = (x.candidates || []).map(c => `${c.bssid} ${c.rssi ?? "?"}dBm ch${c.channel ?? "?"}${c.load != null ? " load " + c.load : ""}`).join("; ");
        return `<b>ROAM</b> ${esc(d.ssid || "")} ${esc(x.from_bssid)} ch${x.from_channel ?? "?"} (${x.from_rssi ?? "?"}) -> ${esc(d.bssid)} ch${d.channel ?? "?"} (${d.rssi ?? "?"}) `
          + `<b>${x.roam_ms ?? "?"} ms</b>, ${esc(x.reason_text || REASONS[d.reason] || "reason " + (d.reason ?? "?"))}`
          + `${x.status ? ", status " + x.status : ""}${d.snr != null ? `, SNR ${d.snr} CCA ${d.cca}%` : ""}${x.trigger_dbm != null ? `, trigger ${x.trigger_dbm}` : ""}`
          + (c ? `<br><span class="sub">candidates: ${esc(c)}</span>` : "");
      }
      return `<b>ROAM</b> ${esc(d.ssid || "")} -> ${esc(d.bssid)} ${d.rssi ?? ""} <span class="sub">${esc(d.raw || "")}</span>`;
    }
    case "roam_start": return `roam decision: ${esc(x.reason_text || "reason " + (d.reason ?? "?"))}`;
    case "roam_counters": return `roam stats: scans ${x.numroamscanattempts ?? "?"}, aborts ${x.numroamaborts ?? 0}, failed ${x.numroamoperationfailed ?? 0}, packets lost ${(x.packetslost_aqm ?? 0) + (x.packetlost_subq ?? 0)}`;
    case "roam_trigger": return `roam trigger: home ${esc(d.bssid)} at ${d.rssi} dBm (threshold ${x.trigger_dbm ?? "?"}, delta ${x.delta_db ?? "?"})`;
    case "roam_app": return `app saw BSSID change -> ${esc(d.bssid)} <span class="sub">${esc(d.raw || "")}</span>`;
    case "join": return `<b>JOIN</b> ${esc(d.ssid)} ${x.error ? "error " + x.error : "ok"}: assoc ${x.assoc_ms ?? "-"} ms, auth ${x.auth_ms ?? "-"}, link up ${x.linkup_ms ?? "-"}, IPv4 ${x.ipv4_ms ?? "-"} ms${x.auto === false ? " (manual)" : ""}`;
    case "assoc": return `associated ${esc(d.ssid)} ${esc(d.bssid)} ${d.band}G ch${d.channel}/${d.width_mhz} ${esc(x.security || "")} ${esc(x.phy || "")} ${d.rssi} dBm`;
    case "link_state": return `link ${esc(x.from)} -> <b>${esc(x.state)}</b> (${esc(x.event)})`;
    case "ap_env": return `AP environment: ${esc(x.environment)}, ${x.bss_count} BSS (${esc(d.ssid)})`;
    case "rrm": return `802.11k neighbour report requested`;
    default: return esc(env.kind);
  }
}
const LOGGED = new Set(["roam_done", "roam_start", "roam_counters", "roam_trigger", "roam_app", "join", "assoc", "link_state", "ap_env", "rrm"]);
function addEvent(env) {
  const ul = $("events");
  const li = document.createElement("li");
  li.innerHTML = `<span class="ts">${fmtTime(env.ts)}</span><span class="k-${env.kind}">${eventText(env)}</span>`;
  ul.prepend(li);
  while (ul.children.length > 300) ul.lastChild.remove();
}

// ---------- event handling ----------
let curBand = "", curWidth = null, curChan = null;
// "5G ch36/80" for the Band tile. Not every line carries the width, so the last one
// seen is kept until the channel changes (instead of showing "/undefined").
// Fed from every line about our own link (assoc / bss / roam_done carry it too),
// never from roam candidates or scan results, which describe other APs.
function linkTrack(d) {
  if (d.channel != null && d.channel !== curChan) { curChan = d.channel; curWidth = null; }
  if (d.width_mhz) curWidth = d.width_mhz;
}
const bandTxt = (d) => `${d.band ?? "?"}G ch${d.channel ?? curChan ?? "?"}${curWidth ? "/" + curWidth : ""}`;
function onWifi(env) {
  tlFeed(env);
  ingestMetrics(env);
  if (env.kind === "stats" || env.kind === "lqa") redrawCharts();
  const d = env.data, x = d.extra || {}, k = env.kind;
  if (["stats", "rssi", "bss", "assoc", "roam_done"].includes(k)) linkTrack(d);
  // link-quality samples (not neighbour / candidate RSSI)
  if (k === "stats") {
    set("t-rssi", d.rssi); set("t-chains", x.chains ? chainsTxt(x) : "dBm");
    set("t-snr", d.snr); set("t-noise", x.noise != null ? `noise ${x.noise}` : "");
    set("t-cca", d.cca); set("t-cca-sio", x.cca_self != null ? `self ${x.cca_self} other ${x.cca_other} intf ${x.cca_intf}` : "");
    set("t-bcn", x.bcn_per ?? "-"); set("t-retry", x.tx_retry_ratio != null ? `tx retry ${x.tx_retry_ratio}%  rx ${x.rx_retry_ratio}%` : "");
    set("t-rate", `${Math.round(d.tx_mbps ?? 0)} / ${Math.round(d.rx_mbps ?? 0)}`);
    set("t-motion", x.motion || "");
    if (d.ssid) set("t-ssid", d.ssid);
    curBand = bandTxt(d); set("t-wband", curBand);
  } else if (k === "rssi") {
    set("t-rssi", d.rssi); if (x.chains) set("t-chains", chainsTxt(x));
    if (d.snr != null) set("t-snr", d.snr);
    if (d.band) { curBand = bandTxt(d); set("t-wband", curBand); }
  } else if (k === "lqa") {
    if (x.p95_lat != null) set("t-lat", x.p95_lat); set("t-lqa", x.lqa != null ? `p50 ${x.p50_lat ?? "-"} ms, link score ${x.lqa}/5` : "");
  } else if (k === "roam_eval") {
    set("t-edge", x.edge_bss ? (x.candidate_found ? "edge, candidate found" : "edge of cell") : "");
  }
  if (["bss", "assoc", "roam_done"].includes(k) && d.bssid) {
    set("t-bssid", d.bssid); if (d.ssid) set("t-ssid", d.ssid);
    if (x.security) set("t-sec", `${x.security} ${x.phy || ""}`);
  }
  if (k === "roam_done") {
    roams++; set("t-roams", roams);
    if (x.roam_ms != null) set("t-lastroam", `last ${x.roam_ms} ms`);
  }
  if (LOGGED.has(k)) addEvent(env);
}

let replaying = false;
function handle(env, fromReplay) {
  if (env.meta) return;
  env = Anon.env(env);
  if (replaying && !fromReplay) return;
  if (env.ts && env.ts > lastTs) lastTs = env.ts;
  if (env.src === "wifi" && env.kind !== "roam_app") onWifi(env);
  // the server's clock was set (from the iPhone or a browser): all times moved, start over on the new ones
  else if (env.src === "clock" && !fromReplay && !replaying && !$("explore").classList.contains("on")) {
    const d = env.data || {};
    if (d.source === "iPhone" && d.delta_s != null)
      sessionStorage.setItem("pr.clockmsg", `Pi clock set from the iPhone over USB (it was ${dur(Math.abs(d.delta_s))} ${d.delta_s > 0 ? "behind" : "ahead"})`);
    location.reload();
  }
}

function resetView() {
  roams = 0; lastTs = 0; ZOOM = null; ZSTACK.length = 0; syncZoomBar(); Object.values(S).forEach(a => a.length = 0);
  TL.segs = []; TL.cur = null; TL.marks = []; TL.colors.clear(); curChan = curWidth = null;
  $("events").innerHTML = ""; set("t-roams", 0); set("t-lastroam", "");
  redrawCharts();
}

// ---------- runs: saved on the Pi, replayed, explored, downloaded, loaded back ----------
let replayName = null;
const fmtSize = (b) => b < 1024 * 1024 ? `${Math.max(1, Math.round(b / 1024))} kB` : `${(b / 1048576).toFixed(1)} MB`;
async function loadRuns() {
  const runs = await fetch("/api/runs").then(r => r.json()).catch(() => []);
  const live = runs.find(r => r.live);
  const waiting = !live && await fetch("/api/status").then(r => r.json()).then(s => s.rec_waiting).catch(() => false);
  set("rec", live ? `recording: ${live.name}` : waiting ? "recording starts with the first data" : "not recording");
  $("rec").classList.toggle("rec-on", !!live);
  $("runtab").innerHTML = `<thead><tr><th>Run</th><th>Started</th><th>Length</th><th>Roams</th><th>Size</th><th></th></tr></thead><tbody>`
    + (runs.map(r => `<tr data-n="${esc(r.name)}"><td><b>${esc(r.name)}</b>${r.live ? ' <span class="pill rec-on">recording</span>' : ""}${replayName === r.name ? ' <span class="pill">replaying</span>' : ""}</td>`
      + `<td>${r.t0 ? new Date(r.t0 * 1000).toLocaleString() : "-"}</td><td>${r.t0 && r.t1 ? dur(Math.max(0, r.t1 - r.t0)) : "-"}</td><td>${r.roams ?? "-"}</td><td>${fmtSize(r.size)}</td>`
      + `<td class="acts"><button class="win act" data-a="replay">Replay</button><button class="win act" data-a="explore">Explore</button>`
      + `<a class="win act" href="/api/run/${encodeURIComponent(r.name)}?download=1" download="${esc(r.name)}.jsonl">Save</a>`
      + `<button class="win act danger" data-a="del"${r.live ? " disabled title=\"stop recording first\"" : ""}>Delete</button></td></tr>`).join("")
      || `<tr><td colspan="6">No runs saved yet</td></tr>`) + "</tbody>";
  $("runtab").querySelectorAll("button[data-a]").forEach(b => b.onclick = async (e) => {
    e.stopPropagation();
    const name = b.closest("tr").dataset.n;
    if (b.dataset.a === "replay") { await replayRun(name); showTab("live"); }
    else if (b.dataset.a === "explore") { await xRunList(name); showTab("explore"); }
    else if (b.dataset.a === "del") {
      if (!confirm(`Delete the run "${name}" from the Pi? This cannot be undone. Use Save first to keep a copy.`)) return;
      const r = await fetch(`/api/run/${encodeURIComponent(name)}`, { method: "DELETE" });
      if (!r.ok) toast((await r.json().catch(() => ({}))).error || "Could not delete");
      loadRuns();
    }
  });
}
// ---------- replay: a saved run plays back through the Live dashboard, as it was ----------
// The run's own clock drives everything: tiles, charts and their window, timeline and log
// show what they showed at that moment. Play, pause, speed and a seek bar.
const PB = { envs: [], i: 0, t0: 0, t1: 0, clock: 0, playing: false, last: 0,
             speed: +(localStorage.getItem("pr.pb.speed") || 1) };
async function replayRun(name, at, play = true) {
  const txt = await fetch(`/api/run/${encodeURIComponent(name)}`).then(r => r.text());
  const envs = [];
  txt.split("\n").forEach(l => { if (l.trim()) { try { const e = JSON.parse(l); if (!e.meta && e.ts) envs.push(e); } catch (e) {} } });
  envs.sort((a, b) => a.ts - b.ts);
  replaying = true; replayName = name;
  PB.envs = envs; PB.t0 = envs.length ? envs[0].ts : 0; PB.t1 = envs.length ? envs[envs.length - 1].ts : 0;
  resetView(); PB.i = 0; PB.clock = PB.t0;
  set("conn", `replay: ${name}`); $("btn-live").hidden = false; $("playbar").hidden = false;
  $("pb-speed").value = String(PB.speed);
  if (!windowS) setWindow(300);                 // like live: a window that moves with the run
  pbSeek(at == null ? PB.t0 : at);
  pbPlay(play);
}
function pbFeed(now) {
  const e = PB.envs;
  while (PB.i < e.length && e[PB.i].ts <= PB.clock) handle(e[PB.i++], true);
  lastTs = PB.clock;                            // the window ends at the run's "now"
  pbUI();
  if (now) drawChartsNow(); else redrawCharts();
}
function pbSeek(t) {
  t = Math.max(PB.t0, Math.min(PB.t1, t));
  if (t < PB.clock) { resetView(); PB.i = 0; }  // back in time: rebuild from the start
  PB.clock = t; pbFeed();
}
function pbPlay(on) {
  if (on && PB.clock >= PB.t1) pbSeek(PB.t0);   // at the end: play from the start again
  PB.playing = on; PB.last = performance.now(); pbUI();
}
const clockTxt = (s) => { s = Math.max(0, Math.round(s)); const h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60, x = s % 60;
  return (h ? h + ":" + String(m).padStart(2, "0") : m) + ":" + String(x).padStart(2, "0"); };
function pbUI() {
  const span = PB.t1 - PB.t0;
  $("pb-play").innerHTML = PB.playing ? "&#x275A;&#x275A;" : "&#x25B6;";
  if (!pbDragging) $("pb-seek").value = span > 0 ? Math.round((PB.clock - PB.t0) / span * 1000) : 0;
  set("pb-time", `${fmtTime(PB.clock)}  ${clockTxt(PB.clock - PB.t0)} / ${clockTxt(span)}`);
}
let pbDragging = false;
// smooth playback: the run's clock moves every frame, the charts are drawn up to 20 times a second
let pbDrawn = 0;
(function pbFrame(now) {
  requestAnimationFrame(pbFrame);
  if (!replaying || !PB.playing) return;
  PB.clock += (now - PB.last) / 1000 * PB.speed; PB.last = now;
  if (PB.clock >= PB.t1) { PB.clock = PB.t1; PB.playing = false; }
  if (now - pbDrawn < 50 && PB.playing) return;
  pbDrawn = now;
  pbFeed(true);
})(performance.now());
$("pb-play").onclick = () => pbPlay(!PB.playing);
$("pb-speed").onchange = (e) => { PB.speed = +e.target.value; localStorage.setItem("pr.pb.speed", PB.speed); PB.last = performance.now(); };
$("pb-seek").oninput = (e) => { pbDragging = true; pbSeek(PB.t0 + (+e.target.value / 1000) * (PB.t1 - PB.t0)); };
$("pb-seek").onchange = () => { pbDragging = false; pbUI(); };
$("pb-all").onclick = () => { pbPlay(false); pbSeek(PB.t1); setWindow(0); };
window.addEventListener("keydown", (e) => {
  if (e.key !== " " || !replaying || !$("live").classList.contains("on") || /INPUT|SELECT|TEXTAREA|BUTTON/.test(e.target.tagName)) return;
  e.preventDefault(); pbPlay(!PB.playing);
});
async function uploadRun(file) {
  if (!file) return;
  const fd = new FormData(); fd.append("file", file);
  const r = await fetch("/api/run/upload", { method: "POST", body: fd });
  const j = await r.json().catch(() => ({}));
  toast(r.ok ? `Loaded ${j.name} (${j.lines} lines)` : (j.error || "Upload failed"));
  $("run-file").value = "";
  loadRuns();
}
let toastTimer = 0;
function toast(msg) {
  let el = $("toast");
  if (!el) { el = document.createElement("div"); el.id = "toast"; el.className = "toast"; document.body.appendChild(el); }
  el.textContent = msg; el.classList.add("on");
  clearTimeout(toastTimer); toastTimer = setTimeout(() => el.classList.remove("on"), 4000);
}

// ---------- clock: a WLAN Pi has no battery clock; this device's time puts it right ----------
async function checkClock() {
  try {
    const a = Date.now(), s = await fetch("/api/status").then(r => r.json()), b = Date.now();
    if (!s.time || b - a > 1500) return;              // slow answer: cannot judge
    const drift = (a + b) / 2000 - s.time;
    if (Math.abs(drift) < 2) return;
    const r = await fetch(`/api/clock?ts=${Date.now() / 1000}`, { method: "POST" }).then(r => r.json());
    if (r.changed) sessionStorage.setItem("pr.clockmsg", `Pi clock set from this device (it was ${dur(Math.abs(drift))} ${drift > 0 ? "behind" : "ahead"})`);
  } catch (e) { /* offline: try again on the next load */ }
}

// ---------- which iPhone the Pi is reading (only one on the USB cable counts) ----------
async function checkPhone() {
  const el = $("phone");
  try {
    const s = await fetch("/api/status").then(r => r.json());
    const p = s.phone;
    if (!p || replaying) { el.hidden = true; return; }
    el.hidden = false;
    if (p.state === "connected") {
      el.textContent = `${Anon.phone(p.name) || "iPhone"} on USB`;
      el.title = "PiRoam is reading this iPhone's Wi-Fi log over the USB cable";
      el.classList.remove("warn");
    } else {
      el.textContent = "no iPhone on USB";
      el.title = "Plug the iPhone into a USB port, unlock it and tap Trust";
      el.classList.add("warn");
    }
  } catch (e) { el.hidden = true; }
}

// ---------- anonymize: made-up names for screenshots you share ----------
function syncAnon() {
  const b = $("btn-anon");
  b.classList.toggle("on", Anon.on);
  b.textContent = Anon.on ? "Anonymized" : "Anonymize";
}
$("btn-anon").onclick = async () => {
  Anon.set(!Anon.on);
  syncAnon();
  toast(Anon.on ? "Anonymized: BSSIDs, SSIDs, IP addresses and the phone name are made up. Saved runs keep the real values." : "Showing the real names again");
  checkPhone();
  if ($("explore").classList.contains("on") && $("x-run").value) xLoad($("x-run").value);
  if (replaying && replayName) replayRun(replayName, PB.clock, PB.playing);
  else if (!replaying) { resetView(); reconnectNow(); }
};
syncAnon();

let sock = null;
function reconnectNow() { if (sock) { sock.onclose = null; sock.close(); } connect(); }
function connect() {
  const ws = sock = new WebSocket(`ws://${location.host}/ws`);
  ws.onopen = () => { $("dot").classList.add("on"); if (!replaying) $("conn").textContent = "live"; };
  ws.onclose = () => { $("dot").classList.remove("on"); $("conn").textContent = "reconnecting"; setTimeout(connect, 1500); };
  ws.onmessage = (e) => handle(JSON.parse(e.data));
}
window.addEventListener("resize", () => { const f = fullFig(); if (f) sizeFull(f); redrawCharts(); if ($("explore").classList.contains("on")) xRender(); });
$("btn-runs").onclick = loadRuns;
$("run-file").onchange = (e) => uploadRun(e.target.files[0]);
$("btn-newrun").onclick = async () => {
  const n = $("run-name").value.trim();
  const r = await fetch("/api/run/start" + (n ? `?name=${encodeURIComponent(n)}` : ""), { method: "POST" }).then(r => r.json());
  $("run-name").value = ""; toast(r.run ? `Recording ${r.run}` : "A new run starts with the first data from the iPhone"); loadRuns();
};
$("btn-stoprun").onclick = async () => { await fetch("/api/run/stop", { method: "POST" }); toast("Recording stopped; the dashboard stays live"); loadRuns(); };
$("btn-live").onclick = () => { location.reload(); };
$("btn-zback").onclick = zoomBack;
$("btn-zout").onclick = zoomOut;
$("btn-zreset").onclick = () => { ZSTACK.length = 0; animateTo(null); };
window.addEventListener("keydown", (e) => {
  if (e.target.closest("input, select, textarea")) return;
  if (e.key === "Backspace" && ZOOM) { e.preventDefault(); zoomBack(); }
  if (e.key === "-" && ZOOM) zoomOut();
});
document.querySelectorAll(".win[data-s]").forEach(b => b.onclick = () => { ZOOM = null; ZSTACK.length = 0; syncZoomBar(); setWindow(+b.dataset.s); });
wirePointer($("c-tl"), -1, () => toggleFull({ tl: true }));
$("c-tl").addEventListener("pointermove", tlHover);
$("c-tl").addEventListener("pointerdown", tlHover);
$("c-tl").addEventListener("pointerleave", (e) => { if (e.pointerType === "mouse") $("tl-tip").hidden = true; });
{
  const b = document.createElement("button");
  b.className = "expand"; b.title = "Full screen (or double-tap the timeline)"; b.innerHTML = "&#x2922;";
  b.onclick = () => toggleFull({ tl: true });
  document.querySelector(".tl figcaption").appendChild(b);
}
// ---------- the setup (charts and layout) is kept on the PiRoam server, so every browser gets it ----------
const LAYOUT_KEY = "pr.layout.v1";
const readJSON = (k) => { try { return JSON.parse(localStorage.getItem(k)); } catch (e) { return null; } };
const setupNow = () => ({ charts: readJSON(CHART_KEY) || [], layout: readJSON(LAYOUT_KEY) });
let setupT = null, setupReady = false;
function pushSetup() {
  if (!setupReady) return;                     // not before the server's setup is known
  clearTimeout(setupT);
  setupT = setTimeout(() => fetch("/api/setup", { method: "PUT", headers: { "Content-Type": "application/json" },
    body: JSON.stringify(setupNow()) }).catch(() => {}), 400);
}
function useSetup(s) {
  localStorage.setItem(CHART_KEY, JSON.stringify(s.charts));
  if (s.layout) localStorage.setItem(LAYOUT_KEY, JSON.stringify(s.layout)); else localStorage.removeItem(LAYOUT_KEY);
  CHARTS = loadCharts();
  Layout.reload();
  buildCharts();
}
async function pullSetup() {
  const s = await fetch("/api/setup").then(r => r.ok ? r.json() : null).catch(() => null);
  if (!s) return;                              // no server setup: this browser keeps its own
  if (Array.isArray(s.charts) && s.charts.length) {
    const same = JSON.stringify(s.charts) === localStorage.getItem(CHART_KEY)
      && JSON.stringify(s.layout ?? null) === (localStorage.getItem(LAYOUT_KEY) ?? "null");
    if (!same) useSetup(s);
    setupReady = true;
  } else {
    setupReady = true; saveCharts();           // the first browser: its setup becomes the shared one
  }
}
window.addEventListener("DOMContentLoaded", pullSetup);
$("btn-setup-export").onclick = () => {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([JSON.stringify({ piroam_setup: 1, ...setupNow() }, null, 1)], { type: "application/json" }));
  a.download = "piroam-setup.json"; a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
};
$("setup-file").onchange = async (e) => {
  const f = e.target.files[0]; e.target.value = "";
  if (!f) return;
  try {
    const s = JSON.parse(await f.text());
    if (!Array.isArray(s.charts) || !s.charts.length || !s.charts.every(c => Array.isArray(c.series))) throw new Error("no charts");
    useSetup(s); setupReady = true; pushSetup();
    toast("Setup loaded: charts and layout");
  } catch (err) { toast("That file is not a PiRoam setup"); }
};

$("btn-addchart").onclick = addChart;
$("btn-resetcharts").onclick = resetCharts;
document.querySelectorAll(".tile[data-m]").forEach(el => el.onclick = () => toggleMetric(el.dataset.m));
buildCharts();
connect();
// /#explore or /#runs opens that tab
const fromHash = () => { const h = location.hash.slice(1); if (["live", "explore", "runs"].includes(h)) showTab(h); };
window.addEventListener("load", fromHash);
window.addEventListener("hashchange", fromHash);
{ const m = sessionStorage.getItem("pr.clockmsg"); if (m) { sessionStorage.removeItem("pr.clockmsg"); setTimeout(() => toast(m), 300); } }
checkClock();
checkPhone(); setInterval(checkPhone, 3000);
