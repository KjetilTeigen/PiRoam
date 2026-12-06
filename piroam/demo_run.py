# SPDX-License-Identifier: AGPL-3.0-only
# PiRoam, Copyright (C) 2026 Kjetil Teigen Hansen (TeigenRF) and PiRoam contributors. See LICENSE.
"""Write a made-up but realistic run: an 18 minute walk through an office.

Every value is invented (the BSSIDs are locally administered 02:... addresses),
so the file is safe to share. It fills every metric PiRoam shows: RSSI per
antenna, noise, SNR, CCA self / other / interference, beacon loss, retries,
Tx PER, PHY rates, latency, link scores, roams with candidates and timing, a
join and a link drop. Used for the README pictures and for trying the
dashboard without a phone: `piroam --demo` writes it into the runs folder
(Runs > demo_office_walk > Replay), or

    python -m piroam.demo_run runs/demo_office_walk.jsonl
"""
from __future__ import annotations

import json
import math
import random
import sys
from datetime import datetime

SSID = "PiRoam-Demo"
T0 = datetime(2026, 12, 3, 10, 0, 0).timestamp()
# name, bssid, band, channel, width, noise floor
APS = {
    "lobby6": ("02:00:5e:10:00:16", "6", 37, 160, -95),
    "lobby": ("02:00:5e:10:00:11", "5", 36, 80, -93),
    "east": ("02:00:5e:20:00:11", "5", 100, 80, -92),
    "cafe": ("02:00:5e:30:00:24", "2.4", 6, 20, -88),
    "west": ("02:00:5e:40:00:11", "5", 149, 80, -93),
}
# the walk: AP, seconds, RSSI at start and end, CCA other (busy), CCA interference, motion
WALK = [
    ("lobby6", 150, -48, -71, 6, 1, "stationary"),
    ("lobby", 170, -58, -76, 12, 2, "moving"),
    ("east", 210, -55, -77, 48, 4, "moving"),        # a busy channel: neighbours on 100
    ("cafe", 150, -60, -74, 30, 38, "moving"),       # 2.4 GHz with a microwave oven
    ("west", 160, -52, -80, 10, 3, "moving"),
    ("drop", 12, None, None, 0, 0, "moving"),        # coverage hole: link lost
    ("west", 228, -66, -54, 9, 2, "stationary"),
]
FIELDS = ("bssid", "ssid", "snr", "cca", "tx_mbps", "rx_mbps", "target_bssid", "rssi",
          "rssi_boosted", "rssi_score", "channel", "band", "width_mhz", "reason", "roam_type")
MAX_PHY = {("6", 160): 2401.9, ("5", 80): 1201.0, ("2.4", 20): 286.8}

rnd = random.Random(7)
out: list[dict] = []


def rec(t: float, kind: str, extra: dict | None = None, **d) -> None:
    data = {"ts": t, "kind": kind, **{k: None for k in FIELDS}, "extra": extra or {}, "raw": None}
    data.update(d)
    out.append({"ts": t, "t_rel": round(t - T0, 3), "src": "wifi", "kind": kind, "data": data})


def phy(band: str, width: int, snr: float) -> float:
    q = max(0.06, min(1.0, (snr - 8) / 32))
    return round(MAX_PHY[(band, width)] * q ** 1.4 * rnd.uniform(0.92, 1.0), 1)


def join(t: float, ap: str, rssi: int) -> float:
    bssid, band, ch, w, _ = APS[ap]
    rec(t, "join", {"error": 0, "assoc_ms": 38, "auth_ms": 64, "linkup_ms": 112,
                    "ipv4_ms": 410, "auto": True}, ssid=SSID)
    rec(t + 0.1, "assoc", {"security": "wpa3-personal", "phy": "ax"}, bssid=bssid, ssid=SSID,
        rssi=rssi, channel=ch, band=band, width_mhz=w)
    rec(t + 0.2, "link_state", {"from": "ASSOCIATED", "event": "LINK_UP", "state": "LINK_UP"})
    rec(t + 0.3, "ap_env", {"environment": "Tri Band AP" if ap.startswith("lobby") else "Dual Band AP",
                            "bss_count": 3 if ap.startswith("lobby") else 2}, bssid=bssid, ssid=SSID)
    rec(t + 1.5, "rrm", {"neighbor_report_req": 5})
    return t + 2


