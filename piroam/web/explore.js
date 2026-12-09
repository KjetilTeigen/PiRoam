// SPDX-License-Identifier: AGPL-3.0-only
// PiRoam, Copyright (C) 2026 Kjetil Teigen Hansen (TeigenRF) and PiRoam contributors. See LICENSE.
// Explore: load a run, filter it (time, band, AP, conditions on any metric) and
// look at what is left: summary, overview, distribution, scatter, per AP, roams.
// Uses METRICS, rssiColor, apColor, esc, paintCanvas, fmtTime, dur from app.js.
const X = {
  rows: [], roams: [], name: null,
  f: { t0: null, t1: null, bands: new Set(), aps: new Set(), conds: [], nearRoam: 0 },
  sel: { ov: "rssi", hist: "rssi", sx: "rssi", sy: "tx" },
  sort: { key: "n", dir: -1 },
  brush: null, matched: [],
};
// higher is better for these; lower is better for the rest (CCA, loss, retries, latency, noise)
const X_GOOD_HIGH = new Set(["rssi", "snr", "chain0", "chain1", "tx", "rx", "fb", "lqa"]);
const X_PRESETS = [
  { label: "Weak signal", conds: [["rssi", "<", -70]] },
  { label: "Busy channel", conds: [["cca", ">", 50]] },
  { label: "Interference", conds: [["cca_intf", ">", 10]] },
  { label: "Retries", conds: [["tx_retry", ">", 20]] },
  { label: "Beacon loss", conds: [["bcn", ">", 10]] },
  { label: "Slow (p95 > 100 ms)", conds: [["p95", ">", 100]] },
  { label: "Low PHY", conds: [["tx", "<", 100]] },
  { label: "Around roams", nearRoam: 10 },
];

// ---------- load ----------
const OWN_LINK = new Set(["stats", "rssi", "bss", "assoc", "roam_done"]);
// "5G ch36/80": the width only when the run has it
const xBandTxt = (r) => `${r.band}G ch${r.ch ?? "?"}${r.w ? "/" + r.w : ""}`;

function xParse(txt) {
  const rows = [], roams = [];
  let ap = null, ssid = null, lqa = null, lastStats = -1e12, band = null, ch = null, wd = null;
  for (const l of txt.split("\n")) {
    if (!l.trim()) continue;
    let env; try { env = JSON.parse(l); } catch (e) { continue; }
    if (env.meta) continue;
    env = Anon.env(env);
    const d = env.data || {}, x = d.extra || {}, t = env.ts;
    if (env.src !== "wifi") continue;
    const k = env.kind;
    if ((k === "bss" || k === "assoc" || k === "roam_done") && d.bssid) { ap = d.bssid; if (d.ssid) ssid = d.ssid; }
    if (k === "lqa") lqa = { t, d, x };
    if (k === "roam_done") {
      const m = /([0-9a-f:]{17})\s*->/i.exec(d.raw || "");
      roams.push({ t, from: x.from_bssid || (m && m[1]) || null, to: d.bssid, ms: x.roam_ms, reason: x.reason_text,
                   rssi: d.rssi });
    }
    // channel / band / width of our own link: only from events about the AP we are on
    // (roam_target and scan lines describe other APs). Many lines carry the channel but
    // not the width, so the width is kept until the channel changes.
    if (OWN_LINK.has(k)) {
      if (d.channel != null && d.channel !== ch) { ch = d.channel; wd = null; }
      if (d.band) band = d.band;
      if (d.width_mhz) wd = d.width_mhz;
    }
    // samples: "stats" events; plain "rssi" events too when a run has no stats nearby
    // (older runs and iOS versions log only those)
    if (k === "stats") lastStats = t;
    else if (!(k === "rssi" && d.rssi != null && t - lastStats > 3)) continue;
    if (d.ssid) ssid = d.ssid;
    const v = {};
    for (const [mk, m] of Object.entries(METRICS)) {
      let val = null;
      if (m.kind === "stats") val = m.get(d, x);   // an rssi event fills RSSI, SNR, noise, chains
      else if (lqa && t - lqa.t < 15) val = m.get(lqa.d, lqa.x);
      if (val != null && !isNaN(val)) v[mk] = val;
    }
    rows.push({ t, ap: ap || "?", ssid: ssid || "", band: d.band || band || "?", ch: d.channel ?? ch, w: d.width_mhz || wd, v });
  }
  return { rows, roams };
}

