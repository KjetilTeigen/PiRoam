# SPDX-License-Identifier: AGPL-3.0-only
# PiRoam, Copyright (C) 2026 Kjetil Teigen Hansen (TeigenRF) and PiRoam contributors. See LICENSE.
"""iPhone Wi-Fi roam telemetry.

The rich roam data (RSSI, roam reason, target-RSSI score, BTM) is NOT available
to any on-device app. It only exists in the phone's own `wifid` / CoreCapture
unified log, which we read over the USB cable. Two readers are provided:

  * any OS (default): the pymobiledevice3 CLI reads the connected iPhone's
    syslog over USB (usbmux). The classic syslog relay needs no lockdown tunnel
    and no Developer Mode, just a paired and trusted phone.
  * local: `log stream` reads THIS Mac's own Wi-Fi (quick self-test, or to
    survey from the Mac itself). Console.app can also stream a connected device
    live if you prefer a GUI.

Install Apple's "Wi-Fi for iOS" diagnostic profile first (developer.apple.com
/bug-reporting/profiles-and-logs) so wifid logs at full verbosity.

The parser below is pure and unit-tested. The log line text is Apple's format,
so the regexes track iOS, not any third-party tool; expect to tune them per
iOS version by capturing a few real roams with `log stream` and eyeballing.
"""
from __future__ import annotations

import json
import logging
import re
from typing import AsyncIterator, Optional

from ..models import WifiEvent, now

log = logging.getLogger("piroam.wifi")

# --- roam-event grammar (Apple wifid / CoreCapture log lines) ----------------

_MAC12 = r"([0-9a-fA-F]{12})"
_MACC = r"([0-9a-fA-F:]{11,17})"

RE_TARGET = re.compile(
    r"apTargetRSSIScore:\s*mac=" + _MAC12 +
    r"\s+chanSpec=\s*(\d+)\s+(\d)g\s+(\d+)MHz"
    r".*?rssi=(-?\d+)"
    r"(?:\s+rssiBoosted=(-?\d+))?"
    r"(?:.*?rssiScore=(\d+))?"
    r"(?:.*?loadAAC=(\d+))?(?:.*?chanFree=(\d+))?"
)
# LQM-WiFi-Roam: roamReason=1 roamType=2 home(bssid=0211223344a1 chanSpec= 85 6g 160MHz u rssi=-71)
#   prof[0](flags=0x1818 trigger=-70 delta=12) userOverride=0
RE_ROAM = re.compile(
    r"roamReason=(\d+)\s+roamType=(\d+).*?home\(bssid=" + _MAC12 +
    r"(?:.*?rssi=(-?\d+))?(?:.*?trigger=(-?\d+))?(?:.*?delta=(\d+))?"
)
RE_ROAM_START = re.compile(r"setRoamStart\b")
RE_ROAM_DONE = re.compile(r"(?:roam(?:ed)? (?:complete|succeeded)|Association succeeded).*?bssid[=:\s]+" + _MACC, re.I)

# --- iOS 27.3 roam sequence (captured from a real 6 GHz -> 5 GHz roam) ----------
# wifid:  -[WiFiRoamManager setRoamStart:forInterface:]: Status:0 Reason:1 (Low RSSI)
RE_SET_ROAM_START = re.compile(r"setRoamStart:forInterface:\]: Status:(\d+) Reason:(\d+) \((.*?)\)")
# kernel: roamScanEnd@973:roamReason 0 roamStatus 3 ... curBssRssi -71 candidateCount 2 dur 0
RE_ROAM_SCAN_SUMMARY = re.compile(r"roamScanEnd@\d+:roamReason.*?curBssRssi (-?\d+) candidateCount (\d+)")
# kernel: roamScanEnd@988: (0) BSSID 02:11:22:55:66:a0, RSSI -77 chan 132 chanFlags 274 age 74 load 50
RE_ROAM_CAND = re.compile(
    r"roamScanEnd@\d+: \(\d+\) BSSID " + _MACC + r", RSSI (-?\d+) chan (\d+) chanFlags \d+ age (\d+) load (\d+)")
# kernel: WCL Roam To Bss @0x.. BSSID=02:11:22:55:66:A0 rssi=-77 noise=-93  snr= 26 cca=20
#   channel=<132:3> ... ssid[ 3]='LAB'
RE_ROAM_TO_BSS = re.compile(
    r"Roam To Bss .*?BSSID=" + _MACC + r" rssi=(-?\d+) noise=(-?\d+)\s+snr=\s*(-?\d+) cca=(\d+)"
    r" channel=<(\d+):\d+>.*?ssid\[\s*\d+\]='(.*?)'")
# kernel: handleRoam@977:status = 0 , reason = 1 roamed due to low RSSI, flags = 0x0, authtype = 0, addr = c2:..
RE_HANDLE_ROAM = re.compile(r"handleRoam@\d+:status = (\d+) , reason = (\d+) (.*?), flags.*?addr = " + _MACC)
# kernel: postRoamCompletionStatus: Origin:02:11:22:33:44:A1(85) Target:02:11:22:55:66:A0(132)
RE_ROAM_COMPLETION = re.compile(
    r"postRoamCompletionStatus: Origin:" + _MACC + r"\((\d+)\) Target:" + _MACC + r"\((\d+)\)")
