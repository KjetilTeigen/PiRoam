# SPDX-License-Identifier: AGPL-3.0-only
# PiRoam, Copyright (C) 2026 Kjetil Teigen Hansen (TeigenRF) and PiRoam contributors. See LICENSE.
"""Active L4 capacity / latency probe, run from the WLAN Pi (or Mac).

Downloads a URL and reports throughput, time-to-first-byte and a simple RTT so
you can see how the link behaves across a roam. Pure-ish; needs aiohttp at run
time only.
"""
from __future__ import annotations

from typing import AsyncIterator

from ..models import L4Sample, now


async def l4_samples(url: str, interval: float = 1.0,
                     max_bytes: int = 8 * 1024 * 1024) -> AsyncIterator[L4Sample]:
    import asyncio
    import time
    import aiohttp

    async with aiohttp.ClientSession() as session:
        while True:
            t0 = time.perf_counter()
            got = 0
            ttfb = None
            try:
                async with session.get(url) as resp:
                    async for chunk in resp.content.iter_chunked(64 * 1024):
                        if ttfb is None:
                            ttfb = (time.perf_counter() - t0) * 1000
                        got += len(chunk)
                        if got >= max_bytes:
                            break
                dt = time.perf_counter() - t0
                mbps = (got * 8 / dt / 1e6) if dt > 0 else None
                yield L4Sample(ts=now(), url=url, mbps=round(mbps, 2) if mbps else None,
                               ttfb_ms=round(ttfb, 1) if ttfb else None, ok=True)
            except Exception as e:  # noqa: BLE001
                yield L4Sample(ts=now(), url=url, ok=False, err=str(e))
            await asyncio.sleep(interval)
