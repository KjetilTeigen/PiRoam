# SPDX-License-Identifier: AGPL-3.0-only
# PiRoam, Copyright (C) 2026 Kjetil Teigen Hansen (TeigenRF) and PiRoam contributors. See LICENSE.
"""Host clock fixed from the browser's time.

A Raspberry Pi has no battery clock: without internet (NTP) a WLAN Pi boots
with whatever time it saved at the last shutdown, often hours or days off.
The dashboard sends the time of the device it is open on (a phone or laptop,
network synced) and this module puts the host right:

1. the system clock, through a small root helper the WLAN Pi installer adds
   (allowed for the wlanpi user in /etc/sudoers.d/piroam), or else
2. an offset inside PiRoam only (models.now()), so the run files still
   carry the right time.

A Mac or a Pi with NTP is already right: nothing changes within TOLERANCE_S.
"""
from __future__ import annotations

import os
import subprocess
import time
from typing import Optional

from . import models

HELPER = "/usr/local/sbin/piroam-settime"
TOLERANCE_S = 2.0
MIN_SANE = 1_700_000_000          # 2023-11: anything older is not a real clock

state: dict = {"how": None, "delta_s": None, "at": None}


def _set_system(ts: float) -> bool:
    if not os.path.exists(HELPER):
        return False
    try:
        r = subprocess.run(["sudo", "-n", HELPER, str(int(round(ts)))],
                           capture_output=True, timeout=5)
        return r.returncode == 0
    except Exception:
        return False


def _ntp_synced() -> bool:
    """True when the host keeps its own time (NTP): then no browser overrides it."""
    try:
        r = subprocess.run(["timedatectl", "show", "-p", "NTPSynchronized", "--value"],
                           capture_output=True, text=True, timeout=3)
        return r.stdout.strip() == "yes"
    except Exception:
        return False


def sync(client_ts: float) -> dict:
    """Bring the host time to client_ts. Returns {changed, delta_s, how}.
    delta_s is how far PiRoam's clock moved (browser minus host before)."""
    if client_ts < MIN_SANE:
        return {"changed": False, "delta_s": None, "how": state["how"], "error": "browser time not plausible"}
    delta = client_ts - models.now()
    if abs(delta) <= TOLERANCE_S:
        return {"changed": False, "delta_s": round(delta, 3), "how": state["how"]}
    if _ntp_synced():
        return {"changed": False, "delta_s": round(delta, 3), "how": "ntp"}
    if _set_system(client_ts):
        models.CLOCK_OFFSET = 0.0
        how = "system"
    else:
        models.CLOCK_OFFSET = client_ts - time.time()
        how = "offset"
    state.update(how=how, delta_s=round(delta, 3), at=client_ts)
    return {"changed": True, "delta_s": round(delta, 3), "how": how}


def info() -> Optional[dict]:
    return dict(state) if state["how"] else None