# kernel: OrigRSSI: -71 TargetRSSI: -77 OrigChannel: 85 TargetChannel: 132 Reason: 1 <private> RoamTime: 246ms
RE_ROAM_INFO = re.compile(
    r"OrigRSSI: (-?\d+) TargetRSSI: (-?\d+) OrigChannel: (\d+) TargetChannel: (\d+) Reason: (\d+)"
    r".*?RoamTime: (\d+)ms")
# kernel: NumRoamScanAttempts: 1 NumFullBand: 0 NumPartial:0 NumRoamAborts: 0 ... PacketsLost AQM: 0 PacketLost SubQ: 0
RE_ROAM_COUNTERS = re.compile(r"NumRoamScanAttempts:")
RE_COUNTER_KV = re.compile(r"([A-Za-z][A-Za-z ]*?):\s*(\d+)")
# wifid: __WiFiLQAMgrSetCurrentNetwork: Roamed SSID: LAB BSSID: 02:11:22:55:66:a0 RSSI: -77 Chan: 132
RE_ROAMED_NET = re.compile(r"Roamed SSID: (.*?) BSSID: " + _MACC + r" RSSI: (-?\d+) Chan: (\d+)")
# kernel: LQM-WiFi-Roam-kvr: nbr_report_req: token=52   (802.11k neighbour report request)
RE_NBR_REQ = re.compile(r"nbr_report_req: token=(\d+)")