async function xLoad(name) {
  if (!name) return;
  set("x-info", "loading...");
  X.name = name;                   // claimed now, so the tab switch does not pick another run
  const txt = await fetch(`/api/run/${encodeURIComponent(name)}`).then(r => r.ok ? r.text() : "").catch(() => "");
  const { rows, roams } = xParse(txt);
  X.rows = rows; X.roams = roams; X.name = name;
  X.f.t0 = X.f.t1 = null; X.f.aps.clear(); X.f.bands.clear();
  xChips();
  xRender();
}

async function xRunList(pick) {
  const runs = await fetch("/api/runs").then(r => r.json()).catch(() => []);
  $("x-run").innerHTML = runs.map(r => `<option value="${esc(r.name)}">${esc(r.name)}${r.live ? " (recording)" : ""}</option>`).join("");
  // the run asked for, else the newest that has something in it (a just-started live run is empty)
  const first = pick ? runs.find(r => r.name === pick) : (runs.find(r => r.size > 2000) || runs[0]);
  if ((pick || !X.name) && first) { $("x-run").value = first.name; xLoad(first.name); }
}

// ---------- filter ----------
const xCmp = (v, op, n) => v != null && (op === "<" ? v < n : v > n);
function xFilter() {
  const f = X.f, rt = X.roams.map(r => r.t);
  return X.rows.filter(r => {
    if (f.t0 != null && (r.t < f.t0 || r.t > f.t1)) return false;
    if (f.bands.size && !f.bands.has(r.band)) return false;
    if (f.aps.size && !f.aps.has(r.ap)) return false;
    for (const [k, op, n] of f.conds) if (!xCmp(r.v[k], op, n)) return false;
    if (f.nearRoam && !rt.some(t => Math.abs(t - r.t) <= f.nearRoam)) return false;
    return true;
  });
}
const xRoamsIn = () => X.roams.filter(r => (X.f.t0 == null || (r.t >= X.f.t0 && r.t <= X.f.t1))
  && (!X.f.aps.size || X.f.aps.has(r.to) || X.f.aps.has(r.from)));

// ---------- stats ----------
const xVals = (rows, k) => rows.map(r => r.v[k]).filter(v => v != null).sort((a, b) => a - b);
const xPct = (s, p) => s.length ? s[Math.min(s.length - 1, Math.floor(p * s.length))] : null;
const xAvg = (s) => s.length ? s.reduce((a, b) => a + b, 0) / s.length : null;
const xF = (v, k) => v == null ? "-" : (Math.abs(v) >= 100 || k === "rssi" || METRICS[k]?.unit === "dBm" ? Math.round(v) : Math.round(v * 10) / 10);
const xU = (k) => METRICS[k]?.unit || "";

// colour for a value: green good .. red bad, over [lo, hi] (RSSI: -90..-40)
function xRGB(k, v, lo, hi) {
  let t = hi > lo ? (v - lo) / (hi - lo) : 0.5;
  t = Math.max(0, Math.min(1, t));
  if (!X_GOOD_HIGH.has(k)) t = 1 - t;
  return [Math.round(255 * (1 - t)), Math.round(200 * t), 60];
}
function xColor(k, v, lo, hi) {
  if (v == null) return "#666";
  const [r, g, b] = xRGB(k, v, lo, hi);
  return `rgb(${r},${g},${b})`;
}

function xRange(k, rows) {
  const s = xVals(rows, k);
  if (k === "rssi" || k === "chain0" || k === "chain1") return [-90, -40];
  const a = xPct(s, 0.05) ?? 0, b = xPct(s, 0.95) ?? 1;
  return b > a ? [a, b] : [a, a + 1];
}

