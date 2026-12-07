# SPDX-License-Identifier: AGPL-3.0-only
# PiRoam, Copyright (C) 2026 Kjetil Teigen Hansen (TeigenRF) and PiRoam contributors. See LICENSE.
"""Server: runs (list, upload, download, delete), live status, clock."""
import json
import sys
import tempfile
import time as _t
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from piroam.server import build_app, live_status, safe_name  # noqa: E402


def _args(d, name="t"):
    return SimpleNamespace(runs_dir=d, raw=False, demo=False, wifi=None,
                           l4=None, interval=1.0, name=name)


def _data(c):
    """One measurement from the iPhone: a run file is made only when data arrives."""
    from piroam.models import WifiEvent, now
    c.app.state.collector.record(WifiEvent(ts=now(), kind="rssi", rssi=-60))


def test_safe_name():
    assert safe_name("../../etc/passwd") == "passwd"
    assert safe_name("my run (2).jsonl") == "my_run_2"
    assert safe_name("...") == "run"


def test_live_status_summary():
    from piroam.models import now
    t = now()
    recent = [
        {"ts": t - 9, "src": "wifi", "kind": "assoc", "data": {"bssid": "aa:aa:aa:aa:aa:01", "ssid": "Net"}},
        {"ts": t - 6, "src": "wifi", "kind": "roam_done",
         "data": {"bssid": "aa:aa:aa:aa:aa:02", "ssid": "Net",
                  "extra": {"from_bssid": "aa:aa:aa:aa:aa:01", "roam_ms": 120, "reason_text": "Low RSSI"}}},
        {"ts": t - 5, "src": "wifi", "kind": "lqa", "data": {"extra": {"p95_lat": 40}}},
        {"ts": t - 2, "src": "wifi", "kind": "stats",
         "data": {"ssid": "Net", "rssi": -61, "snr": 30, "cca": 12, "channel": 36, "band": "5",
                  "extra": {"noise": -91, "tx_retry_ratio": 3.5}}},
    ]
    s = live_status(recent, "run_x", "ios")
    assert s["link"]["rssi"] == -61 and s["link"]["noise"] == -91 and s["link"]["tx_retry"] == 3.5
    assert s["ap"]["bssid"] == "aa:aa:aa:aa:aa:02"
    assert s["roams"] == 1 and s["last_roam"]["ms"] == 120 and s["last_roam"]["reason"] == "Low RSSI"
    assert s["p95_lat"] == 40
    assert 1.5 < s["wifi_age_s"] < 3


def test_runs_upload_list_download_delete():
    from fastapi.testclient import TestClient
    with tempfile.TemporaryDirectory() as d:
        with TestClient(build_app(_args(d))) as c:
            _data(c)
            t = 1_765_000_000.0
            body = "\n".join([json.dumps({"meta": {"name": "old", "t0": t}}),
                              json.dumps({"ts": t + 1, "src": "wifi", "kind": "stats", "data": {"rssi": -60}}),
                              json.dumps({"ts": t + 9, "src": "wifi", "kind": "roam_done", "data": {"bssid": "x"}})])
            r = c.post("/api/run/upload", files={"file": ("old copy.jsonl", body, "application/x-ndjson")}).json()
            assert r["name"] == "old_copy" and r["lines"] == 3
            # a second copy of the same file does not overwrite the first
            assert c.post("/api/run/upload", files={"file": ("old copy.jsonl", body)}).json()["name"] == "old_copy_2"
            assert c.post("/api/run/upload", files={"file": ("x.jsonl", "hello\nworld")}).status_code == 400
            runs = {x["name"]: x for x in c.get("/api/runs").json()}
            assert runs["old_copy"]["t0"] == t and runs["old_copy"]["t1"] == t + 9 and runs["old_copy"]["roams"] == 1
            assert runs["t"]["live"] is True
            dl = c.get("/api/run/old_copy?download=1")
            assert dl.status_code == 200 and "attachment" in dl.headers["content-disposition"]
            assert c.delete("/api/run/t").status_code == 409          # recording
            assert c.delete("/api/run/old_copy").json()["ok"]
            assert c.get("/api/run/old_copy").status_code == 404
            assert c.delete("/api/run/../t").status_code in (404, 409)


