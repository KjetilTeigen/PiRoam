# SPDX-License-Identifier: AGPL-3.0-only
# PiRoam, Copyright (C) 2026 Kjetil Teigen Hansen (TeigenRF) and PiRoam contributors. See LICENSE.
"""In-process fan-out hub: sources publish envelopes, WebSocket clients subscribe."""
from __future__ import annotations

import asyncio
from typing import Optional


def shift_env(env: dict, delta: float) -> None:
    if isinstance(env.get("ts"), (int, float)):
        env["ts"] += delta
    d = env.get("data")
    if isinstance(d, dict) and isinstance(d.get("ts"), (int, float)):
        d["ts"] += delta


class Hub:
    def __init__(self, backlog: int = 20000) -> None:
        self._subs: set[asyncio.Queue] = set()
        self._recent: list[dict] = []
        self._backlog = backlog

    def publish(self, env: dict) -> None:
        self._recent.append(env)
        if len(self._recent) > self._backlog:
            del self._recent[: len(self._recent) - self._backlog]
        for q in list(self._subs):
            try:
                q.put_nowait(env)
            except asyncio.QueueFull:
                pass

    def broadcast(self, env: dict) -> None:
        """Send to the open dashboards only, not kept for new ones (one-off notices)."""
        for q in list(self._subs):
            try:
                q.put_nowait(env)
            except asyncio.QueueFull:
                pass

    def shift_time(self, delta: float) -> None:
        """The host clock was corrected: move the backlog by the same amount."""
        for env in self._recent:
            shift_env(env, delta)

    def recent(self) -> list[dict]:
        return list(self._recent)

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=1000)
        self._subs.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._subs.discard(q)