// ---------- UI pieces ----------
function xMetricOptions(sel) {
  return Object.entries(METRICS).map(([k, m]) => `<option value="${k}"${k === sel ? " selected" : ""}>${esc(m.label)} (${esc(m.unit)})</option>`).join("");
}
function xChips() {
  const bands = [...new Set(X.rows.map(r => r.band))].filter(b => b !== "?").sort();
  $("x-bands").innerHTML = bands.map(b => `<span class="chip${X.f.bands.size && !X.f.bands.has(b) ? " off" : ""}" data-band="${esc(b)}"><i style="background:${BAND_COLOR[b] || "#888"}"></i>${esc(b)} GHz</span>`).join("") || "<small>-</small>";
  const aps = new Map();
  // per AP the first sample that knows the width (the first few may not)
  X.rows.forEach(r => { const a = aps.get(r.ap); if (!a || (!a.w && r.w)) aps.set(r.ap, r); });
  $("x-aps").innerHTML = [...aps.values()].map(r => `<span class="chip${X.f.aps.size && !X.f.aps.has(r.ap) ? " off" : ""}" data-ap="${esc(r.ap)}" title="${esc(r.ap)}"><i style="background:${apColor(r.ap)}"></i>${esc(r.ssid)} ${esc(shortMac(r.ap))} <b>${esc(xBandTxt(r))}</b></span>`).join("") || "<small>-</small>";
  $("x-bands").querySelectorAll("[data-band]").forEach(el => el.onclick = () => { xToggle(X.f.bands, el.dataset.band); });
  $("x-aps").querySelectorAll("[data-ap]").forEach(el => el.onclick = () => { xToggle(X.f.aps, el.dataset.ap); });
  $("x-conds").innerHTML = X.f.conds.map(([k, op, n], i) =>
    `<span class="xcond"><select data-i="${i}" data-p="k">${xMetricOptions(k)}</select><select data-i="${i}" data-p="op"><option${op === "<" ? " selected" : ""}>&lt;</option><option${op === ">" ? " selected" : ""}>&gt;</option></select><input data-i="${i}" data-p="n" type="number" inputmode="decimal" value="${n}"><u data-rm="${i}" title="Remove">&times;</u></span>`).join("")
    + (X.f.nearRoam ? `<span class="xcond">within ${X.f.nearRoam} s of a roam <u data-rm="near">&times;</u></span>` : "");
  $("x-conds").querySelectorAll("[data-p]").forEach(el => el.onchange = () => {
    const c = X.f.conds[+el.dataset.i], p = el.dataset.p;
    if (p === "k") c[0] = el.value; else if (p === "op") c[1] = el.value; else c[2] = parseFloat(el.value) || 0;
    xRender();
  });
  $("x-conds").querySelectorAll("[data-rm]").forEach(el => el.onclick = () => {
    if (el.dataset.rm === "near") X.f.nearRoam = 0; else X.f.conds.splice(+el.dataset.rm, 1);
    xChips(); xRender();
  });
}
// first click on a chip shows only that one; further clicks add or remove
function xToggle(setObj, v) {
  if (setObj.has(v)) setObj.delete(v); else setObj.add(v);
  xChips(); xRender();
}