def test_setup_saved_on_the_server():
    from fastapi.testclient import TestClient
    with tempfile.TemporaryDirectory() as d:
        with TestClient(build_app(_args(d))) as c:
            assert c.get("/api/setup").json() == {}
            setup = {"charts": [{"id": "c1", "series": ["rssi"], "hidden": []}],
                     "layout": {"preset": "wide", "items": {"c1": {"x": 0, "y": 0, "w": 8, "h": 8}}}}
            assert c.put("/api/setup", json=setup).json()["ok"]
            got = c.get("/api/setup").json()
            assert got["charts"] == setup["charts"] and got["layout"] == setup["layout"]
            assert c.put("/api/setup", content=b"nope").status_code == 400
            assert c.put("/api/setup", json=[1]).status_code == 400
            assert c.put("/api/setup", json={"layout": {}}).status_code == 400
            assert c.put("/api/setup", content=b"x" * 300000).status_code == 413
            assert "setup" not in [r["name"] for r in c.get("/api/runs").json()]
        # a restart keeps it
        with TestClient(build_app(_args(d))) as c:
            assert c.get("/api/setup").json()["charts"] == setup["charts"]


def test_start_stop_named_run():
    from fastapi.testclient import TestClient
    with tempfile.TemporaryDirectory() as d:
        with TestClient(build_app(_args(d))) as c:
            r = c.post("/api/run/start?name=Office floor 2").json()
            assert r["run"] is None and r["waiting"]            # no iPhone data yet: no file
            assert not Path(d, "Office_floor_2.jsonl").exists() and c.get("/api/status").json()["rec_waiting"]
            _data(c)
            assert Path(d, "Office_floor_2.jsonl").exists()
            assert c.get("/api/status").json()["run"] == "Office_floor_2"
            c.post("/api/run/stop")
            assert c.get("/api/status").json()["run"] is None


def test_clock_from_browser_shifts_run():
    """A Pi that booted a day behind: the browser's time moves the run, nothing is lost."""
    from fastapi.testclient import TestClient
    from piroam import clock, models
    with tempfile.TemporaryDirectory() as d:
        old_helper, clock.HELPER = clock.HELPER, str(Path(d, "no-helper"))   # never touch the real clock
        models.CLOCK_OFFSET = -86400.0                                       # host a day behind
        try:
            with TestClient(build_app(_args(d, name=None))) as c:
                _data(c)
                stale = c.get("/api/status").json()
                assert abs(stale["time"] - (_t.time() - 86400)) < 5
                r = c.post(f"/api/clock?ts={_t.time()}").json()
                assert r["changed"] and r["how"] == "offset" and abs(r["delta_s"] - 86400) < 5
                assert abs(c.get("/api/status").json()["time"] - _t.time()) < 2
                runs = list(Path(d).glob("run_*.jsonl"))
                assert len(runs) == 1 and runs[0].stem == r["run"]
                lines = [json.loads(x) for x in runs[0].read_text().splitlines()]
                assert abs(lines[0]["meta"]["t0"] - _t.time()) < 10
                assert not c.post(f"/api/clock?ts={_t.time()}").json()["changed"]
        finally:
            models.CLOCK_OFFSET = 0.0
            clock.HELPER = old_helper
            clock.state.update(how=None, delta_s=None, at=None, source=None)


def _fake_pmd(monkeypatch, phone_ts, asynchronous):
    """A stand-in pymobiledevice3 whose phone clock reads phone_ts()."""
    import types
    from piroam.sources import ios_wifi
    monkeypatch.setattr(ios_wifi, "TOOL", "pymobiledevice3")

    class Lockdown:
        closed = False

        def get_value(self, key):
            assert key == "TimeIntervalSince1970"
            v = phone_ts()
            if asynchronous:
                async def a():
                    return v
                return a()
            return v

        def close(self):
            Lockdown.closed = True

    def create_using_usbmux(autopair=True, **kw):
        assert autopair is False                     # never pops a Trust dialog by itself
        assert kw.get("connection_type") == "USB"    # never a phone reached over Wi-Fi
        if asynchronous:
            async def a():
                return Lockdown()
            return a()
        return Lockdown()

    pkg = types.ModuleType("pymobiledevice3")
    mod = types.ModuleType("pymobiledevice3.lockdown")
    mod.create_using_usbmux = create_using_usbmux
    monkeypatch.setitem(sys.modules, "pymobiledevice3", pkg)
    monkeypatch.setitem(sys.modules, "pymobiledevice3.lockdown", mod)
    return Lockdown


