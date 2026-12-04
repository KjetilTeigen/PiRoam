# SPDX-License-Identifier: AGPL-3.0-only
# PiRoam, Copyright (C) 2026 Kjetil Teigen Hansen (TeigenRF) and PiRoam contributors. See LICENSE.
"""Add Apps > PiRoam (Status / Start / Stop) to the WLAN Pi front panel.

Usage: patch_fpms.py <path to fpms/fpms.py>
Safe to run again (does nothing when already patched). A wlanpi-fpms package
update replaces fpms.py, so re-run install-wlanpi.sh after one.
"""
import os
import sys
from pathlib import Path


def write_durable(path: Path, text: str) -> None:
    """Write via a temp file, fsync, then rename: after a power cut the file
    is either the old or the new version, never empty."""
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    fd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)

MARK = "# piroam-menu"

IMPORT_ANCHOR = "from .modules.apps.profiler import Profiler\n"
OLD_IMPORT = "from .modules.apps.piroam import PiRoam  " + MARK + "\n"
# guarded: a broken or missing add-on must never stop the whole front panel
IMPORT = f"""try:  {MARK}
    from .modules.apps.piroam import PiRoam  {MARK}
except Exception:  {MARK}: the menu starts anyway, the entry does nothing
    PiRoam = None  {MARK}
"""

FUNCS_ANCHOR = "    def kismet_start():\n"
FUNCS = f"""    def piroam_status():  {MARK}
        if PiRoam:
            PiRoam(g_vars).piroam_status(g_vars)

    def piroam_start():
        if PiRoam:
            PiRoam(g_vars).piroam_start(g_vars)

    def piroam_stop():
        if PiRoam:
            PiRoam(g_vars).piroam_stop(g_vars)

"""

MENU_ANCHOR = """                {
                    "name": "Kismet","""
MENU = f"""                {{
                    "name": "PiRoam",  {MARK}
                    "action": [
                        {{"name": "Status", "action": piroam_status}},
                        {{"name": "Start", "action": piroam_start}},
                        {{"name": "Stop", "action": piroam_stop}},
                    ],
                }},
"""


def patch(src: str) -> str:
    if MARK in src:
        # upgrade an earlier, unguarded patch in place
        # whole lines only: the guarded block contains the old line as a substring
        if "\n" + OLD_IMPORT in src:
            src = src.replace("\n" + OLD_IMPORT, "\n" + IMPORT)
            for name in ("status", "start", "stop"):
                src = src.replace(f"\n        PiRoam(g_vars).piroam_{name}(g_vars)\n",
                                  f"\n        if PiRoam:\n            PiRoam(g_vars).piroam_{name}(g_vars)\n")
        return src
    for anchor in (IMPORT_ANCHOR, FUNCS_ANCHOR, MENU_ANCHOR):
        if src.count(anchor) != 1:
            raise SystemExit(f"fpms.py layout changed, anchor not found once: {anchor.strip()!r}")
    src = src.replace(IMPORT_ANCHOR, IMPORT_ANCHOR + IMPORT)
    src = src.replace(FUNCS_ANCHOR, FUNCS + FUNCS_ANCHOR)
    src = src.replace(MENU_ANCHOR, MENU + MENU_ANCHOR)
    return src


if __name__ == "__main__":
    p = Path(sys.argv[1])
    old = p.read_text()
    new = patch(old)
    compile(new, str(p), "exec")          # never write a file that does not parse
    if new == old:
        print("FPMS menu already has PiRoam")
    else:
        if MARK not in old:               # keep the pristine original as the backup
            write_durable(p.with_suffix(".py.piroam-bak"), old)
        write_durable(p, new)
        print("FPMS menu: Apps > PiRoam is in place")
