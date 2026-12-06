// SPDX-License-Identifier: AGPL-3.0-only
// PiRoam, Copyright (C) 2026 Kjetil Teigen Hansen (TeigenRF) and PiRoam contributors. See LICENSE.
// Retake the README pictures (needs Google Chrome and Node 22+):
//   python -m piroam.demo_run /tmp/demo/demo_office_walk.jsonl
//   piroam --runs-dir /tmp/demo --port 8097    (then stop its recording in Runs, or delete the empty run)
//   node tools/screenshots.mjs docs/images
import { spawn } from "node:child_process";
import { writeFileSync, mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const OUT = process.argv[2];
const BASE = process.argv[3] || "http://localhost:8097/";
const CHROME = process.env.CHROME || "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const PORT = 9333;
const sleep = (ms) => new Promise(r => setTimeout(r, ms));

const chrome = spawn(CHROME, ["--headless=new", `--remote-debugging-port=${PORT}`, "--no-first-run",
  "--hide-scrollbars", `--user-data-dir=${mkdtempSync(join(tmpdir(), "prshot-"))}`, "about:blank"], { stdio: "ignore" });
let tgt;
for (let i = 0; i < 50; i++) {
  try { tgt = (await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json()).find(t => t.type === "page"); if (tgt) break; } catch { }
  await sleep(200);
}
const ws = new WebSocket(tgt.webSocketDebuggerUrl);
await new Promise(r => ws.onopen = r);
let id = 0; const pend = new Map();
ws.onmessage = (e) => { const m = JSON.parse(e.data); if (m.id && pend.has(m.id)) { pend.get(m.id)(m); pend.delete(m.id); } };
const cdp = (method, params = {}) => new Promise((res, rej) => { const i = ++id; pend.set(i, m => m.error ? rej(new Error(method + ": " + m.error.message)) : res(m.result)); ws.send(JSON.stringify({ id: i, method, params })); });
const ev = async (js) => { const r = await cdp("Runtime.evaluate", { expression: `(async () => { ${js} })()`, awaitPromise: true, returnByValue: true }); if (r.exceptionDetails) throw new Error(JSON.stringify(r.exceptionDetails)); return r.result.value; };

const CHARTS6 = JSON.stringify([{ series: ["rssi", "snr", "noise"], hidden: [] }, { series: ["chain0", "chain1"], hidden: [] },
  { series: ["cca_self", "cca_other", "cca_intf"], hidden: [] }, { series: ["bcn", "tx_retry", "rx_retry", "tx_per"], hidden: [] },
  { series: ["tx", "rx", "fb"], hidden: [] }, { series: ["p50", "p95", "lqa"], hidden: [] }]);

async function open(w, h, scale, mobile = false) {
  await cdp("Emulation.setDeviceMetricsOverride", { width: w, height: h, deviceScaleFactor: scale, mobile });
  await cdp("Page.navigate", { url: BASE + "#live" }); await sleep(600);
  await ev(`localStorage.setItem("rl.charts.v1", ${JSON.stringify(CHARTS6)}); return 1`);
  await cdp("Page.reload"); await sleep(1200);
  await ev(`await replayRun("demo_office_walk"); showTab("live"); setWindow(0); await new Promise(r => setTimeout(r, 900)); drawChartsNow(); return 1`);
}
async function shot(name, clipSel, scale, untilSel = null, maxH = 1e9) {
  await sleep(700);
  const box = await ev(`const r = document.querySelector(${JSON.stringify(clipSel)}).getBoundingClientRect();
    const u = ${JSON.stringify(untilSel)} ? document.querySelector(${JSON.stringify(untilSel)}).getBoundingClientRect() : null;
    const y0 = ${JSON.stringify(untilSel)} ? 0 : r.top + scrollY, y1 = u ? u.top + scrollY - 8 : r.bottom + scrollY;
    return { x: 0, y: y0, width: document.documentElement.clientWidth, height: Math.min(${maxH}, y1 - y0) }`);
  const { data } = await cdp("Page.captureScreenshot", { format: "png", captureBeyondViewport: true, clip: { ...box, scale: 1 } });
  writeFileSync(join(OUT, name), Buffer.from(data, "base64"));
  console.log(name, Math.round(box.width * scale) + "x" + Math.round(box.height * scale));
}

await cdp("Page.enable"); await cdp("Runtime.enable");
const S = 1.5;
const UNTIL = ".log";
try {
  // 1. the whole Live view: tiles, six charts, timeline, AP table
  await open(1400, 1500, S);
  await shot("live.png", "#live", S, UNTIL);
  // the Wide layout: tiles left, log in the middle, charts right, timeline below
  await ev(`const s = document.getElementById("layout-pick"); s.value = "wide"; s.onchange({ target: s }); return 1`);
  await shot("wide.png", "body", S, null);
  await ev(`const s = document.getElementById("layout-pick"); s.value = "classic"; s.onchange({ target: s }); return 1`);
  // 2. zoomed into the 2.4 GHz stretch with the microwave oven: every sample a dot
  await ev(`const s = TL.segs.find(x => x.band === "2.4"); ZOOM = [s.start - 70, s.end + 50]; syncZoomBar(); drawChartsNow(); return 1`);
  await shot("zoom.png", "#live", S, UNTIL);
  // 3. Explore with the Interference preset
  await ev(`showTab("explore"); await xLoad("demo_office_walk"); await new Promise(r => setTimeout(r, 600));
            [...document.querySelectorAll("#x-presets button")].find(b => b.textContent === "Interference").click(); return 1`);
  await shot("explore.png", "#explore", S);
  // 4. on a phone
  await open(390, 844, 2, true);
  await ev(`window.scrollTo(0,0); return 1`); await shot("phone.png", "#live", 2, UNTIL, 1170);
} finally {
  ws.close(); chrome.kill();
}