def _snake(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", s.strip().lower()).strip("_")

# --- shapes confirmed on iOS 27.3 (iPhone17,2), no diagnostic profile -----------
# __WiFiDeviceProcessRSSIEvent Feeding RSSI data to LQM - RSSI:-55 Core0-RSSI:-66
#   Core1-RSSI:-64 Channel:85 BW:160 MHz Band:6GHz
RE_RSSI_EVENT = re.compile(
    r"ProcessRSSIEvent.*?RSSI:(-?\d+).*?Channel:(\d+)\s+BW:(\d+)\s*MHz\s+Band:([\d.]+)GHz")
# WiFiLQAMgrCopyCoalescedUndispatchedLQMEvent: Rssi: -55 Snr:26 Cca: 0 ... TxRate: 1441170 RxRate: 1297050
RE_LQM = re.compile(
    r"UndispatchedLQMEvent:\s*Rssi:\s*(-?\d+)\s+Snr:\s*(-?\d+)\s+Cca:\s*(\d+)"
    r"(?:.*?TxRate:\s*(\d+))?(?:.*?RxRate:\s*(\d+))?")
# __WiFiLQAMgrLogRoamCache: CurrentBSS {LAB - 02:11:22:33:44:a1} {-66 dbm, ...
RE_CUR_BSS = re.compile(r"CurrentBSS \{(.*?) - " + _MACC + r"\}\s*\{(-?\d+) dbm")
# [corewifi] AUTO-JOIN: -- LAB - ssid=4c4142 (..), bssid=c6:..., ..., channel=6g85/160, ..., rssi=-57,
RE_AUTOJOIN = re.compile(
    r"AUTO-JOIN: -- (.*?) - ssid=.*?bssid=" + _MACC +
    r".*?channel=(\d)g(\d+)/(\d+).*?rssi=(-?\d+)")
# __WiFiLQAMgrLogStats(Office:Moving): InfraUptime:4.9secs Channel: 132 Bandwidth: 40Mhz
#   Rssi: -56 {-56 -73} Cca: 23 (S:4 O:11 I:8) Snr: 18 BcnPer: 0.0% (0, 80.0%) TxFrameCnt: 86
#   TxPer: 0.0% TxReTrans: 113 TxRetryRatio: 131.4% RxFrameCnt: 100 RxRetryFrames: 11
#   RxRetryRatio: 11.0% TxRate: 154850 RxRate: 229410 FBRate: 51610 ... Noise: -93 {-94 -93 1}
#   ... fgApp: com.piroam.ar V: T Band: 5GHz
RE_STATS_HEAD = re.compile(r"LQAMgrLogStats\((.*):(\w+)\):")
_STATS_FIELDS = {
    "uptime_s": r"InfraUptime:([\d.]+)secs",
    "channel": r"Channel:\s*(\d+)",
    "width_mhz": r"Bandwidth:\s*(\d+)Mhz",
    "rssi": r"Rssi:\s*(-?\d+)",
    "chains": r"Rssi:\s*-?\d+\s*\{(-?\d+)\s+(-?\d+)\}",
    "cca": r"Cca:\s*(\d+)",
    "cca_sio": r"Cca:\s*\d+\s*\(S:(\d+)\s+O:(\d+)\s+I:(\d+)\)",
    "snr": r"Snr:\s*(-?\d+)",
    "bcn_per": r"BcnPer:\s*([\d.]+)%",
    "tx_frames": r"TxFrameCnt:\s*(\d+)",
    "tx_per": r"TxPer:\s*([\d.]+)%",
    "tx_retrans": r"TxReTrans:\s*(\d+)",
    "tx_retry_ratio": r"TxRetryRatio:\s*([\d.]+)%",
    "rx_frames": r"RxFrameCnt:\s*(\d+)",
    "rx_retry_ratio": r"RxRetryRatio:\s*([\d.]+)%",
    "tx_rate": r"TxRate:\s*(\d+)",
    "rx_rate": r"RxRate:\s*(\d+)",
    "fb_rate": r"FBRate:\s*(\d+)",
    "noise": r"Noise:\s*(-?\d+)",
    "fg_app": r"fgApp:\s*(\S+)",
    "band": r"Band:\s*([\d.]+)GHz",
}
_STATS_RE = {k: re.compile(v) for k, v in _STATS_FIELDS.items()}
# kernel: IO80211PeerManager::reportDataPathEvents APPLE80211_M_RSSI_CHANGED RSSI -56 noise -93
#   snr 18. Core0Rssi:-56 Core1Rssi:-73
RE_RSSI_CHANGED = re.compile(
    r"RSSI_CHANGED RSSI (-?\d+) noise (-?\d+) snr (-?\d+)\.?(?:\s*Core0Rssi:(-?\d+)\s*Core1Rssi:(-?\d+))?")
# [corewifi] AUTO-JOIN: Updated join status (uuid=D30DE, intf=en0, ssid='Office' (..), error=0,
#   ..., assoc=... (2442ms), auth=... (3064ms), linkup=... (3092ms), end=..., ipv4=... (8483ms), ..., auto=no
RE_JOIN = re.compile(r"Updated join status \(uuid=(\w+).*?ssid='(.*?)'.*?error=(-?\d+)")
RE_JOIN_MS = {k: re.compile(k + r"=[^,]*?\((\d+)ms\)") for k in ("assoc", "auth", "linkup", "ipv4")}
RE_JOIN_AUTO = re.compile(r"auto=(\w+)")
# [corewifi] AUTO-JOIN: Updated associated network (Office - ssid=.. bssid=02:11:22:77:88:a0,
#   security=wpa2-personal, ..., channel=5g132/40, cc=NO, phy=n/ac/ax, rssi=-57, ...
RE_ASSOC_NET = re.compile(
    r"Updated associated network \((.*?) - ssid=.*?bssid=" + _MACC +
    r", security=([\w-]+).*?channel=(\d)g(\d+)/(\d+).*?phy=([\w/]+), rssi=(-?\d+)")
# __WiFiLQAMgrCheckForPossibleRoam waitForRoam: 1, plausibleRoamCandidateFound: 0, lastScanAge: 30.17,
#   largeNetworkEnvironment: 0, isRealTimeApplication: 0, isEdgeBss: 1
RE_ROAM_EVAL = re.compile(
    r"CheckForPossibleRoam waitForRoam: (\d), plausibleRoamCandidateFound: (\d), lastScanAge: ([\d.]+)"
    r".*?isEdgeBss: (\d)")
# WiFiLQAMgrLinkRecommendationNotify: channel score: lqa=3, chq=3, sig-str=4, tx-rate=3, rx-rate=3,
#   tx-lat=3, rx-lat=5, tx-loss=5, rx-loss=4 txPer=0.0%, p50-lat=3, p95-lat=124, ...
RE_LINK_REC = re.compile(r"LinkRecommendationNotify: channel score: (.*?)(?:, link-recommendation=(\w+))?$")
RE_KV = re.compile(r"([\w-]+)=(-?[\d.]+)%?")
# __WiFiDeviceManagerEvaluateAPEnvironment: WiFiRoam : AP environment is Dual Band AP for
#   Office(02:11:22:77:88:a0)  bssCount:[2] ...
RE_AP_ENV = re.compile(r"AP environment is (.*?) for (.*)\(" + _MACC + r"\)\s+bssCount:\[(\d+)\]")
# kernel: [wcl] logTransition@207:FSM NET_MANAGER: in state: X got event: Y moved into: Z
RE_FSM = re.compile(r"FSM NET_MANAGER: in state: (\w+) got event: (\w+) moved into: (\w+)")
# LQM-WiFi: TX(02:11:22:77:88:A0) AC<SU MS NB NRS NA CM EX TF FFP MRET FLE> BE<71 0 0 ...> (8937ms)
RE_TX_AC = re.compile(r"LQM-WiFi: TX\(" + _MACC + r"\) AC<([A-Z ]+)> (\w+)<([\d ]+)> \((\d+)ms\)")
# kernel: setBTMRejection@..: Issuing wnm_bsstrans_rej (0) to FW
RE_BTM_REJ = re.compile(r"wnm_bsstrans_rej \((\d+)\)")


def _mac(s: Optional[str]) -> Optional[str]:
    if not s:
        return None
    h = s.replace(":", "").lower()
    if len(h) != 12:
        return s.lower()
    return ":".join(h[i:i + 2] for i in range(0, 12, 2))


def _band(g: str) -> str:
    # chanSpec "85 6g 160MHz" / "132 5g 40MHz" / "6 2g 20MHz"
    return {"2": "2.4", "5": "5", "6": "6"}.get(g, g)


def _band_ghz(s: str) -> str:
    return {"2": "2.4", "2.4": "2.4", "5": "5", "6": "6"}.get(s, s)


def parse_message(msg: str, ts: Optional[float] = None) -> list[WifiEvent]:
    """Parse one wifid log message into zero or more WifiEvents."""
    ts = ts if ts is not None else now()
    out: list[WifiEvent] = []

    m = RE_TARGET.search(msg)
    if m:
        mac, chan, g, width, rssi, boosted, score, load_aac, chan_free = m.groups()
        out.append(WifiEvent(
            ts=ts, kind="roam_target", target_bssid=_mac(mac),
            channel=int(chan), band=_band(g), width_mhz=int(width),
            rssi=int(rssi),
            rssi_boosted=int(boosted) if boosted is not None else None,
            rssi_score=int(score) if score is not None else None,
            extra={k: int(v) for k, v in (("load_aac", load_aac), ("chan_free", chan_free)) if v},
            raw=msg.strip(),
        ))

    m = RE_ROAM.search(msg)
    if m:
        reason, rtype, bssid, rssi, trig, delta = m.groups()
        out.append(WifiEvent(
            ts=ts, kind="roam_trigger", bssid=_mac(bssid), rssi=int(rssi) if rssi else None,
            reason=int(reason), roam_type=int(rtype),
            extra={k: int(v) for k, v in (("trigger_dbm", trig), ("delta_db", delta)) if v},
            raw=msg.strip(),
        ))

    # --- the iOS 27 roam sequence (wifid + kernel), see RE_* docs above ---
    m = RE_SET_ROAM_START.search(msg)
    if m:
        status, reason, text = m.groups()
        out.append(WifiEvent(ts=ts, kind="roam_start", reason=int(reason),
                             extra={"status": int(status), "reason_text": text}, raw=msg.strip()))
    elif RE_ROAM_START.search(msg) and "setRoamStart:" not in msg:
        out.append(WifiEvent(ts=ts, kind="roam_start", raw=msg.strip()))

    m = RE_ROAM_SCAN_SUMMARY.search(msg)
    if m:
        cur, count = m.groups()
        out.append(WifiEvent(ts=ts, kind="roam_scan", rssi=int(cur),
                             extra={"candidates": int(count)}))

    m = RE_ROAM_CAND.search(msg)
    if m and not m.group(1).startswith("00:00:00"):
        mac, rssi, chan, age, load = m.groups()
        out.append(WifiEvent(ts=ts, kind="roam_target", target_bssid=_mac(mac), rssi=int(rssi),
                             channel=int(chan), extra={"age_ms": int(age), "load": int(load)}))

    m = RE_ROAM_TO_BSS.search(msg)
    if m:
        mac, rssi, noise, snr, cca, chan, ssid = m.groups()
        out.append(WifiEvent(ts=ts, kind="roam_to", target_bssid=_mac(mac), rssi=int(rssi),
                             snr=int(snr), cca=int(cca), channel=int(chan), ssid=ssid,
                             extra={"noise": int(noise)}))

    m = RE_HANDLE_ROAM.search(msg)
    if m:
        status, reason, text, mac = m.groups()
        out.append(WifiEvent(ts=ts, kind="roam_result", bssid=_mac(mac), reason=int(reason),
                             extra={"status": int(status), "reason_text": text.strip()}))

    m = RE_ROAM_COMPLETION.search(msg)
    if m:
        src, sch, dst, dch = m.groups()
        out.append(WifiEvent(ts=ts, kind="roam_path", bssid=_mac(dst), target_bssid=_mac(dst),
                             channel=int(dch), extra={"from_bssid": _mac(src), "from_channel": int(sch)}))

    m = RE_ROAM_INFO.search(msg)
    if m:
        orig, tgt, och, tch, reason, rtime = m.groups()
        out.append(WifiEvent(ts=ts, kind="roam_summary", rssi=int(tgt), channel=int(tch),
                             reason=int(reason), extra={
                                 "from_rssi": int(orig), "from_channel": int(och),
                                 "roam_ms": int(rtime)}, raw=msg.strip()))

    m = RE_ROAM_COUNTERS.search(msg)
    if m:
        ex = {_snake(k): int(v) for k, v in RE_COUNTER_KV.findall(msg)}
        out.append(WifiEvent(ts=ts, kind="roam_counters", extra=ex))

    m = RE_ROAMED_NET.search(msg)
    if m:
        ssid, mac, rssi, chan = m.groups()
        out.append(WifiEvent(ts=ts, kind="bss", ssid=ssid, bssid=_mac(mac), rssi=int(rssi),
                             channel=int(chan), raw=msg.strip()))

    m = RE_NBR_REQ.search(msg)
    if m:
        out.append(WifiEvent(ts=ts, kind="rrm", extra={"neighbor_report_req": int(m.group(1))}))

    m = RE_ROAM_DONE.search(msg)
    if m:
        out.append(WifiEvent(ts=ts, kind="roam_done",
                             bssid=_mac(m.group(1)), raw=msg.strip()))

    m = RE_RSSI_EVENT.search(msg)
    if m:
        rssi, chan, bw, band = m.groups()
        out.append(WifiEvent(ts=ts, kind="rssi", rssi=int(rssi), channel=int(chan),
                             width_mhz=int(bw), band=_band_ghz(band)))

    m = RE_LQM.search(msg)
    if m:
        rssi, snr, cca, tx, rx = m.groups()
        out.append(WifiEvent(ts=ts, kind="lqm", rssi=int(rssi), snr=int(snr), cca=int(cca),
                             tx_mbps=round(int(tx) / 1000, 1) if tx else None,
                             rx_mbps=round(int(rx) / 1000, 1) if rx else None))

    m = RE_CUR_BSS.search(msg)
    if m:
        ssid, mac, rssi = m.groups()
        # the RSSI here is a per-core figure that disagrees with the link RSSI
        # line by ~10 dB, so it is kept only in raw, not plotted
        out.append(WifiEvent(ts=ts, kind="bss", ssid=ssid, bssid=_mac(mac), raw=msg.strip()))

    m = RE_AUTOJOIN.search(msg)
    if m:
        ssid, mac, g, chan, width, rssi = m.groups()
        out.append(WifiEvent(ts=ts, kind="scan_bss", ssid=ssid, target_bssid=_mac(mac),
                             band=_band_ghz(g), channel=int(chan), width_mhz=int(width),
                             rssi=int(rssi)))

    m = RE_STATS_HEAD.search(msg)
    if m:
        out.append(_parse_stats(ts, m.group(1), m.group(2), msg))

    m = RE_RSSI_CHANGED.search(msg)
    if m:
        rssi, noise, snr, c0, c1 = m.groups()
        ex = {"noise": int(noise)}
        if c0 is not None:
            ex["chains"] = _chains(c0, c1)
        out.append(WifiEvent(ts=ts, kind="rssi", rssi=int(rssi), snr=int(snr), extra=ex))

    m = RE_JOIN.search(msg)
    if m:
        uuid, ssid, err = m.groups()
        ex = {"uuid": uuid, "error": int(err)}
        for k, r in RE_JOIN_MS.items():
            j = r.search(msg)
            if j:
                ex[f"{k}_ms"] = int(j.group(1))
        a = RE_JOIN_AUTO.search(msg)
        if a:
            ex["auto"] = a.group(1) == "yes"
        out.append(WifiEvent(ts=ts, kind="join", ssid=ssid, extra=ex, raw=msg.strip()))

    m = RE_ASSOC_NET.search(msg)
    if m:
        ssid, mac, sec, g, chan, width, phy, rssi = m.groups()
        out.append(WifiEvent(ts=ts, kind="assoc", ssid=ssid, bssid=_mac(mac), band=_band_ghz(g),
                             channel=int(chan), width_mhz=int(width), rssi=int(rssi),
                             extra={"security": sec, "phy": phy}))

    m = RE_ROAM_EVAL.search(msg)
    if m:
        wait, cand, age, edge = m.groups()
        out.append(WifiEvent(ts=ts, kind="roam_eval", extra={
            "wait_for_roam": wait == "1", "candidate_found": cand == "1",
            "last_scan_age_s": float(age), "edge_bss": edge == "1"}))

    m = RE_LINK_REC.search(msg)
    if m:
        ex = {k.replace("-", "_"): float(v) for k, v in RE_KV.findall(m.group(1))}
        if m.group(2):
            ex["recommendation"] = m.group(2)
        out.append(WifiEvent(ts=ts, kind="lqa", extra=ex))

    m = RE_AP_ENV.search(msg)
    if m:
        env, ssid, mac, count = m.groups()
        out.append(WifiEvent(ts=ts, kind="ap_env", ssid=ssid, bssid=_mac(mac),
                             extra={"environment": env, "bss_count": int(count)}))

    m = RE_FSM.search(msg)
    if m and m.group(1) != m.group(3):
        frm, ev, to = m.groups()
        out.append(WifiEvent(ts=ts, kind="link_state", extra={
            "from": frm.replace("NET_MANAGER_STATE_", ""), "event": ev.replace("NET_MANAGER_EVENT_", ""),
            "state": to.replace("NET_MANAGER_STATE_", "")}))

    m = RE_TX_AC.search(msg)
    if m:
        mac, cols, ac, vals, dur = m.groups()
        counters = dict(zip(cols.split(), (int(v) for v in vals.split())))
        out.append(WifiEvent(ts=ts, kind="tx_ac", bssid=_mac(mac),
                             extra={"ac": ac, "window_ms": int(dur), **counters}))

    m = RE_BTM_REJ.search(msg)
    if m:
        out.append(WifiEvent(ts=ts, kind="btm_policy", extra={"reject": int(m.group(1))}))
    return out


def _num(s: str):
    return float(s) if "." in s else int(s)


def _chains(*vals):
    """Per-antenna RSSI. iOS writes 0 for a receive chain that is switched off
    (power save, one spatial stream): that is no reading, so None, not 0 dBm."""
    return [int(v) if int(v) < 0 else None for v in vals]


def _parse_stats(ts: float, ssid: str, motion: str, msg: str) -> WifiEvent:
    """The 5-second link summary: the richest per-sample line on iOS 27."""
    ex: dict = {"motion": motion.lower()}
    for k, r in _STATS_RE.items():
        m = r.search(msg)
        if not m:
            continue
        if k == "chains":
            ex[k] = _chains(m.group(1), m.group(2))
        elif k == "cca_sio":
            ex["cca_self"], ex["cca_other"], ex["cca_intf"] = (int(g) for g in m.groups())
        elif k in ("fg_app", "band"):
            ex[k] = m.group(1)
        else:
            ex[k] = _num(m.group(1))
    ev = WifiEvent(ts=ts, kind="stats", ssid=ssid, extra=ex)
    ev.rssi = ex.pop("rssi", None)
    ev.snr = ex.pop("snr", None)
    ev.cca = ex.pop("cca", None)
    ev.channel = ex.pop("channel", None)
    ev.width_mhz = ex.pop("width_mhz", None)
    b = ex.pop("band", None)
    ev.band = _band_ghz(b) if b else None
    for k, dst in (("tx_rate", "tx_mbps"), ("rx_rate", "rx_mbps")):
        v = ex.pop(k, None)
        if v is not None:
            setattr(ev, dst, round(v / 1000, 1))
    if "fb_rate" in ex:
        ex["fb_mbps"] = round(ex.pop("fb_rate") / 1000, 1)
    return ev


class RoamTracker:
    """Turns a change of current BSSID (from the periodic CurrentBSS line) into a
    roam_done event, so roams are caught even when the explicit roam-message
    wording changes between iOS versions."""
    def __init__(self) -> None:
        self.bssid: Optional[str] = None
        self.ssid: Optional[str] = None
        self.last_roam_bssid: Optional[str] = None

    def feed(self, ev: WifiEvent) -> Optional[WifiEvent]:
        if ev.kind == "roam_done" and ev.bssid:
            self.bssid = self.last_roam_bssid = ev.bssid
            return None
        if ev.kind not in ("bss", "assoc") or not ev.bssid:
            return None
        prev, prev_ssid = self.bssid, self.ssid
        self.bssid, self.ssid = ev.bssid, ev.ssid or self.ssid
        # a different SSID is a new join (logged as "join"), not a roam
        same_net = not prev_ssid or not ev.ssid or prev_ssid == ev.ssid
        if prev and prev != ev.bssid and ev.bssid != self.last_roam_bssid and same_net:
            self.last_roam_bssid = ev.bssid
            return WifiEvent(ts=ev.ts, kind="roam_done", bssid=ev.bssid, ssid=ev.ssid,
                             rssi=ev.rssi, raw=f"BSSID changed {prev} -> {ev.bssid}")
        if not same_net:
            self.last_roam_bssid = ev.bssid
        return None


# --- shared pipeline (live stream and offline archive import) --------------------

class _StreamState:
    def __init__(self) -> None:
        self.tracker = RoamTracker()
        self.last_env: Optional[tuple] = None
        self.joins: set = set()
        self.last_assoc: Optional[tuple] = None
        self.roam: Optional[dict] = None       # roam being assembled
        self.last_roam: Optional[WifiEvent] = None


def _roam_step(st: _StreamState, ev: WifiEvent) -> Optional[WifiEvent]:
    """Fold the iOS 27 roam sequence (start, scan, candidates, target, result,
    path, summary, counters) into ONE roam_done carrying everything."""
    k = ev.kind
    if k == "roam_start":
        prev = st.roam or {}
        st.roam = {"start_ts": ev.ts, "reason": ev.reason, "reason_text": ev.extra.get("reason_text"),
                   "from_bssid": prev.get("from_bssid") or st.tracker.bssid,
                   "trigger_dbm": prev.get("trigger_dbm"), "candidates": prev.get("candidates", [])}
        return None
    r = st.roam if st.roam is not None else {"candidates": [], "from_bssid": st.tracker.bssid}
    st.roam = r
    if k == "roam_target":
        c = next((c for c in r["candidates"] if c["bssid"] == ev.target_bssid), None)
        if c is None:
            c = {"bssid": ev.target_bssid}
            r["candidates"].append(c)
        for key, val in (("rssi", ev.rssi), ("channel", ev.channel), ("band", ev.band),
                         ("rssi_boosted", ev.rssi_boosted), ("score", ev.rssi_score),
                         ("load", ev.extra.get("load")), ("chan_free", ev.extra.get("chan_free"))):
            if val is not None:
                c[key] = val
    elif k == "roam_to":
        r.update(ssid=ev.ssid, snr=ev.snr, cca=ev.cca, to_bssid=ev.target_bssid)
    elif k == "roam_result":
        r.update(status=ev.extra.get("status"), result_text=ev.extra.get("reason_text"),
                 to_bssid=ev.bssid)
        if ev.reason is not None:
            r.setdefault("reason", ev.reason)
    elif k == "roam_path":
        r.update(from_bssid=ev.extra["from_bssid"], from_channel=ev.extra["from_channel"],
                 to_bssid=ev.target_bssid, channel=ev.channel)
    elif k == "roam_summary":
        ex = {"from_bssid": r.get("from_bssid"), "from_channel": ev.extra["from_channel"],
              "from_rssi": ev.extra["from_rssi"], "roam_ms": ev.extra["roam_ms"],
              "reason_text": r.get("reason_text") or r.get("result_text"),
              "status": r.get("status", 0), "candidates": r["candidates"],
              "trigger_dbm": r.get("trigger_dbm")}
        if r.get("start_ts"):
            ex["decision_to_done_ms"] = round((ev.ts - r["start_ts"]) * 1000)
        done = WifiEvent(ts=ev.ts, kind="roam_done", bssid=r.get("to_bssid"), ssid=r.get("ssid"),
                         rssi=ev.rssi, snr=r.get("snr"), cca=r.get("cca"), channel=ev.channel,
                         reason=r.get("reason", ev.reason), extra=ex,
                         raw=f"{ex['from_bssid']} -> {r.get('to_bssid')}")
        st.roam, st.last_roam = None, done
        return done
    elif k == "roam_trigger":
        r.update(trigger_dbm=ev.extra.get("trigger_dbm"), from_bssid=ev.bssid)
    elif k == "roam_counters" and st.last_roam is not None:
        # arrives right after the summary: keep it with the roam it belongs to
        ev.bssid = st.last_roam.bssid
    return None


def events_from_lines(lines, full_log: bool = True, _state: Optional[_StreamState] = None):
    """(ts, message) pairs -> WifiEvents, with roam detection and de-duplication
    of the chatty lines. Pure, so the live reader and the archive import share it."""
    st = _state or _StreamState()
    for ts, msg in lines:
        if not is_relevant(msg, full_log=full_log):
            continue
        for ev in parse_message(msg, ts):
            if ev.kind == "ap_env":           # re-evaluated many times a minute
                key = (ev.bssid, ev.extra.get("environment"), ev.extra.get("bss_count"))
                if key == st.last_env:
                    continue
                st.last_env = key
            if ev.kind == "join":             # logged again as each step completes
                # report a join once: when it has an IPv4 address, or failed
                if not ev.extra.get("ipv4_ms") and not ev.extra.get("error"):
                    continue
                key = ev.extra.get("uuid")
                if key in st.joins:
                    continue
                st.joins.add(key)
            if ev.kind == "assoc":            # re-logged on every network update
                key = (ev.bssid, ev.channel, ev.extra.get("security"))
                if key == st.last_assoc:
                    continue
                st.last_assoc = key
            done = _roam_step(st, ev) if ev.kind.startswith("roam_") else None
            yield ev
            if done:
                st.tracker.feed(done)         # so the BSSID-change fallback stays quiet
                yield done
            roam = st.tracker.feed(ev)
            if roam:
                yield roam


# --- live line readers -------------------------------------------------------

_ANSI = re.compile(r"\x1b\[[0-9;]*m")

# Cheap prefilter: only run the heavy regexes on lines that could be relevant.
# Broadens past wifid to CoreCapture / symptomsd link lines while staying fast.
_MARKERS = ("roam", "Roam", "RSSI", "rssi", "Rssi", "bssid", "BSSID", "candidate",
            "Score", "BTM", "btm", "assoc", "Assoc", "CoreCapture", "CCL",
            "LQM", "LinkRecommendation", "NET_MANAGER", "bsstrans", "join status")


def is_relevant(line: str, full_log: bool = True) -> bool:
    # the full device log runs at ~20k+ lines/s on iOS 27, mostly unrelated
    # daemons; only Wi-Fi processes are worth the regexes. (The local reader
    # already filters by process and yields bare messages: full_log=False.)
    if full_log and "wifid" not in line and "kernel" not in line and "CoreCapture" not in line:
        return False
    return any(tok in line for tok in _MARKERS)


# ---------- the program that talks to the iPhone ----------
# idevice (MIT, https://github.com/jkcoxson/idevice): one small program, used when
# installed. pymobiledevice3 (GPL-3.0, Python): the fallback. Both read the same
# syslog relay over usbmux, and the parser below takes either line format.
TOOL = "auto"                 # auto | idevice | pymobiledevice3, set by the server (--phone-tool)


def _next_to_python(name: str) -> Optional[str]:
    import shutil
    import sys
    from pathlib import Path
    exe = Path(sys.executable).with_name(name)       # installed in the same venv (run.sh, the Pi installer)
    return str(exe) if exe.exists() else shutil.which(name)


def idevice_tools() -> Optional[str]:
    """Path of idevice's `idevice-tools` program, or None. PIROAM_IDEVICE overrides."""
    import os
    return os.environ.get("PIROAM_IDEVICE") or _next_to_python("idevice-tools")


def phone_tool() -> Optional[str]:
    """Which program reads the phone: "idevice", "pymobiledevice3" or None (neither installed)."""
    if TOOL in ("auto", "idevice") and idevice_tools():
        return "idevice"
    if TOOL == "idevice":
        return None
    try:
        import pymobiledevice3  # noqa: F401
        return "pymobiledevice3"
    except ImportError:
        return None


async def run_tool(*args: str, timeout: float = 5.0) -> tuple[int, str, float, float]:
    """Run idevice-tools with args: (returncode, stdout, start, end)."""
    import asyncio
    import time
    exe = idevice_tools()
    if not exe:
        return 127, "", 0.0, 0.0
    a = time.time()
    proc = await asyncio.create_subprocess_exec(exe, *args, stdout=asyncio.subprocess.PIPE,
                                                stderr=asyncio.subprocess.DEVNULL)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return 124, "", a, time.time()
    return proc.returncode or 0, out.decode("utf-8", "replace"), a, time.time()


_IDEV_DEV = re.compile(r'connection_type:\s*(\w+),\s*udid:\s*"([^"]+)"')


def parse_idevice_id(text: str) -> list[tuple[str, str]]:
    """[(udid, connection type)] from `idevice_id` (idevice 0.1.x prints Rust debug output)."""
    return [(udid, conn) for conn, udid in _IDEV_DEV.findall(text)]


async def idevice_value(udid: str, key: str) -> tuple[Optional[str], float, float]:
    """A lockdown value from the phone, as text, with the start and end time of the call."""
    rc, out, a, b = await run_tool("--udid", udid, "lockdown", "get", key)
    v = out.strip().strip('"')
    return (v if rc == 0 and v else None), a, b


# which iPhone the reader is on, for /api/status and the dashboard:
# state = waiting (no iPhone on the USB cable) | connected; name = the phone's own name
PHONE: dict = {"state": "waiting", "name": None, "udid": None, "connection": None, "tool": None}


async def usb_iphone() -> Optional[tuple[str, Optional[str]]]:
    """(udid, name) of an iPhone on the USB cable, or None. A phone the Mac can
    only reach over Wi-Fi (Finder's "show this iPhone when on Wi-Fi") is left
    out on purpose: that link drops after a few seconds and its data looks like
    a phone that stopped."""
    import inspect
    if phone_tool() == "idevice":
        idev_id = str(__import__("pathlib").Path(idevice_tools()).with_name("idevice_id"))
        import asyncio
        try:
            proc = await asyncio.create_subprocess_exec(idev_id, stdout=asyncio.subprocess.PIPE,
                                                        stderr=asyncio.subprocess.DEVNULL)
            out, _ = await asyncio.wait_for(proc.communicate(), 5)
        except (OSError, asyncio.TimeoutError):
            return None
        usb = [u for u, conn in parse_idevice_id(out.decode("utf-8", "replace")) if conn.lower() == "usb"]
        if not usb:
            return None
        name, _, _ = await idevice_value(usb[0], "DeviceName")
        return usb[0], name
    try:
        from pymobiledevice3 import usbmux
        from pymobiledevice3.lockdown import create_using_usbmux
    except ImportError:
        return None

    async def maybe(x):
        return (await x) if inspect.isawaitable(x) else x
    try:
        devs = [d for d in await maybe(usbmux.list_devices()) if getattr(d, "is_usb", d.connection_type == "USB")]
    except Exception:
        return None
    if not devs:
        return None
    udid, name, ld = devs[0].serial, None, None
    try:
        ld = await maybe(create_using_usbmux(serial=udid, autopair=False, connection_type="USB"))
        name = await maybe(ld.get_value(key="DeviceName"))
    except Exception:
        pass                                   # not trusted yet: the log reader will say so
    finally:
        close = getattr(ld, "close", None)
        if close:
            try:
                await maybe(close())
            except Exception:
                pass
    return udid, name


# set by the server when it is asked to stop, so a reader whose child was killed
# by the same stop signal does not start a fresh child (that one would never get
# a signal and would hold up the shutdown, e.g. systemd waits 90 s for it)
STOPPING = False


async def pymobiledevice_lines(process: Optional[str] = None) -> AsyncIterator[tuple[float, str]]:
    """Any OS: stream the iPhone's syslog over USB with idevice or pymobiledevice3.

    process=None captures the WHOLE device log (so nothing roam-relevant is
    missed, wherever it is logged); pass a name to narrow with `-m` if the Mac
    struggles with the firehose. Uses the classic syslog relay over usbmux, so
    no lockdown tunnel and no Developer Mode are needed, only a trusted phone.
    Shelling out to the CLI keeps this stable across pymobiledevice3 versions.
    """
    import asyncio
    tool = phone_tool()
    if tool is None:
        raise RuntimeError("no program to read the iPhone: install idevice (run.sh does it) "
                           "or pymobiledevice3 (pip install -e '.[ios]')")
    cli = idevice_tools() if tool == "idevice" else _next_to_python("pymobiledevice3")
    log.info("reading the iPhone with %s (%s)", tool, cli)
    waited = False
    while True:
        # only a phone on the USB cable (see usb_iphone); wait for one
        found = await usb_iphone()
        if not found:
            PHONE.update(state="waiting", name=None, udid=None, connection=None, tool=tool)
            if not waited:
                log.info("waiting for an iPhone on the USB cable (plug it in, unlock it, tap Trust)")
                waited = True
            if STOPPING:
                return
            await asyncio.sleep(2)
            continue
        waited = False
        udid, name = found
        PHONE.update(state="connected", name=name, udid=udid, connection="USB", tool=tool)
        if tool == "idevice":
            cmd = [cli, "--udid", udid, "syslog_relay"]
        else:
            cmd = [cli, "syslog", "live", "--udid", udid]
            if process:
                cmd += ["-m", process]
        # big line limit: some device log lines are long and the default 64 KiB
        # limit would abort the whole stream
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            limit=1 << 20)
        assert proc.stdout
        log.info("reading %s over USB (%s)", name or "the iPhone", " ".join(cmd))
        try:
            async for raw in proc.stdout:
                line = _ANSI.sub("", raw.decode("utf-8", "replace")).strip()
                if line:
                    yield (now(), line)
        finally:
            if proc.returncode is None:
                proc.kill()
        await proc.wait()
        PHONE.update(state="waiting", name=None, udid=None, connection=None, tool=tool)
        if STOPPING:
            return
        # phone unplugged / locked out: keep retrying so a recording survives a cable wiggle
        log.warning("iPhone log stream ended (rc=%s): is the phone plugged in, unlocked "
                    "and trusted? Retrying in 3 s", proc.returncode)
        await asyncio.sleep(3)
        if STOPPING:
            return


