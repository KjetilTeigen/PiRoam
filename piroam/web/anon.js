// SPDX-License-Identifier: AGPL-3.0-only
// PiRoam, Copyright (C) 2026 Kjetil Teigen Hansen (TeigenRF) and PiRoam contributors. See LICENSE.
// Anonymize: show made-up BSSIDs, SSIDs, IP addresses and phone name, so a
// screenshot or a CSV can be shared. Only what the browser shows changes; the
// saved runs keep the real values. The same real value always gets the same
// made-up one in this browser (a random key kept in localStorage), and BSSIDs
// of one AP keep their last byte, so the radios of an AP still look related.
const Anon = (() => {
  const KEY = "pr.anon", SALT_KEY = "pr.anon.salt";
  let on = localStorage.getItem(KEY) === "1";
  let salt = localStorage.getItem(SALT_KEY);
  if (!salt) {
    salt = Array.from(crypto.getRandomValues(new Uint8Array(8)), b => b.toString(16).padStart(2, "0")).join("");
    localStorage.setItem(SALT_KEY, salt);
  }
  // FNV-1a over the key and the value: a stable number for each real value
  function hash(s) {
    let h = 0x811c9dc5;
    for (const ch of salt + "|" + s) { h ^= ch.charCodeAt(0); h = Math.imul(h, 0x01000193) >>> 0; }
    return h >>> 0;
  }
  const hex2 = (n) => (n & 255).toString(16).padStart(2, "0");
  const MAC = /\b([0-9a-f]{1,2}(?::[0-9a-f]{1,2}){5})\b/gi;
  const IP4 = /\b(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})\b/g;
  const names = new Map();                     // real SSID or phone name -> made-up

  // 02:xx:xx:xx:xx: a locally administered address, so clearly not a real vendor
  function mac(m) {
    const p = m.toLowerCase().split(":").map(x => x.padStart(2, "0"));
    if (p.every(x => x === "00") || p.every(x => x === "ff")) return m;
    const h = hash(p.slice(0, 5).join(":")), g = hash("2" + p.slice(0, 5).join(":"));
    return ["02", hex2(h >> 16), hex2(h >> 8), hex2(h), hex2(g), p[5]].join(":");
  }
  function ip(all, a) {
    if (all === "0.0.0.0" || all === "255.255.255.255" || +a > 255) return all;
    const h = hash("ip" + all);
    return `10.${h % 250 + 1}.${(h >>> 8) % 250 + 1}.${(h >>> 16) % 250 + 1}`;
  }
  function name(real, kind) {
    if (!real) return real;
    if (!names.has(real)) names.set(real, `${kind}-${hash(kind + real).toString(16).slice(-4).toUpperCase()}`);
    return names.get(real);
  }
  const esc = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  // free text (raw log lines, reasons): known names first, then MAC and IP addresses
  function text(s) {
    for (const [real, fake] of names) if (real.length > 2 && s.includes(real)) s = s.replace(new RegExp(esc(real), "g"), fake);
    return s.replace(MAC, mac).replace(IP4, ip);
  }
  const NAME_KEYS = { ssid: "WLAN", ssid_name: "WLAN", network: "WLAN" };
  function walk(v, k) {
    if (typeof v === "string") return NAME_KEYS[k] ? name(v, NAME_KEYS[k]) : text(v);
    if (Array.isArray(v)) return v.map(x => walk(x));
    if (v && typeof v === "object") {
      // learn the names first, so raw text in the same record is cleaned too
      for (const [kk, x] of Object.entries(v)) if (NAME_KEYS[kk] && typeof x === "string") name(x, NAME_KEYS[kk]);
      const o = {};
      for (const [kk, x] of Object.entries(v)) o[kk] = walk(x, kk);
      return o;
    }
    return v;
  }
  return {
    get on() { return on; },
    set(v) { on = !!v; localStorage.setItem(KEY, on ? "1" : "0"); },
    // a record as the dashboard should see it
    env(e) { return on ? walk(e) : e; },
    phone(n) { return on ? name(n, "iPhone") : n; },
    text(s) { return on && typeof s === "string" ? text(s) : s; },
  };
})();
