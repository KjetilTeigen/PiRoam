# SPDX-License-Identifier: AGPL-3.0-only
# PiRoam, Copyright (C) 2026 Kjetil Teigen Hansen (TeigenRF) and PiRoam contributors. See LICENSE.
"""Host clock fixed from the iPhone's or the browser's time.

A Raspberry Pi has no battery clock: without internet (NTP) a WLAN Pi boots
with whatever time it saved at the last shutdown, often hours or days off.
Two network-synced clocks can put it right:

- the plugged-in iPhone, read over the USB cable (lockdown value
  TimeIntervalSince1970), as soon as the phone is trusted;
- the device the dashboard is open on (a phone or laptop), which sends its time.

This module puts the host right:

1. the system clock, through a small root helper the WLAN Pi installer adds
   (allowed for the wlanpi user in /etc/sudoers.d/piroam), or else
2. an offset inside PiRoam only (models.now()), so the run files still
   carry the right time.

A Mac or a Pi with NTP is already right: nothing changes within TOLERANCE_S.
"""
from __future__ import annotations

import inspect
import logging
import os
import subprocess
import time
from typing import Optional

from . import models

HELPER = "/usr/local/sbin/piroam-settime"
TOLERANCE_S = 2.0
MIN_SANE = 1_700_000_000          # 2023-11: anything older is not a real clock

log = logging.getLogger("piroam")
state: dict = {"how": None, "delta_s": None, "at": None, "source": None}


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


def sync(client_ts: float, source: str = "browser") -> dict:
    """Bring the host time to client_ts. Returns {changed, delta_s, how, source}.
    delta_s is how far PiRoam's clock moved (source minus host before)."""
    if client_ts < MIN_SANE:
        return {"changed": False, "delta_s": None, "how": state["how"], "source": source,
                "error": f"{source} time not plausible"}
    delta = client_ts - models.now()
    if abs(delta) <= TOLERANCE_S:
        return {"changed": False, "delta_s": round(delta, 3), "how": state["how"], "source": source}
    if _ntp_synced():
        return {"changed": False, "delta_s": round(delta, 3), "how": "ntp", "source": source}
    if _set_system(client_ts):
        models.CLOCK_OFFSET = 0.0
        how = "system"
    else:
        models.CLOCK_OFFSET = client_ts - time.time()
        how = "offset"
    state.update(how=how, delta_s=round(delta, 3), at=client_ts, source=source)
    log.info("clock set from the %s: moved %+.1f s (%s)", source, delta, how)
    return {"changed": True, "delta_s": round(delta, 3), "how": how, "source": source}


async def _maybe(x):
    return (await x) if inspect.isawaitable(x) else x


async def iphone_time() -> Optional[float]:
    """The plugged-in iPhone's time, read over USB (usbmux + lockdown), as it is
    now. None when no trusted phone answers. Works with the sync and the async
    pymobiledevice3 API. The read takes about 1 ms; the half round trip is added.
    With idevice the call takes a program start (about 0.1 s); the middle counts."""
    from .sources import ios_wifi
    if ios_wifi.phone_tool() == "idevice":
        udid = ios_wifi.PHONE.get("udid")
        if not udid:
            found = await ios_wifi.usb_iphone()
            if not found:
                return None
            udid = found[0]
        v, a, b = await ios_wifi.idevice_value(udid, "TimeIntervalSince1970")
        try:
            v = float(v)
        except (TypeError, ValueError):
            return None
        if b - a > 1.5:
            return None                      # slow answer: cannot judge
        return time.time() + (v - (a + b) / 2)
    try:
        from pymobiledevice3.lockdown import create_using_usbmux
    except ImportError:
        return None
    ld = None
    try:
        ld = await _maybe(create_using_usbmux(autopair=False, connection_type="USB"))
        a = time.time()
        v = await _maybe(ld.get_value(key="TimeIntervalSince1970"))
        b = time.time()
        if not isinstance(v, (int, float)) or b - a > 1.0:
            return None                      # slow answer: cannot judge
        return time.time() + (float(v) - (a + b) / 2)
    except Exception:
        return None
    finally:
        close = getattr(ld, "close", None)
        if close:
            try:
                await _maybe(close())
            except Exception:
                pass


def info() -> Optional[dict]:
    return dict(state) if state["how"] else None
