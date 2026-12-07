# SPDX-License-Identifier: AGPL-3.0-only
# PiRoam, Copyright (C) 2026 Kjetil Teigen Hansen (TeigenRF) and PiRoam contributors. See LICENSE.
"""PiRoam live server: FastAPI + WebSocket + web dashboard.

Run:
    piroam --demo                      # synthetic data, no hardware
    piroam --wifi ios                  # connected iPhone roam log (full log)
    piroam --wifi ios --raw            # also save the whole device log
    piroam --wifi ios --no-phone-clock # never set the clock from the iPhone
    piroam --wifi ios --l4 http://host/500MB.bin

Open http://localhost:8080  (or the WLAN Pi at http://<pi address>:8080).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import re
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect, UploadFile, File
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .collector import Collector
from .hub import Hub
from .models import now

WEB = Path(__file__).parent / "web"
MAX_UPLOAD = 200 * 1024 * 1024          # a long run with --raw stays far below this


def safe_name(name: str) -> str:
    """A run name that is a plain file name: letters, digits, - _ . only."""
    s = re.sub(r"[^A-Za-z0-9_.-]+", "_", Path(name).name)
    s = s[:-6] if s.endswith(".jsonl") else s
    return s.strip("._")[:80] or "run"


class RunIndex:
    """Start, end and roam count per saved run, read once per file version
    (a run grows while it records, so the key includes size and mtime)."""

    def __init__(self) -> None:
        self._cache: dict[str, tuple[tuple, dict]] = {}

    def info(self, f: Path) -> dict:
        st = f.stat()
        key = (st.st_size, st.st_mtime_ns)
        hit = self._cache.get(f.name)
        if hit and hit[0] == key:
            return hit[1]
        t0 = t1 = None
        roams = n = 0
        with f.open("rb") as fh:
            for raw in fh:
                n += 1
                if b'"roam_done"' in raw:
                    roams += 1
                if t0 is None and n <= 5:
                    try:
                        env = json.loads(raw)
                    except ValueError:
                        continue
                    t0 = env["meta"].get("t0") if "meta" in env else env.get("ts")
            # newest record: the last line that parses
            fh.seek(max(0, st.st_size - 16384))
            for raw in reversed(fh.read().splitlines()):
                try:
                    ts = json.loads(raw).get("ts")
                except ValueError:
                    continue
                if ts:
                    t1 = ts
                    break
        out = {"t0": t0, "t1": t1, "roams": roams}
        self._cache[f.name] = (key, out)
        return out


def live_status(recent: list[dict], run: Optional[str], wifi_source: Optional[str]) -> dict:
    """Latest link numbers, AP and roam count from the hub backlog, for the
    WLAN Pi front panel Status page."""
    import socket
    out: dict = {"host": socket.gethostname(), "run": run, "wifi_source": wifi_source,
                 "wifi_age_s": None, "link": None, "ap": None,
                 "p95_lat": None, "roams": 0, "last_roam": None}
    t = now()
    for env in reversed(recent):
        src, kind, d = env.get("src"), env.get("kind"), env.get("data") or {}
        x = d.get("extra") or {}
        if src != "wifi":
            continue
        if out["wifi_age_s"] is None and env.get("ts"):
            out["wifi_age_s"] = round(t - env["ts"], 1)
        if kind == "stats" and out["link"] is None:
            out["link"] = {k: d.get(k) for k in ("ssid", "rssi", "snr", "cca", "channel", "band",
                                                  "width_mhz", "tx_mbps", "rx_mbps")}
            out["link"].update(noise=x.get("noise"), bcn_per=x.get("bcn_per"),
                               tx_retry=x.get("tx_retry_ratio"), motion=x.get("motion"))
        elif kind in ("bss", "assoc", "roam_done") and out["ap"] is None and d.get("bssid"):
            out["ap"] = {"bssid": d["bssid"], "ssid": d.get("ssid")}
        elif kind == "lqa" and out["p95_lat"] is None:
            out["p95_lat"] = x.get("p95_lat")
        if kind == "roam_done":
            out["roams"] += 1
            if out["last_roam"] is None:
                out["last_roam"] = {"ts": env.get("ts"), "from": x.get("from_bssid"), "to": d.get("bssid"),
                                    "ms": x.get("roam_ms"), "reason": x.get("reason_text")}
    return out


def build_app(args) -> FastAPI:
    app = FastAPI(title="PiRoam")
    app.state.collector = None
    hub = Hub()
    collector = Collector(hub, runs_dir=args.runs_dir, raw=args.raw)
    app.state.collector = collector
    runs_dir = Path(args.runs_dir)
    index = RunIndex()
    tasks: list = []

    def _clock_changed(res: dict) -> None:
        """The host clock moved: move the run with it, and open dashboards
        reload (their data is on the old time)."""
        if res.get("changed"):
            collector.shift_time(res["delta_s"])
            hub.broadcast({"ts": now(), "t_rel": None, "src": "clock", "kind": "clock", "data": res})

    async def _phone_clock_loop():
        """Set the clock from the plugged-in iPhone over USB: every 10 s until a
        phone answers, then every 10 min (a re-plugged phone is read again)."""
        from . import clock
        log = logging.getLogger("piroam")
        seen = None
        while True:
            ts = await clock.iphone_time()
            if ts is not None:
                res = await asyncio.to_thread(clock.sync, ts, "iPhone")
                _clock_changed(res)
                if not seen:
                    log.info("iPhone clock read over USB: our clock was %.1f s off (%s)",
                             abs(res.get("delta_s") or 0),
                             "set" if res.get("changed") else "NTP keeps it" if res.get("how") == "ntp" else "kept")
            seen = ts is not None
            await asyncio.sleep(600 if seen else 10)

    async def _start_sources():
        collector.start_run(args.name)
        if args.demo:
            # a finished 18 minute walk to replay and explore, next to the live made-up stream
            demo = runs_dir / "demo_office_walk.jsonl"
            if not demo.exists():
                from . import demo_run
                demo_run.write(str(demo))
            from .sources.mock import mock_stream
            collector.add_source(mock_stream(args.interval))
            return
        if args.wifi:
            from .sources import ios_wifi
            ios_wifi.TOOL = getattr(args, "phone_tool", "auto")
            from .sources.ios_wifi import wifi_events
            collector.add_source(wifi_events(reader=args.wifi, raw=collector.write_raw))
            if args.wifi in ("auto", "ios") and getattr(args, "phone_clock", True):
                tasks.append(asyncio.create_task(_phone_clock_loop()))
        if args.l4:
            from .sources.l4 import l4_samples
            collector.add_source(l4_samples(args.l4, interval=args.interval))

    @app.on_event("startup")
    async def _startup():
        await _start_sources()

    @app.on_event("shutdown")
    async def _shutdown():
        for t in tasks:
            t.cancel()
        await collector.stop()

    # --- pages ---
    @app.get("/")
    async def index_page():
        return FileResponse(WEB / "index.html")

    # --- the dashboard setup (charts and layout), shared by every browser ---
    setup_file = runs_dir / "setup.json"

    @app.get("/api/setup")
    async def setup_get():
        try:
            return JSONResponse(json.loads(setup_file.read_text()))
        except (OSError, ValueError):
            return JSONResponse({})

    @app.put("/api/setup")
    async def setup_put(request: Request):
        body = await request.body()
        if len(body) > 256 * 1024:
            return JSONResponse({"error": "setup too large"}, status_code=413)
        try:
            data = json.loads(body)
        except ValueError:
            return JSONResponse({"error": "not JSON"}, status_code=400)
        if not isinstance(data, dict):
            return JSONResponse({"error": "expected an object"}, status_code=400)
        keep = {}
        if isinstance(data.get("charts"), list):
            keep["charts"] = data["charts"]
        if isinstance(data.get("layout"), dict) or data.get("layout") is None:
            keep["layout"] = data.get("layout")
        if "charts" not in keep:
            return JSONResponse({"error": "no charts"}, status_code=400)
        keep["saved"] = now()
        runs_dir.mkdir(parents=True, exist_ok=True)
        tmp = setup_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(keep))
        tmp.replace(setup_file)
        return JSONResponse({"ok": True, "saved": keep["saved"]})

    # --- runs: every recording is saved as runs/<name>.jsonl ---
    def run_path(name: str) -> Path:
        return runs_dir / (safe_name(name) + ".jsonl")

    @app.get("/api/runs")
    async def runs():
        files = sorted(runs_dir.glob("*.jsonl"), key=lambda f: f.stat().st_mtime, reverse=True)
        out = []
        for f in files:
            try:
                info = index.info(f)
            except OSError:
                continue
            out.append({"name": f.stem, "size": f.stat().st_size,
                        "live": f.stem == collector.run_name, **info})
        return JSONResponse(out)

    @app.get("/api/run/{name}")
    async def run_file(name: str, download: bool = False):
        """A saved run, to replay or explore; ?download=1 saves it as a file."""
        f = run_path(name)
        if not f.is_file():
            return JSONResponse({"error": "no such run"}, status_code=404)
        if download:
            return FileResponse(f, media_type="application/x-ndjson", filename=f.name)
        return FileResponse(f, media_type="application/x-ndjson")

    @app.post("/api/run/upload")
    async def run_upload(file: UploadFile = File(...)):
        """Load an old copy of a run (a .jsonl saved earlier) back into the list."""
        data = await file.read(MAX_UPLOAD + 1)
        if len(data) > MAX_UPLOAD:
            return JSONResponse({"error": "file too large"}, status_code=413)
        lines = [ln for ln in data.decode("utf-8", "replace").splitlines() if ln.strip()]
        good = 0
        for ln in lines[:50]:
            try:
                env = json.loads(ln)
            except ValueError:
                continue
            if isinstance(env, dict) and ("meta" in env or "src" in env):
                good += 1
        if not good:
            return JSONResponse({"error": "not a PiRoam run file (.jsonl)"}, status_code=400)
        base = safe_name(file.filename or "imported")
        name, n = base, 1
        while run_path(name).exists():
            n += 1
            name = f"{base}_{n}"
        run_path(name).write_text("\n".join(lines) + "\n", encoding="utf-8")
        return {"name": name, "lines": len(lines)}

    @app.delete("/api/run/{name}")
    async def run_delete(name: str):
        f = run_path(name)
        if f.stem == collector.run_name:
            return JSONResponse({"error": "this run is recording; stop it first"}, status_code=409)
        if not f.is_file():
            return JSONResponse({"error": "no such run"}, status_code=404)
        f.unlink()
        f.with_suffix(".log").unlink(missing_ok=True)
        return {"ok": True}

    @app.post("/api/run/start")
    async def run_start(name: Optional[str] = None):
        path = collector.start_run(safe_name(name) if name else None)
        return {"path": path, "run": collector.run_name, "waiting": collector.waiting}

    @app.post("/api/run/stop")
    async def run_stop():
        collector.stop_run()
        return {"ok": True}

    # --- clock: the browser's time (or the iPhone's, see _phone_clock_loop) puts a Pi right ---
    @app.post("/api/clock")
    async def clock_sync(ts: float):
        from . import clock
        res = await asyncio.to_thread(clock.sync, ts, "browser")
        _clock_changed(res)
        res["time"] = now()
        res["run"] = collector.run_name
        return res

    # --- compact live state (front panel Status, the dashboard clock check) ---
    @app.get("/api/status")
    async def status():
        from . import clock
        out = live_status(hub.recent(), collector.run_name, args.wifi)
        out["rec_waiting"] = collector.waiting
        if args.wifi in ("auto", "ios"):
            from .sources.ios_wifi import PHONE
            out["phone"] = {k: PHONE[k] for k in ("state", "name", "connection", "tool")}
        out["time"] = now()
        out["clock"] = clock.info()
        return JSONResponse(out)

    # --- live stream ---
    @app.websocket("/ws")
    async def ws(sock: WebSocket):
        await sock.accept()
        for env in hub.recent():
            await sock.send_json(env)
        q = hub.subscribe()
        try:
            while True:
                await sock.send_json(await q.get())
        except WebSocketDisconnect:
            pass
        finally:
            hub.unsubscribe(q)

    # browsers must check for a newer dashboard after an update (cheap: ETag / 304)
    @app.middleware("http")
    async def _no_stale(request, call_next):
        resp = await call_next(request)
        if request.url.path == "/" or request.url.path.startswith("/static/"):
            resp.headers["Cache-Control"] = "no-cache"
        return resp

    app.mount("/static", StaticFiles(directory=WEB), name="static")
    return app


def main() -> None:
    p = argparse.ArgumentParser(prog="piroam")
    p.add_argument("--demo", action="store_true", help="synthetic data, no hardware")
    p.add_argument("--wifi", choices=["auto", "ios", "local"], default=None,
                   help="ios = connected iPhone (default); local = this Mac's own Wi-Fi")
    p.add_argument("--l4", help="URL to download for the active capacity test")
    p.add_argument("--raw", action="store_true", help="also save the full device log")
    p.add_argument("--phone-tool", choices=["auto", "idevice", "pymobiledevice3"], default="auto",
                   help="program that reads the iPhone: idevice when installed (auto), else pymobiledevice3")
    p.add_argument("--no-phone-clock", dest="phone_clock", action="store_false",
                   help="never set the clock from the plugged-in iPhone")
    p.add_argument("--interval", type=float, default=1.0)
    p.add_argument("--name", default=None, help="run name")
    p.add_argument("--runs-dir", default="runs")
    p.add_argument("--host", default="0.0.0.0")
    p.add_argument("--port", type=int, default=8080)
    args = p.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s:     %(name)s: %(message)s")
    import uvicorn
    from .sources import ios_wifi

    class _Server(uvicorn.Server):
        def handle_exit(self, sig, frame):
            ios_wifi.STOPPING = True       # no new log reader during shutdown
            super().handle_exit(sig, frame)

    # open dashboards (WebSocket) get 3 s to close, so a stop never hangs
    config = uvicorn.Config(build_app(args), host=args.host, port=args.port,
                            timeout_graceful_shutdown=3)
    _Server(config).run()


if __name__ == "__main__":
    main()