function xSummary(m) {
  const all = X.rows.length, rm = xRoamsIn();
  const rs = xVals(m, "rssi"), ms = rm.map(r => r.ms).filter(v => v != null);
  const span = m.length ? m[m.length - 1].t - m[0].t : 0;
  const card = (label, val, sub = "") => `<div class="tile"><label>${label}</label><b>${val}</b>${sub ? `<small>${sub}</small>` : ""}</div>`;
  $("x-sum").innerHTML = [
    card("Samples", m.length, all ? `${Math.round(100 * m.length / all)} % of ${all}` : "no data"),
    card("Time span", m.length ? dur(span) : "-", m.length ? `${fmtTime(m[0].t)} to ${fmtTime(m[m.length - 1].t)}` : ""),
    card("APs", new Set(m.map(r => r.ap)).size, [...new Set(m.map(r => r.band + "G"))].join(" ")),
    card("RSSI median", xF(xPct(rs, 0.5), "rssi") + " dBm", `p10 ${xF(xPct(rs, 0.1), "rssi")}  min ${xF(rs[0], "rssi")}`),
    card("CCA avg", xF(xAvg(xVals(m, "cca")), "cca") + " %", `max ${xF(xVals(m, "cca").at(-1), "cca")} %`),
    card("Tx retry avg", xF(xAvg(xVals(m, "tx_retry")), "tx_retry") + " %", `beacon loss ${xF(xAvg(xVals(m, "bcn")), "bcn")} %`),
    card("Tx PHY median", xF(xPct(xVals(m, "tx"), 0.5), "tx") + " Mbps", `p95 latency ${xF(xPct(xVals(m, "p95"), 0.5), "p95")} ms`),
    card("Roams", rm.length, ms.length ? `avg ${Math.round(xAvg(ms))} ms, max ${Math.round(Math.max(...ms))} ms` : ""),
  ].join("");
}

// ---------- overview (drag to pick a time range) ----------
function xOverview(m) {
  const cv = $("x-ov"), k = X.sel.ov, all = X.rows;
  const inM = new Set(m);
  paintCanvas(cv, (ctx, w, h) => {
    if (!all.length) { ctx.fillStyle = getColor("--mut"); ctx.fillText("No samples in this run", 12, 20); return; }
    const t0 = all[0].t, t1 = Math.max(all.at(-1).t, t0 + 1);
    const vs = xVals(all, k), u = UNITS[xU(k)] || {};
    let lo = u.auto ? 0 : (u.lo ?? vs[0]), hi = u.auto ? Math.max(u.min || 1, vs.at(-1) * 1.1) : (u.hi ?? vs.at(-1));
    if (hi <= lo) hi = lo + 1;
    grid(ctx, w, h, lo, hi, niceStep(hi - lo), xU(k), t0, t1);
    const ph = h - PAD_B, X_ = (t) => (t - t0) / (t1 - t0) * w, Y = (v) => ph - (Math.max(lo, Math.min(hi, v)) - lo) / (hi - lo) * ph;
    // selected time range
    if (X.f.t0 != null) { ctx.fillStyle = "#58a6ff22"; ctx.fillRect(X_(X.f.t0), 0, X_(X.f.t1) - X_(X.f.t0), ph); }
    for (const r of all) {
      const v = r.v[k]; if (v == null) continue;
      ctx.fillStyle = inM.has(r) ? (METRICS[k].color) : "#8b949e40";
      ctx.fillRect(X_(r.t) - 1, Y(v) - 1, inM.has(r) ? 2.5 : 2, inM.has(r) ? 2.5 : 2);
    }
    ctx.strokeStyle = getColor("--ok"); ctx.lineWidth = 1;
    for (const r of X.roams) { const x = X_(r.t); ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, ph); ctx.stroke(); }
    if (X.brush) { ctx.fillStyle = "#ffffff22"; ctx.fillRect(Math.min(X.brush.a, X.brush.b), 0, Math.abs(X.brush.b - X.brush.a), ph); }
  });
}
function xWireBrush() {
  const cv = $("x-ov");
  const tAt = (px) => { const a = X.rows[0].t, b = Math.max(X.rows.at(-1).t, a + 1); return a + (px / cv.clientWidth) * (b - a); };
  const xOf = (e) => e.clientX - cv.getBoundingClientRect().left;
  let lastTap = 0;
  cv.addEventListener("pointerdown", (e) => {
    if (!X.rows.length) return;
    const now = Date.now();
    if (now - lastTap < 300) { X.f.t0 = X.f.t1 = null; X.brush = null; xRender(); lastTap = 0; return; }
    lastTap = now;
    X.brush = { a: xOf(e), b: xOf(e) }; cv.setPointerCapture(e.pointerId);
  });
  cv.addEventListener("pointermove", (e) => { if (X.brush) { X.brush.b = xOf(e); xOverview(X.matched); } });
  const end = () => {
    if (!X.brush) return;
    const { a, b } = X.brush; X.brush = null;
    if (Math.abs(b - a) > 6) { X.f.t0 = tAt(Math.min(a, b)); X.f.t1 = tAt(Math.max(a, b)); }
    xRender();
  };
  cv.addEventListener("pointerup", end); cv.addEventListener("pointercancel", end);
}

