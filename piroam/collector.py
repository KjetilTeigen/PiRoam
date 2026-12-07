# SPDX-License-Identifier: AGPL-3.0-only
# PiRoam, Copyright (C) 2026 Kjetil Teigen Hansen (TeigenRF) and PiRoam contributors. See LICENSE.
"""Collector: runs the configured sources, writes one fused JSONL run file
(plus an optional raw device log), and pushes everything live into the Hub."""
from __future__ import annotations

import asyncio
import json
import logging
import time
from pathlib import Path
from typing import Optional

from .hub import Hub, shift_env
from .models import envelope, now

log = logging.getLogger("piroam")


class Collector:
    def __init__(self, hub: Hub, runs_dir: str = "runs", raw: bool = False) -> None:
        self.hub = hub
        self.runs_dir = Path(runs_dir)
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        self.raw_enabled = raw
        self._fh = None
        self._raw_fh = None
        self._t0: Optional[float] = None
        self.run_name: Optional[str] = None
        self._tasks: list[asyncio.Task] = []
        # a run starts when the first measurement arrives, not before: no empty
        # run files while PiRoam waits for the iPhone
        self.waiting = False
        self._want_name: Optional[str] = None
        self._buf: list[dict] = []

    # --- run file ---
    DATA_SRC = ("wifi", "l4", "mock")

    def start_run(self, name: Optional[str] = None) -> Optional[str]:
        """Record a new run from the next measurement on (the file is made then)."""
        self.stop_run()
        self.waiting = True
        self._want_name = name
        self._buf = []
        self._t0 = now()
        return None

    def _open_run(self) -> str:
        self.waiting = False
        name = self._want_name
        self._t0 = now()
        self._auto_name = not name
        self.run_name = name or time.strftime("run_%Y%m%d_%H%M%S", time.localtime(self._t0))
        path = self.runs_dir / f"{self.run_name}.jsonl"
        self._fh = path.open("w", encoding="utf-8")
        self._fh.write(json.dumps({"meta": {"name": self.run_name, "t0": self._t0}}) + "\n")
        self._fh.flush()
        if self.raw_enabled:
            self._raw_fh = (self.runs_dir / f"{self.run_name}.log").open("w", encoding="utf-8")
        for env in self._buf:          # what came before the first measurement (clock notes)
            self._fh.write(json.dumps(env) + "\n")
        self._buf = []
        self._fh.flush()
        log.info("recording %s", self.run_name)
        return str(path)

    def shift_time(self, delta: float) -> None:
        """The host clock was wrong and is now right (set from the browser): move
        everything this run recorded so far by delta, and give an auto-named run
        the name of its real start time. Nothing recorded is lost."""
        self.hub.shift_time(delta)
        for env in self._buf:
            shift_env(env, delta)
        if not self._fh or not self.run_name:
            return
        old = self.runs_dir / f"{self.run_name}.jsonl"
        self._fh.close()
        self._t0 += delta
        name = self.run_name
        if self._auto_name:
            name = time.strftime("run_%Y%m%d_%H%M%S", time.localtime(self._t0))
            n = 1
            while name != self.run_name and (self.runs_dir / f"{name}.jsonl").exists():
                n += 1
                name = time.strftime("run_%Y%m%d_%H%M%S", time.localtime(self._t0)) + f"_{n}"
        new = self.runs_dir / f"{name}.jsonl"
        tmp = new.with_suffix(".jsonl.tmp")
        with old.open(encoding="utf-8") as src, tmp.open("w", encoding="utf-8") as dst:
            for line in src:
                try:
                    env = json.loads(line)
                except ValueError:
                    continue
                if "meta" in env:
                    env["meta"]["t0"] = self._t0
                    env["meta"]["name"] = name
                    env["meta"]["clock_shift_s"] = round(delta, 3)
                else:
                    shift_env(env, delta)
                dst.write(json.dumps(env) + "\n")
        tmp.replace(new)
        if new != old:
            old.unlink(missing_ok=True)
        log.info("clock corrected by %.1f s: run %s -> %s", delta, self.run_name, name)
        self.run_name = name
        self._fh = new.open("a", encoding="utf-8")

    def stop_run(self) -> None:
        for fh in (self._fh, self._raw_fh):
            if fh:
                fh.close()
        self._fh = self._raw_fh = None
        self.run_name = None
        self.waiting = False
        self._buf = []

    def write_raw(self, ts: float, line: str) -> None:
        if self._raw_fh:
            self._raw_fh.write(f"{ts:.3f}\t{line}\n")

    def record(self, rec) -> None:
        env = envelope(rec, self._t0)
        if self.waiting:
            if env.get("src") in self.DATA_SRC:
                self._open_run()
                env = envelope(rec, self._t0)
            elif len(self._buf) < 200:
                self._buf.append(env)
        if self._fh:
            self._fh.write(json.dumps(env) + "\n")
            self._fh.flush()
        self.hub.publish(env)

    # --- sources ---
    async def _pump(self, agen) -> None:
        try:
            async for rec in agen:
                self.record(rec)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("source failed")

    def add_source(self, agen) -> None:
        self._tasks.append(asyncio.create_task(self._pump(agen)))

    async def stop(self) -> None:
        for t in self._tasks:
            t.cancel()
        for t in self._tasks:
            try:
                await t
            except asyncio.CancelledError:
                pass
        self._tasks.clear()
        self.stop_run()
