# SPDX-License-Identifier: AGPL-3.0-only
# PiRoam, Copyright (C) 2026 Kjetil Teigen Hansen (TeigenRF) and PiRoam contributors. See LICENSE.
"""PiRoam entry for the WLAN Pi front panel (FPMS): Apps > PiRoam.

Installed into fpms/modules/apps/piroam.py by install-wlanpi.sh. Start and
Stop drive the piroam systemd service; Status shows whether the iPhone is
plugged in, whether its Wi-Fi log is coming in, and the dashboard address.
"""
import json
import subprocess
import urllib.request

from fpms.modules.pages.alert import Alert
from fpms.modules.pages.display import Display
from fpms.modules.pages.pagedtable import PagedTable

SERVICE = "piroam"
PORT = 8080


class PiRoam:
    def __init__(self, g_vars):
        self.display_obj = Display(g_vars)
        self.paged_table_obj = PagedTable(g_vars)
        self.alert_obj = Alert(g_vars)

    @staticmethod
    def running():
        return subprocess.run(["/bin/systemctl", "is-active", "--quiet", SERVICE]).returncode == 0

    @staticmethod
    def iphone_plugged():
        try:
            out = subprocess.check_output(["/usr/bin/lsusb"], timeout=3).decode()
        except Exception:
            return False
        return any("Apple" in ln and ("iPhone" in ln or "iPad" in ln or "05ac:" in ln) for ln in out.splitlines())

    @staticmethod
    def addresses():
        try:
            ips = subprocess.check_output(["/bin/hostname", "-I"], timeout=3).decode().split()
        except Exception:
            return []
        # USB OTG link (198.18.x) last: the phone cannot reach it
        return sorted((ip for ip in ips if ":" not in ip), key=lambda ip: ip.startswith("198.18."))

    @staticmethod
    def live_status():
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/api/status", timeout=1.5) as r:
                return json.loads(r.read().decode())
        except Exception:
            return None

    @staticmethod
    def wait_state(active, seconds=20):
        """Poll the service until it is (in)active; never blocks the panel longer."""
        import time
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if PiRoam.running() == active:
                return True
            time.sleep(0.5)
        return False

    def ctl(self, g_vars, action):
        if g_vars["result_cache"]:
            g_vars["disable_keys"] = False
            return True
        g_vars["drawing_in_progress"] = True
        g_vars["disable_keys"] = True
        try:
            self._ctl(g_vars, action)
        except Exception as e:  # never leave the panel stuck
            self.alert_obj.display_alert_error(g_vars, f"Error: {e}"[:60])
        finally:
            g_vars["result_cache"] = True
            g_vars["display_state"] = "page"
            g_vars["drawing_in_progress"] = False

    def _ctl(self, g_vars, action):
        if action == "start":
            if self.running():
                self.alert_obj.display_alert_info(g_vars, "Already running.", title="PiRoam")
                return
            self.alert_obj.display_popup_alert(g_vars, "Starting...")
            subprocess.run(["/bin/systemctl", "start", "--no-block", SERVICE], timeout=10)
            # "active" right after launch is not enough: a service that crashes at
            # once is active for a moment, so it must still be up a few seconds later
            import time
            if self.wait_state(True, 20):
                time.sleep(5)
            if self.running():
                ip = (self.addresses() or ["?"])[0]
                self.alert_obj.display_alert_info(g_vars, f"Started. {ip}:{PORT}", title="PiRoam")
            else:
                self.alert_obj.display_alert_error(g_vars, "Start failed. Check logs.")
        elif action == "stop":
            if not self.running():
                self.alert_obj.display_alert_error(g_vars, "Already stopped.")
                return
            self.alert_obj.display_popup_alert(g_vars, "Stopping...")
            subprocess.run(["/bin/systemctl", "stop", "--no-block", SERVICE], timeout=10)
            if self.wait_state(False, 20):
                self.alert_obj.display_alert_info(g_vars, "Stopped. Run saved.", title="PiRoam")
            else:
                self.alert_obj.display_alert_error(g_vars, "Still stopping, check Status.")
        else:
            lines = []
            on = self.running()
            lines.append(f"Service: {'running' if on else 'stopped'}")
            lines.append(f"iPhone: {'plugged in' if self.iphone_plugged() else 'not found'}")
            if on:
                s = self.live_status()
                if s:
                    age = s.get("wifi_age_s")
                    lines.append("Wi-Fi log: " + ("live" if age is not None and age < 20 else "no data"))
                    link = s.get("link") or {}
                    if link.get("rssi") is not None:
                        lines.append(f"RSSI {int(link['rssi'])} SNR {int(link.get('snr') or 0)}")
                    if link.get("channel"):
                        lines.append(f"{link.get('band', '?')}G ch{link['channel']}")
                    lines.append(f"Roams: {s.get('roams', 0)}")
                    if s.get("run"):
                        lines.append(f"Run: {s['run'].replace('run_', '')}")
            for ip in self.addresses():
                lines.append(f"{ip}:{PORT}")
            self.paged_table_obj.display_list_as_paged_table(
                g_vars, lines, title="PiRoam" + (" On" if on else " Off"))

    def piroam_start(self, g_vars):
        self.ctl(g_vars, "start")

    def piroam_stop(self, g_vars):
        self.ctl(g_vars, "stop")

    def piroam_status(self, g_vars):
        self.ctl(g_vars, "status")