// ---------- distribution ----------
function xHist(m) {
  const cv = $("x-hist"), k = X.sel.hist;
  const sAll = xVals(X.rows, k), sM = xVals(m, k);
  paintCanvas(cv, (ctx, w, h) => {
    if (!sAll.length) { ctx.fillStyle = getColor("--mut"); ctx.fillText("No values", 12, 20); return; }
    const lo = sAll[0], hi = Math.max(sAll.at(-1), lo + 1), N = 24, bw = (hi - lo) / N;
    const bin = (s) => { const b = new Array(N).fill(0); s.forEach(v => b[Math.min(N - 1, Math.floor((v - lo) / bw))]++); return b; };
    // each scaled to its own peak, so a small selection is still readable
    const bA = bin(sAll), bM = bin(sM), top = Math.max(...bA), topM = Math.max(1, ...bM), ph = h - PAD_B;
    const cw = w / N;
    bA.forEach((n, i) => { ctx.fillStyle = "#8b949e30"; ctx.fillRect(i * cw + 1, ph - n / top * ph, cw - 2, n / top * ph); });
    bM.forEach((n, i) => { ctx.fillStyle = xColor(k, lo + (i + 0.5) * bw, ...xRange(k, X.rows)); ctx.fillRect(i * cw + 3, ph - n / topM * ph, cw - 6, n / topM * ph); });
    ctx.fillStyle = getColor("--mut"); ctx.font = "10px sans-serif";
    for (let i = 0; i <= N; i += 6) ctx.fillText(xF(lo + i * bw, k), Math.min(w - 30, i * cw), h - 2);
    const med = xPct(sM, 0.5);
    if (med != null) { const x = (med - lo) / (hi - lo) * w; ctx.strokeStyle = "#fff"; ctx.setLineDash([4, 3]); ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, ph); ctx.stroke(); ctx.setLineDash([]); ctx.fillStyle = "#fff"; ctx.fillText(`median ${xF(med, k)}`, Math.min(w - 80, x + 4), 12); }
  });
}

// ---------- scatter: metric vs metric, coloured by AP ----------
function xScatter(m) {
  const cv = $("x-sc"), kx = X.sel.sx, ky = X.sel.sy;
  const pts = m.filter(r => r.v[kx] != null && r.v[ky] != null);
  const step = Math.max(1, Math.floor(pts.length / 6000));
  paintCanvas(cv, (ctx, w, h) => {
    if (!pts.length) { ctx.fillStyle = getColor("--mut"); ctx.fillText("No samples with both values", 12, 20); return; }
    const ext = (k) => { const s = pts.map(r => r.v[k]); let a = Math.min(...s), b = Math.max(...s); if (b === a) b = a + 1; return [a, b]; };
    const [x0, x1] = ext(kx), [y0, y1] = ext(ky), L = 34, B = 16;
    ctx.strokeStyle = getColor("--line"); ctx.fillStyle = getColor("--mut"); ctx.font = "10px sans-serif";
    for (let i = 0; i <= 4; i++) {
      const yy = (h - B) - i / 4 * (h - B - 4), xx = L + i / 4 * (w - L - 4);
      ctx.beginPath(); ctx.moveTo(L, yy); ctx.lineTo(w, yy); ctx.stroke(); ctx.fillText(xF(y0 + i / 4 * (y1 - y0), ky), 0, yy + 3);
      ctx.fillText(xF(x0 + i / 4 * (x1 - x0), kx), Math.min(w - 26, xx - 8), h - 2);
    }
    ctx.globalAlpha = 0.6;
    for (let i = 0; i < pts.length; i += step) {
      const r = pts[i];
      ctx.fillStyle = apColor(r.ap);
      ctx.fillRect(L + (r.v[kx] - x0) / (x1 - x0) * (w - L - 4) - 1.5, (h - B) - (r.v[ky] - y0) / (y1 - y0) * (h - B - 4) - 1.5, 3, 3);
    }
    ctx.globalAlpha = 1;
  });
}

