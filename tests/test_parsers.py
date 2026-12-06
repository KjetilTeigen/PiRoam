# SPDX-License-Identifier: AGPL-3.0-only
# PiRoam, Copyright (C) 2026 Kjetil Teigen Hansen (TeigenRF) and PiRoam contributors. See LICENSE.
"""Unit tests for the Wi-Fi parsers, using real log line shapes.

Run: python -m pytest -q   (or: python tests/test_parsers.py)
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from piroam.sources.ios_wifi import parse_message


# --- the real 6 GHz -> 5 GHz roam, iOS 27.3, 2026-12-02 08:18:58 (archive + live shapes) ---
ROAM_LINES = [
    "LQM-WiFi-Roam: roamReason=1 roamType=2 home(bssid=0211223344a1 chanSpec= 85 6g 160MHz u rssi=-71) "
    "prof[0](flags=0x1818 trigger=-70 delta=12) userOverride=0",
    "-[WiFiRoamManager setRoamStart:forInterface:]: Status:0 Reason:1 (Low RSSI)",
    "LQM-WiFi-Roam: apTargetRSSIScore: mac=0211225566a0 chanSpec=132 5g 40MHz l rssi=-77 rssiBoosted=-77 "
    "rssiScore=65458 loadAAC=31250 chanFree=205",
    "001758.583867 wlan0.E[8062] [wcl] roamScanEnd@973:roamReason 0 roamStatus 3 roamScanCount 0 roamScanAge 0 "
    "curBssRssi -71 candidateCount 2 dur 0",
    "001758.583874 wlan0.E[8063] [wcl] roamScanEnd@988: (0) BSSID 02:11:22:55:66:a0, RSSI -77 chan 132 "
    "chanFlags 274 age 74 load 50",
    "001758.583880 wlan0.E[8064] [wcl] roamScanEnd@988: (1) BSSID 00:00:00:00:00:00, RSSI 0 chan 85 "
    "chanFlags 8194 age 1733558 load 0",
    "WCL Roam To Bss @0x7b583dbc18 BSSID=02:11:22:55:66:A0 rssi=-77 noise=-93  snr= 26 cca=20 channel=<132:3> "
    "enc=0x8 akm=0x01000000ap=1 age=0 ntmb=0 oweT=0 pno=1 ssid[ 3]='LAB'",
    "001758.711335 wlan0.A[8101] [dk] handleRoam@977:status = 0 , reason = 1 roamed due to low RSSI, "
    "flags = 0x0, authtype = 0, addr = 02:11:22:55:66:a0",
    "wlan0:postRoamCompletionStatus: Origin:02:11:22:33:44:A1(85) Target:02:11:22:55:66:A0(132)",
    "I [dk] <private>@33231: OrigRSSI: -71 TargetRSSI: -77 OrigChannel: 85 TargetChannel: 132 Reason: 1 "
    "<private> RoamTime: 246ms isScoreComputed: <private>",
    "I [dk] <private>@33233: NumRoamScanAttempts: 1 NumFullBand: 0 NumPartial:0 NumRoamAborts: 0 "
    "NumRoamOperationTimeouts: 0 NumRoamOperationFailed: 0 PacketsLost AQM: 0 PacketLost SubQ: 0",
    "__WiFiLQAMgrSetCurrentNetwork: Roamed SSID: LAB BSSID: 02:11:22:55:66:a0 RSSI: -77 Chan: 132 "
    "ApEnv: Learning(1)  AutoLeaveRssi -72",
]


def test_target_rssi_score():
    (e,) = parse_message(ROAM_LINES[2], ts=100.0)
    assert e.kind == "roam_target" and e.target_bssid == "02:11:22:55:66:a0"
    assert e.channel == 132 and e.band == "5" and e.width_mhz == 40
    assert e.rssi == -77 and e.rssi_boosted == -77 and e.rssi_score == 65458
    assert e.extra == {"load_aac": 31250, "chan_free": 205}


def test_roam_trigger():
    (e,) = parse_message(ROAM_LINES[0])
    assert e.kind == "roam_trigger" and e.bssid == "02:11:22:33:44:a1" and e.rssi == -71
    assert e.reason == 1 and e.roam_type == 2 and e.extra == {"trigger_dbm": -70, "delta_db": 12}


def test_roam_start_reason():
    (e,) = parse_message(ROAM_LINES[1])
    assert e.kind == "roam_start" and e.reason == 1 and e.extra["reason_text"] == "Low RSSI"


def test_full_roam_sequence_folds_into_one_roam_done():
    from piroam.sources.ios_wifi import events_from_lines
    bss = ("__WiFiLQAMgrLogRoamCache: CurrentBSS {LAB - 02:11:22:33:44:a1} {-66 dbm, 0, 0 ms edgeBSS}")
    lines = [(0.0, "wifid " + bss)] + [(1.0 + i * 0.01, "kernel wifid " + l) for i, l in enumerate(ROAM_LINES)]
    evs = list(events_from_lines(lines))
    done = [e for e in evs if e.kind == "roam_done"]
    assert len(done) == 1, [e.raw for e in done]
    d = done[0]
    assert d.bssid == "02:11:22:55:66:a0" and d.ssid == "LAB" and d.rssi == -77 and d.channel == 132
    assert d.reason == 1 and d.snr == 26 and d.cca == 20
    x = d.extra
    assert x["from_bssid"] == "02:11:22:33:44:a1" and x["from_channel"] == 85 and x["from_rssi"] == -71
    assert x["roam_ms"] == 246 and x["reason_text"] == "Low RSSI" and x["trigger_dbm"] == -70
    (cand,) = x["candidates"]                     # zero BSSID dropped, two lines merged
    assert cand["bssid"] == "02:11:22:55:66:a0" and cand["load"] == 50 and cand["score"] == 65458
    counters = next(e for e in evs if e.kind == "roam_counters")
    assert counters.bssid == d.bssid and counters.extra["packetslost_aqm"] == 0


# --- real lines captured from iOS 27.3 (iPhone17,2), no diagnostic profile ---
IOS27_RSSI = ("2026-12-02 08:08:32.032442 wifid{WiFiPolicy}[60] <NOTICE>: __WiFiDeviceProcessRSSIEvent "
              "Feeding RSSI data to LQM - RSSI:-55 Core0-RSSI:-66 Core1-RSSI:-64 Channel:85 BW:160 MHz Band:6GHz")
IOS27_LQM = ("2026-12-02 08:08:32.034399 wifid{WiFiPolicy}[60] <NOTICE>: WiFiLQAMgrCopyCoalescedUndispatchedLQMEvent: "
             "Rssi: -55 Snr:26 Cca: 0 TxFrames: 1428 TxFail: 0 BcnRx: 51 BcnSch: 51  RxFrames: 20298 RxRetries: 14 "
             "TxRate: 1441170 RxRate: 1297050 FBRate: 432350 TxFwFrms: 4 TxFwFail:0 TxRetries: 28")
IOS27_BSS = ("2026-12-02 08:08:32.032575 wifid{WiFiPolicy}[60] <NOTICE>: __WiFiLQAMgrLogRoamCache: CurrentBSS "
             "{LAB - 02:11:22:33:44:a1} {-66 dbm, 0, 0 ms edgeBSS} RoamCache - {{02:11:22:33:44:a1, RSSI: -57 dBm, "
             "CH: 85, Flags: 8194, Age: 94 ms}}, , CacheAge: 30.17, Valid: YES")
IOS27_AUTOJOIN = ("2026-12-02 08:08:44.262221 wifid{CoreWiFi}[60] <NOTICE>: [corewifi] AUTO-JOIN: -- LAB - "
                  "ssid=4c4142 (3131632171), bssid=02:11:22:55:66:a0, security=wpa3-sae, rsn=[mcast=aes_ccm], "
                  "channel=5g132/40, cc=NO, phy=n/ac/ax, rssi=-69, wasConnectedDuringSleep=0, bi=100")


def test_ios27_rssi_event():
    (ev,) = parse_message(IOS27_RSSI)
    assert ev.kind == "rssi" and ev.rssi == -55 and ev.channel == 85
    assert ev.width_mhz == 160 and ev.band == "6"


def test_ios27_lqm():
    (ev,) = parse_message(IOS27_LQM)
    assert ev.kind == "lqm" and ev.rssi == -55 and ev.snr == 26 and ev.cca == 0
    assert ev.tx_mbps == 1441.2 and ev.rx_mbps == 1297.0


def test_ios27_current_bss():
    evs = [e for e in parse_message(IOS27_BSS) if e.kind == "bss"]
    assert evs and evs[0].ssid == "LAB" and evs[0].bssid == "02:11:22:33:44:a1"


def test_ios27_autojoin_candidate():
    (ev,) = parse_message(IOS27_AUTOJOIN)
    assert ev.kind == "scan_bss" and ev.target_bssid == "02:11:22:55:66:a0"
    assert ev.band == "5" and ev.channel == 132 and ev.width_mhz == 40 and ev.rssi == -69


def test_roam_tracker_bssid_change():
    from piroam.sources.ios_wifi import RoamTracker
    t = RoamTracker()
    (a,) = [e for e in parse_message(IOS27_BSS) if e.kind == "bss"]
    assert t.feed(a) is None and t.feed(a) is None
    b = parse_message(IOS27_BSS.replace("02:11:22:33:44:a1} {", "02:11:22:55:66:a0} {"))
    (b,) = [e for e in b if e.kind == "bss"]
    roam = t.feed(b)
    assert roam and roam.kind == "roam_done" and roam.bssid == "02:11:22:55:66:a0"
    assert t.feed(b) is None


STATS = ("wifid{wifid}[60] <NOTICE>: __WiFiLQAMgrLogStats(Office:Moving): InfraUptime:4.9secs Channel: 132 "
         "Bandwidth: 40Mhz Rssi: -56 {-56 -73} Cca: 23 (S:4 O:11 I:8) Snr: 18 BcnPer: 0.0% (0, 80.0%) "
         "TxFrameCnt: 86 TxPer: 0.0% TxReTrans: 113 TxRetryRatio: 131.4% RxFrameCnt: 100 RxRetryFrames: 11 "
         "RxRetryRatio: 11.0% TxRate: 154850 RxRate: 229410 FBRate: 51610 TxFwFrms: 67 TxFwFail: 0 "
         "Noise: -93 {-94 -93 1} time: 24.4secs fgApp: com.piroam.ar V: T Band: 5GHz")


def test_ios27_stats():
    (e,) = parse_message(STATS)
    assert e.kind == "stats" and e.ssid == "Office" and e.rssi == -56 and e.snr == 18
    assert e.cca == 23 and e.channel == 132 and e.width_mhz == 40 and e.band == "5"
    assert e.tx_mbps == 154.8 and e.rx_mbps == 229.4
    x = e.extra
    assert x["motion"] == "moving" and x["chains"] == [-56, -73] and x["noise"] == -93
    assert (x["cca_self"], x["cca_other"], x["cca_intf"]) == (4, 11, 8)
    assert x["bcn_per"] == 0.0 and x["tx_retry_ratio"] == 131.4 and x["rx_retry_ratio"] == 11.0
    assert x["fg_app"] == "com.piroam.ar" and x["fb_mbps"] == 51.6


def test_ios27_kernel_rssi_changed():
    (e,) = parse_message("kernel{}[0] <NOTICE>: wlan0:com.apple.p2p.en0: IO80211PeerManager::reportDataPathEvents "
                         "APPLE80211_M_RSSI_CHANGED RSSI -56 noise -93 snr 18. Core0Rssi:-56 Core1Rssi:-73")
    assert e.kind == "rssi" and e.rssi == -56 and e.snr == 18
    assert e.extra == {"noise": -93, "chains": [-56, -73]}


def test_ios27_join_timing():
    line = ("[corewifi] AUTO-JOIN: Updated join status (uuid=D30DE, intf=en0, ssid='Office' (4d6572727272616b69), "
            "error=0, eap=[sup=0 mode=0 state=0 client=0], start=2026-12-02 08:19:10.860 +0100, "
            "assoc=2026-12-02 08:19:13.303 +0100 (2442ms), auth=2026-12-02 08:19:13.925 +0100 (3064ms), "
            "linkup=2026-12-02 08:19:13.953 +0100 (3092ms), end=2026-12-02 08:19:13.953 +0100 (3092ms), "
            "ipv4=2026-12-02 08:19:19.344 +0100 (8483ms), ipv4Primary=(null) (0ms), auto=no, pmAssertion=0ms")
    (e,) = parse_message(line)
    assert e.kind == "join" and e.ssid == "Office"
    assert e.extra == {"uuid": "D30DE", "error": 0, "assoc_ms": 2442, "auth_ms": 3064,
                       "linkup_ms": 3092, "ipv4_ms": 8483, "auto": False}


def test_ios27_assoc_network():
    line = ("[corewifi] AUTO-JOIN: Updated associated network (Office - ssid=4d6572727272616b69 (3583255254), "
            "bssid=02:11:22:77:88:a0, security=wpa2-personal, rsn=[mcast=aes_ccm, bip=none], channel=5g132/40, "
            "cc=NO, phy=n/ac/ax, rssi=-57, wasConnectedDuringSleep=0")
    (e,) = parse_message(line)
    assert e.kind == "assoc" and e.bssid == "02:11:22:77:88:a0" and e.channel == 132 and e.rssi == -57
    assert e.extra == {"security": "wpa2-personal", "phy": "n/ac/ax"}


def test_ios27_link_state_and_lqa():
    (e,) = parse_message("kernel: 001780.115989 wlan0.E[8762] [wcl] logTransition@207:FSM NET_MANAGER: in state: "
                         "NET_MANAGER_STATE_WAITING_FOR_IP got event: NET_MANAGER_EVENT_IPV4_STATUS moved into: "
                         "NET_MANAGER_STATE_LINK_UP")
    assert e.kind == "link_state" and e.extra == {"from": "WAITING_FOR_IP", "event": "IPV4_STATUS", "state": "LINK_UP"}
    (e,) = parse_message("WiFiLQAMgrLinkRecommendationNotify: channel score: lqa=3, chq=3, sig-str=4, tx-rate=3, "
                         "rx-rate=3, tx-lat=3, rx-lat=5, tx-loss=5, rx-loss=4 txPer=0.0%, p50-lat=3, p95-lat=124, "
                         "RT=0x0, link-recommendation=0x0")
    assert e.kind == "lqa" and e.extra["lqa"] == 3 and e.extra["p95_lat"] == 124 and e.extra["sig_str"] == 4


def test_prefilter():
    from piroam.sources.ios_wifi import is_relevant
    assert is_relevant(IOS27_RSSI)
    assert not is_relevant("nsurlsessiond{Network}[176] <DEBUG>: nw_association becoming dormant")
    assert is_relevant("Rssi: -55 Snr:26", full_log=False)



if __name__ == "__main__":
    import traceback
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    passed = 0
    for fn in fns:
        try:
            fn()
            print(f"PASS {fn.__name__}")
            passed += 1
        except Exception:
            print(f"FAIL {fn.__name__}")
            traceback.print_exc()
    print(f"\n{passed}/{len(fns)} passed")
    sys.exit(0 if passed == len(fns) else 1)


def test_switched_off_antenna_is_no_reading():
    # power save: iOS writes 0 for the receive chain it switched off; that is not 0 dBm
    (e,) = parse_message(STATS.replace("{-56 -73}", "{-56 0}"))
    assert e.extra["chains"] == [-56, None]
    (e,) = parse_message(STATS)
    assert e.extra["chains"] == [-56, -73]
