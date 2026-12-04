# SPDX-License-Identifier: AGPL-3.0-only
# PiRoam, Copyright (C) 2026 Kjetil Teigen Hansen (TeigenRF) and PiRoam contributors. See LICENSE.
"""Synthetic source so the dashboard runs with no phone attached.

Emits a believable walk shaped like the iOS 27 wifid data: a 5 s-style link
summary (stats) every interval, RSSI drifting down until a roam fires, plus the
roam evaluation flag going to "edge" before the roam.
"""
from __future__ import annotations

import asyncio
import random
from typing import AsyncIterator

from ..models import WifiEvent, now

_APS = [("aa:bb:cc:00:00:11", 36), ("aa:bb:cc:00:00:22", 100), ("aa:bb:cc:00:00:33", 149)]


async def mock_stream(interval: float = 1.0) -> AsyncIterator[WifiEvent]:
    ap = 0
    rssi = -55
    while True:
        rssi -= random.randint(0, 4)
        bssid, ch = _APS[ap]
        edge = rssi < -72
        yield WifiEvent(ts=now(), kind="roam_eval", extra={
            "wait_for_roam": True, "candidate_found": edge, "last_scan_age_s": 5.0, "edge_bss": edge})
        if rssi < -78:
            ap = (ap + 1) % len(_APS)
            bssid, ch = _APS[ap]
            rssi = -50 + random.randint(-3, 3)
            yield WifiEvent(ts=now(), kind="roam_done", ssid="DemoNet", bssid=bssid, rssi=rssi,
                            channel=ch, band="5", width_mhz=80, raw="mock roam")
        cca = random.randint(10, 45)
        yield WifiEvent(
            ts=now(), kind="stats", ssid="DemoNet", bssid=bssid, rssi=rssi, snr=rssi + 93,
            cca=cca, channel=ch, band="5", width_mhz=80,
            tx_mbps=round(max(20, 600 + rssi * 6 + random.uniform(-40, 40)), 1),
            rx_mbps=round(max(20, 700 + rssi * 6 + random.uniform(-40, 40)), 1),
            extra={"motion": "moving", "noise": -93, "chains": [rssi, rssi - 6],
                   "cca_self": cca // 4, "cca_other": cca // 2, "cca_intf": cca // 4,
                   "bcn_per": max(0.0, round((-rssi - 65) * 3 + random.uniform(-2, 2), 1)),
                   "tx_retry_ratio": round(random.uniform(2, 20), 1),
                   "rx_retry_ratio": round(random.uniform(0, 5), 1)})
        yield WifiEvent(ts=now(), kind="lqa", extra={
            "lqa": 4, "p50_lat": random.randint(1, 5), "p95_lat": random.randint(5, 80)})
        await asyncio.sleep(interval)