// ---------- tables ----------
function xApTable(m) {
  const by = new Map();
  for (const r of m) { if (!by.has(r.ap)) by.set(r.ap, []); by.get(r.ap).push(r); }
  const rm = xRoamsIn();
  const rows = [...by.entries()].map(([ap, rs]) => {
    const ms = rm.filter(r => r.to === ap).map(r => r.ms).filter(v => v != null);
    const r0 = rs.find(r => r.w) || rs[0];
    return {
      ap, ssid: r0.ssid, band: r0.band, ch: r0.ch, w: r0.w, n: rs.length,
      share: 100 * rs.length / Math.max(1, m.length),
      rssi: xAvg(xVals(rs, "rssi")), rmin: xVals(rs, "rssi")[0], snr: xAvg(xVals(rs, "snr")),
      cca: xAvg(xVals(rs, "cca")), ccamax: xVals(rs, "cca").at(-1), retry: xAvg(xVals(rs, "tx_retry")),
      bcn: xAvg(xVals(rs, "bcn")), tx: xPct(xVals(rs, "tx"), 0.5), p95: xPct(xVals(rs, "p95"), 0.5),
      rin: rm.filter(r => r.to === ap).length, rout: rm.filter(r => r.from === ap).length, rms: xAvg(ms),
    };
  });
  const { key, dir } = X.sort;
  rows.sort((a, b) => ((a[key] ?? -1e9) > (b[key] ?? -1e9) ? 1 : (a[key] ?? -1e9) < (b[key] ?? -1e9) ? -1 : 0) * dir);
  const cols = [["ap", "AP"], ["band", "Band / ch"], ["n", "Samples"], ["share", "Share %"], ["rssi", "RSSI avg"], ["rmin", "RSSI min"],
    ["snr", "SNR"], ["cca", "CCA avg"], ["ccamax", "CCA max"], ["retry", "Tx retry %"], ["bcn", "Bcn loss %"], ["tx", "Tx PHY"],
    ["p95", "p95 ms"], ["rin", "Roams in"], ["rout", "Roams out"], ["rms", "Roam ms"]];
  const n1 = (v) => v == null ? "-" : Math.round(v * 10) / 10;
  $("x-aptab").innerHTML = `<thead><tr>${cols.map(([k, l]) => `<th data-k="${k}"${k === key ? ` class="s${dir}"` : ""}>${l}</th>`).join("")}</tr></thead><tbody>`
    + rows.map(r => `<tr data-ap="${esc(r.ap)}"><td><i style="background:${apColor(r.ap)}"></i>${esc(r.ssid)} <small>${esc(r.ap)}</small></td><td>${esc(xBandTxt(r))}</td>`
      + `<td>${r.n}</td><td>${n1(r.share)}</td><td style="color:${rssiColor(r.rssi)}">${n1(r.rssi)}</td><td>${n1(r.rmin)}</td><td>${n1(r.snr)}</td><td>${n1(r.cca)}</td><td>${n1(r.ccamax)}</td>`
      + `<td>${n1(r.retry)}</td><td>${n1(r.bcn)}</td><td>${n1(r.tx)}</td><td>${n1(r.p95)}</td><td>${r.rin}</td><td>${r.rout}</td><td>${r.rms == null ? "-" : Math.round(r.rms)}</td></tr>`).join("")
    + "</tbody>";
  $("x-aptab").querySelectorAll("th").forEach(th => th.onclick = () => {
    X.sort = { key: th.dataset.k, dir: X.sort.key === th.dataset.k ? -X.sort.dir : -1 }; xApTable(X.matched);
  });
  $("x-aptab").querySelectorAll("tr[data-ap]").forEach(tr => tr.onclick = () => xToggle(X.f.aps, tr.dataset.ap));
}
function xRoamTable() {
  const rm = xRoamsIn();
  $("x-roamtab").innerHTML = `<thead><tr><th>Time</th><th>From</th><th>To</th><th>Roam ms</th><th>RSSI</th><th>Reason</th></tr></thead><tbody>`
    + (rm.map((r, i) => `<tr data-i="${X.roams.indexOf(r)}"><td>${fmtTime(r.t)}</td><td>${esc(shortMac(r.from))}</td><td><i style="background:${apColor(r.to)}"></i>${esc(shortMac(r.to))}</td>`
      + `<td>${r.ms ?? "-"}</td><td style="color:${rssiColor(r.rssi)}">${r.rssi ?? "-"}</td><td>${esc(r.reason || "")}</td></tr>`).join("")
      || `<tr><td colspan="6">No roams in this selection</td></tr>`) + "</tbody>";
  $("x-roamtab").querySelectorAll("tr[data-i]").forEach(tr => tr.onclick = () => {
    const r = X.roams[+tr.dataset.i]; X.f.t0 = r.t - 30; X.f.t1 = r.t + 30; xRender();
  });
}

