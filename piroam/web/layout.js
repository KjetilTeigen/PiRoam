// SPDX-License-Identifier: AGPL-3.0-only
// PiRoam, Copyright (C) 2026 Kjetil Teigen Hansen (TeigenRF) and PiRoam contributors. See LICENSE.
// Live view layout: tiles, every chart, the roam timeline and the event log are
// panels on a 24 column grid. Edit layout lets you drag a panel by its top bar
// and resize it from its corner; the others make room. Classic, Wide and Full
// are ready layouts (Full is Wide with six set charts); your own is saved too.
// Phones keep one column.
const Layout = (() => {
  const COLS = 24, ROW = 24, GAP = 8;          // a row unit is 24 px, 8 px apart
  const KEY = "pr.layout.v1";
  const MIN = { w: 4, h: 4 };
  const board = $("board");
  const wideScreen = window.matchMedia("(min-width: 900px)");
  let L = load();                              // { preset, items: { id: {x, y, w, h} } }
  let editing = false;
  let drag = null;                             // { id, mode } while a panel is dragged

  // ---------- presets ----------
  const chartIds = () => CHARTS.map(c => c.id);
  function preset(name) {
    const items = {}, ids = chartIds();
    if (name === "wide" || name === "full") {
      // tiles left, log in the middle, charts right (two per row), timeline across the bottom
      const rows = Math.max(1, Math.ceil(ids.length / 2)), h = Math.max(26, rows * 8);
      items.tiles = { x: 0, y: 0, w: 4, h };
      items.log = { x: 4, y: 0, w: 6, h };
      ids.forEach((id, i) => {
        const last = Math.floor(i / 2) === rows - 1, alone = last && ids.length % 2 === 1;
        items[id] = { x: alone ? 10 : 10 + (i % 2) * 7, y: Math.floor(i / 2) * 8, w: alone ? 14 : 7,
                      h: last ? h - (rows - 1) * 8 : 8 };      // the last row fills down to the timeline
      });
      items.timeline = { x: 0, y: h, w: 24, h: 9 };
    } else {
      // classic: tiles across the top, three charts per row, timeline, log
      const th = tilesHeight();
      items.tiles = { x: 0, y: 0, w: 24, h: th };
      ids.forEach((id, i) => { items[id] = { x: (i % 3) * 8, y: th + Math.floor(i / 3) * 8, w: 8, h: 8 }; });
      const y = th + Math.ceil(ids.length / 3) * 8;
      items.timeline = { x: 0, y, w: 24, h: 9 };
      items.log = { x: 0, y: y + 9, w: 24, h: 10 };
    }
    return { preset: name, items };
  }
  // tiles per row in a panel this wide: an even split (8, 4, 2 or 1 for 8 tiles),
  // each tile at least 150 px, so no tile is left alone on a row
  const nTiles = () => board.querySelectorAll(".tile").length || 8;
  function tileCols(width) {
    const n = nTiles();
    for (let d = n; d > 1; d--) if (n % d === 0 && (width + GAP) / d >= 150 + GAP) return d;
    return 1;
  }
  // rows the tiles need across the full width
  function tilesHeight() {
    const rows = Math.ceil(nTiles() / tileCols(board.clientWidth - 32));
    return Math.ceil(rows * 100 / (ROW + GAP));
  }
  function load() {
    try {
      const l = JSON.parse(localStorage.getItem(KEY));
      if (l && l.items) return l;
    } catch (e) { /* fall back to classic */ }
    return null;
  }
  const save = () => { localStorage.setItem(KEY, JSON.stringify(L)); if (typeof pushSetup === "function") pushSetup(); };

  // every panel on the board, by id
  function panels() {
    const out = {};
    out.tiles = board.querySelector(".tiles");
    CHARTS.forEach(c => { if (c.el) out[c.id] = c.el; });
    out.timeline = board.querySelector(".tl");
    out.log = board.querySelector(".log");
    return out;
  }

  // ---------- grid rules: no overlaps, everything floats up ----------
  const hit = (a, b) => a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;
  function settle(items, fixed) {
    const ids = Object.keys(items);
    // push anything that overlaps the panel being moved (or an earlier one) down
    for (let guard = 0; guard < 500; guard++) {
      let moved = false;
      for (const a of ids) for (const b of ids) {
        if (a === b || !hit(items[a], items[b])) continue;
        const [top, low] = b === fixed || (a !== fixed && items[b].y < items[a].y) ? [b, a] : [a, b];
        items[low].y = items[top].y + items[top].h; moved = true;
      }
      if (!moved) break;
    }
    // float up: each panel rises until it touches another
    ids.sort((a, b) => items[a].y - items[b].y || items[a].x - items[b].x);
    const placed = [];
    for (const id of ids) {
      const it = items[id];
      if (id !== fixed) while (it.y > 0 && !placed.some(p => hit({ ...it, y: it.y - 1 }, p))) it.y--;
      placed.push(it);
    }
  }
  // the saved layout, completed for charts added since and without removed ones
  function current() {
    if (!L) L = preset("classic");
    const ids = new Set(["tiles", "timeline", "log", ...chartIds()]);
    for (const id of Object.keys(L.items)) if (!ids.has(id)) delete L.items[id];
    const fresh = preset(geometry()).items;
    for (const id of ids) if (!L.items[id]) {
      const bottom = Math.max(0, ...Object.values(L.items).map(p => p.y + p.h));
      L.items[id] = { ...fresh[id], x: 0, y: bottom };
    }
    settle(L.items);
    return L.items;
  }

  // the ready layout a saved one was made from (My layout places new panels like Classic)
  const geometry = () => L && ["wide", "full"].includes(L.preset) ? L.preset : "classic";

  // ---------- put the panels where the layout says ----------
  function apply(animate) {
    const ps = panels(), on = wideScreen.matches;
    board.classList.toggle("grid", on);
    $("layout-pick").value = L ? L.preset : "classic";
    if (!on) {
      for (const el of Object.values(ps)) if (el) { el.style.gridArea = ""; el.style.height = ""; }
      fit();
      return;
    }
    const items = current();
    const before = animate ? rects(ps) : null;
    for (const [id, el] of Object.entries(ps)) {
      const p = items[id]; if (!el || !p) continue;
      if (drag && drag.id === id && drag.mode === "move") continue;   // it follows the pointer
      el.style.gridArea = `${p.y + 1} / ${p.x + 1} / span ${p.h} / span ${p.w}`;
      if (!el.querySelector(":scope > .ph-move")) addHandles(el, id);
    }
    if (before) flip(ps, before);
    watchCaptions();
    fit();
  }
  // canvases fill their panel; caption, legend and summary keep their own height
  function fit() {
    const on = board.classList.contains("grid");
    const tiles = board.querySelector(".tiles");
    tiles.style.gridTemplateColumns = on ? `repeat(${tileCols(tiles.clientWidth)}, minmax(0, 1fr))` : "";
    CHARTS.forEach(c => {
      if (!c.cv || c.el.classList.contains("full")) return;
      const cap = c.el.querySelector("figcaption");
      c.cv.dataset.h = on ? Math.max(60, c.el.clientHeight - cap.offsetHeight - 22) : 160;
    });
    const tl = board.querySelector(".tl"), fig = tl.querySelector("figure"), cv = $("c-tl");
    if (!fig.classList.contains("full")) {
      const used = fig.querySelector("figcaption").offsetHeight + $("tl-summary").offsetHeight + 30;
      cv.dataset.h = on ? Math.max(110, tl.clientHeight - used) : 168;
    }
    drawChartsNow();
  }

  // the other panels glide to their new place
  const rects = (ps) => Object.fromEntries(Object.entries(ps).filter(([, el]) => el).map(([id, el]) => [id, el.getBoundingClientRect()]));
  function flip(ps, before) {
    for (const [id, el] of Object.entries(ps)) {
      const a = before[id]; if (!el || !a || el.classList.contains("dragging")) continue;
      const b = el.getBoundingClientRect(), dx = a.left - b.left, dy = a.top - b.top;
      if (!dx && !dy) continue;
      el.style.transition = "none"; el.style.transform = `translate(${dx}px, ${dy}px)`;
      requestAnimationFrame(() => { el.style.transition = "transform .18s ease"; el.style.transform = ""; });
    }
  }

  // ---------- edit mode: move by the top bar, resize from the corner ----------
  function addHandles(el, id) {
    const mv = document.createElement("div");
    mv.className = "ph-move"; mv.title = "Drag to move"; mv.innerHTML = "<span>&#x2807;&#x2807; drag to move</span>";
    const rs = document.createElement("div");
    rs.className = "ph-size"; rs.title = "Drag to resize";
    el.append(mv, rs);
    mv.addEventListener("pointerdown", (e) => startDrag(e, id, el, "move"));
    rs.addEventListener("pointerdown", (e) => startDrag(e, id, el, "size"));
  }
  function cell() {
    const r = board.getBoundingClientRect(), cs = getComputedStyle(board);
    const inner = r.width - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight);
    return { cw: (inner - GAP * (COLS - 1)) / COLS + GAP, rh: ROW + GAP };
  }
  function startDrag(e, id, el, mode) {
    if (!editing) return;
    e.preventDefault();
    const items = current(), start = { ...items[id] }, { cw, rh } = cell();
    const x0 = e.clientX, y0 = e.clientY;
    const ghost = document.createElement("div");
    ghost.className = "ph-ghost"; board.appendChild(ghost);
    const place = () => { const p = items[id]; ghost.style.gridArea = `${p.y + 1} / ${p.x + 1} / span ${p.h} / span ${p.w}`; };
    place();
    el.classList.add("dragging");
    drag = { id, mode };
    el.setPointerCapture(e.pointerId);
    const onMove = (ev) => {
      const dx = ev.clientX - x0, dy = ev.clientY - y0, p = items[id];
      let next;
      if (mode === "move") {
        el.style.transform = `translate(${dx}px, ${dy}px)`;
        next = { ...p, x: Math.max(0, Math.min(COLS - p.w, start.x + Math.round(dx / cw))), y: Math.max(0, start.y + Math.round(dy / rh)) };
      } else {
        next = { ...p, w: Math.max(MIN.w, Math.min(COLS - p.x, start.w + Math.round(dx / cw))), h: Math.max(MIN.h, start.h + Math.round(dy / rh)) };
      }
      if (next.x === p.x && next.y === p.y && next.w === p.w && next.h === p.h) return;
      // start again from the layout before this drag, so panels can come back
      for (const k of Object.keys(items)) if (k !== id && snap[k]) Object.assign(items[k], snap[k]);
      Object.assign(items[id], next);
      settle(items, id);
      L.preset = "custom";
      apply(true); place();
    };
    const snap = JSON.parse(JSON.stringify(items));
    const onUp = () => {
      el.removeEventListener("pointermove", onMove);
      el.removeEventListener("pointerup", onUp);
      el.removeEventListener("pointercancel", onUp);
      el.classList.remove("dragging"); el.style.transform = ""; drag = null;
      ghost.remove();
      settle(items);
      save(); apply(true);
    };
    el.addEventListener("pointermove", onMove);
    el.addEventListener("pointerup", onUp);
    el.addEventListener("pointercancel", onUp);
  }
  function setEditing(on) {
    editing = on && wideScreen.matches;
    document.body.classList.toggle("editing", editing);
    $("btn-editlayout").textContent = editing ? "Done" : "Edit layout";
    $("btn-editlayout").classList.toggle("on", editing);
  }

  // ---------- controls ----------
  $("layout-pick").onchange = (e) => {
    if (e.target.value === "custom") return;
    if (e.target.value === "full") {
      // Full brings its own six charts: make them first, then place them
      setCharts(FULL_CHARTS);
      L = preset("full"); save(); buildCharts();
      return;
    }
    L = preset(e.target.value); save(); apply(true);
  };
  $("btn-editlayout").onclick = () => setEditing(!editing);
  window.addEventListener("keydown", (e) => { if (e.key === "Escape" && editing) setEditing(false); });
  wideScreen.addEventListener("change", () => { if (!wideScreen.matches) setEditing(false); apply(false); });
  let rt = null;
  const later = () => { clearTimeout(rt); rt = setTimeout(fit, 120); };
  window.addEventListener("resize", later);
  // a chart caption that wraps to another line: the canvas gives up that room, so the time axis stays in view
  const captions = new ResizeObserver(() => { if (board.classList.contains("grid")) later(); });
  const watchCaptions = () => board.querySelectorAll("figcaption").forEach(f => captions.observe(f));

  return {
    // after the charts are rebuilt (added, removed, metrics changed)
    afterBuild() { if (L || wideScreen.matches) { apply(false); if (L) save(); } },
    // the saved layout changed outside (the server's setup, an imported file); the next apply uses it
    reload() { L = load(); },
    reset() { L = preset(geometry()); save(); apply(true); },
    name: () => (L ? L.preset : "classic"),
    apply,
  };
})();
Layout.apply(false);