def roam(t: float, src: str, dst: str, from_rssi: int, to_rssi: int, reason: str) -> None:
    fb, fband, fch, _, fnoise = APS[src]
    tb, tband, tch, tw, tnoise = APS[dst]
    ms = rnd.choice([18, 22, 27, 31, 46, 64, 112, 240])
    cands = [{"bssid": tb, "rssi": to_rssi, "channel": tch, "score": 88, "load": rnd.randint(5, 40)}]
    for name in rnd.sample([a for a in APS if a not in (src, dst)], 2):
        b, _, ch, _, _ = APS[name]
        cands.append({"bssid": b, "rssi": to_rssi - rnd.randint(4, 14), "channel": ch,
                      "score": rnd.randint(40, 80), "load": rnd.randint(5, 60)})
    rec(t - 2.4, "roam_eval", {"wait_for_roam": True, "candidate_found": True,
                               "last_scan_age_s": 2.1, "edge_bss": True})
    rec(t - 1.2, "roam_start", {"status": 0, "reason_text": reason}, reason=1)
    rec(t - 1.1, "roam_trigger", {"trigger_dbm": -75, "delta_db": 8}, bssid=fb, rssi=from_rssi,
        reason=1, roam_type=0)
    for c in cands:
        rec(t - 0.6, "roam_target", {"load_aac": c["load"] * 300, "chan_free": 200 - c["load"]},
            target_bssid=c["bssid"], rssi=c["rssi"], channel=c["channel"])
    rec(t, "roam_done", {"from_bssid": fb, "from_channel": fch, "from_rssi": from_rssi, "roam_ms": ms,
                         "reason_text": reason, "candidates": cands},
        bssid=tb, ssid=SSID, rssi=to_rssi, channel=tch, band=tband, width_mhz=tw, reason=1)
    rec(t + 0.05, "roam_counters", {"numroamscanattempts": rnd.randint(1, 3), "numfullband": 0,
                                    "numpartial": 1, "numroamaborts": 0,
                                    "numroamoperationtimeouts": 0, "numroamoperationfailed": 0,
                                    "packetslost_aqm": rnd.randint(0, 6), "packetlost_subq": 0},
        bssid=tb)


def write(path: str) -> int:
    """Write the demo run to path; returns the number of records."""
    out.clear()
    rnd.seed(7)
    t = join(T0, WALK[0][0], WALK[0][2])
    prev, dropped = None, False
    for ap, dur, r0, r1, busy, intf, motion in WALK:
        if ap == "drop":
            rec(t, "link_state", {"from": "LINK_UP", "event": "BEACON_LOST", "state": "LINK_DOWN"})
            t, dropped = t + dur, True
            continue
        bssid, band, ch, w, noise = APS[ap]
        if dropped:
            t, dropped = join(t, ap, r0), False      # back after the coverage hole
        elif prev and prev[0] != ap:
            roam(t, prev[0], ap, prev[1], r0, "Low RSSI" if prev[1] < -74 else "Better AP")
        end, last_rssi, k = t + dur, None, 0
        while t < end:
            f = (t - (end - dur)) / dur
            rssi = round(r0 + (r1 - r0) * f + 3 * math.sin(t / 7) + rnd.gauss(0, 1.6))
            n = noise + rnd.choice([0, 0, 1, -1])
            snr = rssi - n
            if rssi != last_rssi:
                rec(t, "rssi", {"noise": n, "chains": [rssi + rnd.randint(-1, 1), rssi - rnd.randint(2, 7)]},
                    rssi=rssi, snr=snr)
                last_rssi = rssi
            if k % 5 == 0:
                weak = max(0.0, (-rssi - 70) / 10)
                spike = 25 if ap == "cafe" and 40 < (t - (end - dur)) < 85 else 0     # the oven is on
                c_self = max(0, round(rnd.gauss(7, 2)))
                c_other = max(0, round(busy * (1 + 0.25 * math.sin(t / 23)) + rnd.gauss(0, 3)))
                c_intf = max(0, round(intf + spike + rnd.gauss(0, 2)))
                cca = min(100, c_self + c_other + c_intf)
                retry = min(100, round(3 + 9 * weak + c_intf * 0.45 + c_other * 0.12 + rnd.uniform(0, 3), 1))
                tx = phy(band, w, snr - c_intf * 0.15)
                rec(t, "stats", {
                    "motion": motion, "noise": n, "chains": [rssi + rnd.randint(-1, 1), rssi - rnd.randint(2, 7)],
                    "cca_self": c_self, "cca_other": c_other, "cca_intf": c_intf,
                    "bcn_per": round(max(0.0, 22 * weak + c_intf * 0.25 + rnd.uniform(-1, 1.5)), 1),
                    "tx_per": round(min(60, retry * 0.35), 1), "tx_retry_ratio": retry,
                    "rx_retry_ratio": round(min(100, retry * 0.4 + rnd.uniform(0, 2)), 1),
                    "fb_mbps": round(tx * 0.55, 1), "tx_frames": rnd.randint(80, 900)},
                    ssid=SSID, rssi=rssi, snr=snr, cca=cca, channel=ch, band=band, width_mhz=w,
                    tx_mbps=tx, rx_mbps=phy(band, w, snr + 2))
                rec(t + 0.01, "bss", {}, bssid=bssid, ssid=SSID)
                p95 = round(8 + 6 * weak ** 2 * 10 + c_intf * 1.6 + c_other * 0.6 + rnd.uniform(0, 12))
                rec(t + 0.02, "lqa", {"lqa": max(1.0, round(5 - weak * 1.5 - c_intf / 25 - c_other / 60)),
                                      "p50_lat": round(2 + p95 / 12 + rnd.uniform(0, 2)), "p95_lat": p95})
                rec(t + 0.03, "roam_eval", {"wait_for_roam": True, "candidate_found": False,
                                            "last_scan_age_s": 30.0, "edge_bss": rssi < -72})
            t += 1
            k += 1
        prev = (ap, last_rssi)
    out.sort(key=lambda e: e["ts"])
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(json.dumps({"meta": {"name": "demo_office_walk", "t0": T0}}) + "\n")
        for e in out:
            fh.write(json.dumps(e) + "\n")
    return len(out)


if __name__ == "__main__":
    p = sys.argv[1] if len(sys.argv) > 1 else "runs/demo_office_walk.jsonl"
    print(f"{p}: {write(p)} records")