// ---------- CSV of what is selected ----------
function xCsv() {
  const keys = Object.keys(METRICS);
  const head = ["time", "bssid", "ssid", "band", "channel", "width_mhz", ...keys];
  const lines = [head.join(",")].concat(X.matched.map(r => [new Date(r.t * 1000).toISOString(), r.ap, `"${(r.ssid || "").replace(/"/g, '""')}"`, r.band, r.ch ?? "", r.w ?? "",
    ...keys.map(k => r.v[k] ?? "")].join(",")));
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([lines.join("\n")], { type: "text/csv" }));
  a.download = `${X.name || "run"}-explore.csv`; a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 5000);
}

// ---------- render ----------
let xFrame = 0;
function xRender() {
  if (xFrame) return;
  xFrame = requestAnimationFrame(() => {
    xFrame = 0;
    const m = X.matched = xFilter();
    const f = X.f;
    set("x-time", f.t0 != null ? `${fmtTime(f.t0)} to ${fmtTime(f.t1)} (${dur(f.t1 - f.t0)})` : "whole run (drag on the overview to zoom)");
    set("x-info", X.name ? `${X.rows.length} samples, ${X.roams.length} roams` : "no run");
    xSummary(m); xOverview(m); xHist(m); xScatter(m); xApTable(m); xRoamTable();
  });
}

function xInit() {
  const sels = { "x-ovm": "ov", "x-hm": "hist", "x-sx": "sx", "x-sy": "sy" };
  for (const [id, key] of Object.entries(sels)) {
    $(id).innerHTML = xMetricOptions(X.sel[key]);
    $(id).onchange = () => { X.sel[key] = $(id).value; xRender(); };
  }
  $("x-presets").innerHTML = X_PRESETS.map((p, i) => `<button class="win act" data-i="${i}">${esc(p.label)}</button>`).join("");
  $("x-presets").querySelectorAll("button").forEach(b => b.onclick = () => {
    const p = X_PRESETS[+b.dataset.i];
    if (p.conds) X.f.conds.push(...p.conds.map(c => [...c]));
    if (p.nearRoam) X.f.nearRoam = p.nearRoam;
    xChips(); xRender();
  });
  $("x-addcond").onclick = () => { X.f.conds.push(["rssi", "<", -70]); xChips(); xRender(); };
  $("x-reset").onclick = () => { Object.assign(X.f, { t0: null, t1: null, conds: [], nearRoam: 0 }); X.f.aps.clear(); X.f.bands.clear(); xChips(); xRender(); };
  $("x-load").onclick = () => xLoad($("x-run").value);
  $("x-replay").onclick = async () => { const n = $("x-run").value; if (!n) return; await replayRun(n); showTab("live"); };
  $("x-csv").onclick = xCsv;
  xWireBrush();
}
xInit();