def test_iphone_time_sync_and_async_api(monkeypatch):
    import asyncio
    from piroam import clock
    for asynchronous in (False, True):
        ld = _fake_pmd(monkeypatch, lambda: _t.time() + 3600, asynchronous)
        got = asyncio.run(clock.iphone_time())
        assert got is not None and abs(got - (_t.time() + 3600)) < 0.5
        assert ld.closed


def test_iphone_time_no_phone(monkeypatch):
    import asyncio
    from piroam import clock

    def boom(autopair=True, **kw):
        raise ConnectionError("no device")
    _fake_pmd(monkeypatch, _t.time, False)
    sys.modules["pymobiledevice3.lockdown"].create_using_usbmux = boom
    assert asyncio.run(clock.iphone_time()) is None


def test_clock_from_iphone_over_usb(monkeypatch):
    """A Pi that booted a day behind, with the iPhone plugged in: the clock and
    the run are put right without any browser."""
    from fastapi.testclient import TestClient
    from piroam import clock, models
    from piroam.sources import ios_wifi

    async def no_wifi(**kw):
        return
        yield
    monkeypatch.setattr(ios_wifi, "wifi_events", no_wifi)
    monkeypatch.setattr(clock, "_ntp_synced", lambda: False)
    _fake_pmd(monkeypatch, _t.time, False)
    with tempfile.TemporaryDirectory() as d:
        monkeypatch.setattr(clock, "HELPER", str(Path(d, "no-helper")))   # never touch the real clock
        models.CLOCK_OFFSET = -86400.0
        try:
            args = _args(d, name=None)
            args.wifi, args.phone_tool = "ios", "pymobiledevice3"
            with TestClient(build_app(args)) as c:
                for _ in range(50):
                    if (c.get("/api/status").json().get("clock") or {}).get("source") == "iPhone":
                        break
                    _t.sleep(0.05)
                s = c.get("/api/status").json()
                assert s["clock"]["source"] == "iPhone" and s["clock"]["how"] == "offset"
                assert abs(s["time"] - _t.time()) < 2
                assert not list(Path(d).glob("run_*.jsonl"))       # no data yet: no run
                _data(c)                                           # the first data: the run, on the right time
                s = c.get("/api/status").json()
                runs = list(Path(d).glob("run_*.jsonl"))
                assert len(runs) == 1 and runs[0].stem == s["run"]
                assert abs(json.loads(runs[0].read_text().splitlines()[0])["meta"]["t0"] - _t.time()) < 10
        finally:
            models.CLOCK_OFFSET = 0.0
            clock.state.update(how=None, delta_s=None, at=None, source=None)


def test_no_phone_clock_flag(monkeypatch):
    from fastapi.testclient import TestClient
    from piroam import clock
    from piroam.sources import ios_wifi

    async def no_wifi(**kw):
        return
        yield
    called = []

    async def spy():
        called.append(1)
    monkeypatch.setattr(ios_wifi, "wifi_events", no_wifi)
    monkeypatch.setattr(clock, "iphone_time", spy)
    with tempfile.TemporaryDirectory() as d:
        args = _args(d)
        args.wifi, args.phone_clock = "ios", False
        with TestClient(build_app(args)) as c:
            c.get("/api/status")
            _t.sleep(0.1)
    assert not called


def test_usb_iphone_ignores_phone_over_wifi(monkeypatch):
    """A phone the computer reaches only over Wi-Fi is not read: that link drops
    after a few seconds. Only a phone on the USB cable counts."""
    import asyncio
    import types
    from piroam.sources import ios_wifi
    Lockdown = _fake_pmd(monkeypatch, _t.time, False)
    Lockdown.get_value = lambda self, key: "Test phone" if key == "DeviceName" else _t.time()
    devices = []
    mux = types.ModuleType("pymobiledevice3.usbmux")
    mux.list_devices = lambda: devices
    monkeypatch.setitem(sys.modules, "pymobiledevice3.usbmux", mux)
    sys.modules["pymobiledevice3"].usbmux = mux

    devices[:] = [types.SimpleNamespace(serial="NET1", connection_type="Network", is_usb=False)]
    assert asyncio.run(ios_wifi.usb_iphone()) is None
    devices.append(types.SimpleNamespace(serial="USB1", connection_type="USB", is_usb=True))
    assert asyncio.run(ios_wifi.usb_iphone()) == ("USB1", "Test phone")


