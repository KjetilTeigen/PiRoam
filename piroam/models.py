# SPDX-License-Identifier: AGPL-3.0-only
# PiRoam, Copyright (C) 2026 Kjetil Teigen Hansen (TeigenRF) and PiRoam contributors. See LICENSE.
"""PiRoam data models.

Plain dataclasses (stdlib only) so the parsers can be imported and tested
without pulling in pydantic. Every record is serialised into one envelope
and written as a line of JSONL, and broadcast live over the WebSocket.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field, asdict
from typing import Any, Optional


# seconds added to the system clock when it is wrong and cannot be set
# (a Raspberry Pi has no battery clock); see clock.py
CLOCK_OFFSET = 0.0


def now() -> float:
    return time.time() + CLOCK_OFFSET


@dataclass
class WifiEvent:
    """A Wi-Fi roaming / link event parsed from the iPhone's wifid log."""
    ts: float
    # roam_start | roam_target | roam_done | assoc | disassoc |
    # rssi (periodic link RSSI) | lqm (link quality) | bss (current AP) |
    # scan_bss (a scan candidate, in target_bssid)
    kind: str
    bssid: Optional[str] = None     # home / current AP
    ssid: Optional[str] = None
    snr: Optional[int] = None
    cca: Optional[int] = None       # channel busy %
    tx_mbps: Optional[float] = None
    rx_mbps: Optional[float] = None
    target_bssid: Optional[str] = None
    rssi: Optional[int] = None
    rssi_boosted: Optional[int] = None
    rssi_score: Optional[int] = None
    channel: Optional[int] = None
    band: Optional[str] = None      # "2.4" | "5" | "6"
    width_mhz: Optional[int] = None
    reason: Optional[int] = None    # Apple roamReason code
    roam_type: Optional[int] = None # Apple roamType code
    extra: dict = field(default_factory=dict)  # kind-specific fields (see ios_wifi.py)
    raw: Optional[str] = None


@dataclass
class L4Sample:
    ts: float
    url: str
    mbps: Optional[float] = None
    ttfb_ms: Optional[float] = None
    rtt_ms: Optional[float] = None
    ok: bool = True
    err: Optional[str] = None


# src label -> payload type
_SRC = {
    WifiEvent: "wifi",
    L4Sample: "l4",
}


def envelope(rec: Any, t0: Optional[float] = None) -> dict:
    """Wrap a record in the common envelope written to JSONL / sent over WS."""
    src = _SRC[type(rec)]
    ts = rec.ts
    return {
        "ts": ts,
        "t_rel": round(ts - t0, 3) if t0 else None,
        "src": src,
        "kind": getattr(rec, "kind", src),
        "data": asdict(rec),
    }