async def log_stream_lines(process: str = "wifid") -> AsyncIterator[tuple[float, str]]:
    """Local: stream THIS Mac's own unified log (not the iPhone) as (ts, message).

    Handy as a plumbing self-test, or to survey the MacBook's own roaming.
    """
    import asyncio
    cmd = [
        "log", "stream", "--style", "ndjson",
        "--predicate", f'process == "{process}"',
    ]
    proc = await asyncio.create_subprocess_exec(
        *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    assert proc.stdout
    async for raw in proc.stdout:
        line = raw.decode("utf-8", "replace").strip().rstrip(",")
        if not line or not line.startswith("{"):
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        msg = rec.get("eventMessage")
        if msg:
            yield (now(), msg)


async def wifi_events(reader: str = "auto", process: Optional[str] = None, raw=None):
    """Yield WifiEvents from the full device log.

    reader: ios (connected iPhone over usbmux, default) | local (this Mac's own
    Wi-Fi via `log stream`). "auto"/"pymobiledevice" map to ios.
    process: None captures everything (recommended); a name narrows with -m.
    raw: optional callable(ts, line) that receives EVERY raw line, so the full
    log can be saved for offline re-parsing.
    """
    if reader in ("auto", "ios", "pymobiledevice"):
        src = pymobiledevice_lines
    elif reader in ("local", "macos"):
        src = log_stream_lines
    else:
        raise ValueError(f"unknown wifi reader: {reader}")
    state = _StreamState()
    full = src is pymobiledevice_lines
    async for ts, msg in src(process):
        if raw is not None:
            raw(ts, msg)
        for ev in events_from_lines([(ts, msg)], full_log=full, _state=state):
            yield ev