def _fake_idevice(monkeypatch, d, phone_offset=0.0, conn="Usb"):
    """Stand-in idevice programs (idevice_id, idevice-tools) as small shell scripts."""
    import os
    from piroam.sources import ios_wifi
    ids = Path(d, "idevice_id")
    ids.write_text("#!/bin/sh\ncat <<'EOF'\n[\n    UsbmuxdDevice {\n        connection_type: %s,\n"
                   "        udid: \"UDID-1\",\n        device_id: 7,\n    },\n]\nEOF\n" % conn)
    tools = Path(d, "idevice-tools")
    tools.write_text("#!/bin/sh\n"
                     "case \"$*\" in\n"
                     "  *'lockdown get DeviceName'*) echo '\"Lab phone\"' ;;\n"
                     "  *'lockdown get TimeIntervalSince1970'*) python3 -c 'import time; print(time.time() + %s)' ;;\n"
                     "  *syslog_relay*) echo 'Dec  6 18:35:25 Lab-phone wifid(WiFiPolicy)[1] <Notice>: hello' ;;\n"
                     "  *) exit 2 ;;\nesac\n" % phone_offset)
    for f in (ids, tools):
        f.chmod(0o755)
    monkeypatch.setenv("PIROAM_IDEVICE", str(tools))
    monkeypatch.setattr(ios_wifi, "TOOL", "auto")
    monkeypatch.setattr(ios_wifi, "PHONE", dict(ios_wifi.PHONE, udid=None))
    return tools


def test_parse_idevice_id():
    from piroam.sources.ios_wifi import parse_idevice_id
    out = """[
    UsbmuxdDevice {
        connection_type: Usb,
        udid: "00008140-0006109E1AE3001C",
        device_id: 168,
    },
    UsbmuxdDevice {
        connection_type: Network,
        udid: "AAAA",
        device_id: 3,
    },
]"""
    assert parse_idevice_id(out) == [("00008140-0006109E1AE3001C", "Usb"), ("AAAA", "Network")]


def test_idevice_reader_finds_usb_phone_and_clock(monkeypatch):
    import asyncio
    from piroam import clock
    from piroam.sources import ios_wifi
    with tempfile.TemporaryDirectory() as d:
        _fake_idevice(monkeypatch, d, phone_offset=3600)
        assert ios_wifi.phone_tool() == "idevice"
        assert asyncio.run(ios_wifi.usb_iphone()) == ("UDID-1", "Lab phone")
        got = asyncio.run(clock.iphone_time())
        assert got is not None and abs(got - (_t.time() + 3600)) < 1.0


def test_idevice_ignores_phone_over_wifi(monkeypatch):
    import asyncio
    from piroam.sources import ios_wifi
    with tempfile.TemporaryDirectory() as d:
        _fake_idevice(monkeypatch, d, conn="Network")
        assert asyncio.run(ios_wifi.usb_iphone()) is None


def test_idevice_log_lines_parse():
    """idevice prints classic syslog lines; the parser reads them like pymobiledevice3's."""
    from piroam.sources.ios_wifi import events_from_lines
    line = ("Dec  6 18:35:25 Lab-phone wifid(WiFiPolicy)[32346] <Notice>: "
            "__WiFiLQAMgrLogStats(TGN:Stationary): InfraUptime:523.6secs Channel: 132 Bandwidth: 40Mhz "
            "Rssi: -67 {-73 -68} Cca: 75 (S:0 O:70 I:4) Snr: 28 BcnPer: 0.0% (0, 53.0%) TxFrames: 12 "
            "TxReTrans: 0 TxFail: 0 TxRetryRatio: 0.0% TxPer: 0.0% RxFrames: 3 RxRetryRatio: 0.0% "
            "TxRate: 458800 RxRate: 412900 FBRate: 275300 NoiseFloor: -93")
    evs = [e for e in events_from_lines([(_t.time(), line)], full_log=True) if e.kind == "stats"]
    assert evs and evs[0].rssi == -67 and evs[0].channel == 132
