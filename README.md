# PiRoam

**Watch an iPhone roam, live, from a WLAN Pi, a Mac, a Linux PC or Windows.**

Plug an iPhone into a WLAN Pi, a MacBook, a Linux PC or a Windows PC. PiRoam reads the phone's own Wi-Fi
log over the USB cable and shows it in a browser:

- Grafana-style charts of RSSI, SNR, noise, channel busy, retries, beacon loss,
  PHY rates and latency;
- a roam timeline showing which AP, band and channel the phone was on and for how long;
- every roam, with its reason, timing and candidates.

Every recording is saved, so you can replay it, explore it and download it later.

![PiRoam Live view: tiles, six charts and the roam timeline of an 18 minute walk](docs/images/live.png)

<sub>All pictures here use made-up data from
[piroam/demo_run.py](piroam/demo_run.py): an invented office with five
APs on 2.4, 5 and 6 GHz.</sub>

There is no app to install on the phone, no cloud and no account. All the source
code is in this repository. PiRoam is free software under the
[GNU AGPL-3.0](LICENSE): read [Free forever](#free-forever) below.

> PiRoam is an independent project. It is not made, endorsed or supported by
> the WLAN Pi project or by Apple. "WLAN Pi" and "iPhone" are used here only to
> say what PiRoam runs on and works with.

## MacBook

No installer, no app, no account. On a Mac with an iPhone and a cable:

```bash
git clone https://github.com/KjetilTeigen/PiRoam.git
cd PiRoam
./run.sh
```

1. Plug in the iPhone, unlock it and tap **Trust** if it asks. PiRoam reads only
   a phone on the USB cable, never one the Mac reaches over Wi-Fi. The top right
   of the dashboard shows which phone it is reading, or "no iPhone on USB".
2. `./run.sh` sets itself up the first time (about a minute, it needs internet
   once) and opens the dashboard in your browser.
3. Walk around with the phone. Stop with Ctrl+C. Runs are saved in `runs/`.

No iPhone at hand? `./run.sh --demo` shows made-up data, and **Runs > Replay**
plays a finished 18 minute demo walk.

- **What it needs:** Python 3.9 or newer, which macOS has. If the Mac asks to
  install the command line tools, say yes (or run `xcode-select --install`).
- **What it touches:** nothing outside the folder. Everything goes in `.venv`
  and `runs/` inside it. Delete the folder to remove PiRoam.
- **Options:** any `piroam` option works, for example `./run.sh --port 8090`.
  If port 8080 is taken, `run.sh` picks the next free one.
- **No git?** Download the ZIP from the green **Code** button on GitHub, unzip
  it and run `sh run.sh` in that folder.
- **The dashboard on the iPhone itself:** open `http://<the Mac's IP>:8080`
  in Safari on the phone, on the same network as the Mac. Users report that
  this works on the same iPhone PiRoam is reading. macOS may ask to allow
  incoming connections for Python the first time.

## Windows PC

Windows 10 or 11, tested with Python 3.14. It needs Python 3, Git and Apple's
iPhone driver (the **Apple Devices** app from the Microsoft Store, or iTunes).
In PowerShell:

```powershell
git clone https://github.com/KjetilTeigen/PiRoam.git
cd PiRoam
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -e ".[all]"
piroam --wifi ios
```

Plug in the iPhone, unlock it and tap **Trust**, then open
<http://127.0.0.1:8080>. Stop with Ctrl+C. Next time: `cd PiRoam`,
`.\.venv\Scripts\Activate.ps1`, `piroam --wifi ios`. On Windows PiRoam reads
the phone with pymobiledevice3, and if PowerShell refuses to run
`Activate.ps1`, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once.

## Linux PC (Ubuntu)

The same `./run.sh` as on a Mac. Tested on a ThinkPad with Ubuntu 24.04.5 LTS.

- If it asks for packages, install them: `sudo apt install python3-venv usbmuxd`.
- Unlock the phone, plug it in and tap **Trust**. Then unplug it and plug it
  back in once, so Linux picks up the trust.
  Phone and camera icons that come and go on the Ubuntu desktop around
  that moment are the desktop trying to open the phone's photos; PiRoam does
  not need them. If they keep coming back, you can stop the desktop from
  opening phones and cameras (this also turns off photo import until you
  undo it; not tested yet):

  ```bash
  systemctl --user mask gvfs-gphoto2-volume-monitor gvfs-afc-volume-monitor
  ```

  Log out and in again. Undo with `systemctl --user unmask` and the same two names.
- If the phone charges but PiRoam says "no iPhone on USB", try another
  cable. A USB-C to USB-A cable worked where a USB-C to USB-C cable did not.
  `lsusb | grep -i apple` should list the iPhone.
- Ubuntu 24.04 or newer (x86_64) uses idevice; older versions use
  pymobiledevice3, which takes a minute longer to install the first time.

## Recommended setup on a WLAN Pi

![iPhone on a USB cable into the WLAN Pi; the dashboard opens in a browser over Ethernet, Wi-Fi, USB OTG or Bluetooth](docs/images/setup.svg)

- **The iPhone goes into a USB-A port on the WLAN Pi.** PiRoam reads the
  phone's Wi-Fi log, and its clock, over that cable. Nothing is installed on
  the phone.
- **The front panel starts and stops PiRoam:** Apps > PiRoam.
- **Any browser shows the dashboard:** over Ethernet or Wi-Fi, a laptop on the
  USB OTG cable, or a phone over Bluetooth, even the same iPhone.
- **No SSH while you work.** SSH (or a keyboard) is only needed once, to install
  PiRoam on the Pi.

## What you get

Every value comes from the iPhone's own Wi-Fi log, so it is what the phone
itself sees:

| | |
|---|---|
| **Signal** | RSSI, RSSI per antenna, noise floor, SNR |
| **Channel** | channel, width and band (2.4, 5, 6 GHz); channel busy (CCA) split into **self**, **other** (other Wi-Fi) and **interference** (non-Wi-Fi) |
| **Link health** | beacon loss %, Tx PER, Tx and Rx retry %, Tx / Rx / fallback PHY rate |
| **Experience** | latency p50 and p95, Apple's link score (1 to 5), moving or stationary |
| **Roams** | from and to AP, reason, roam time in ms, trigger threshold, every candidate with RSSI, score and AP load, scans, aborts, packets lost |
| **Joins and drops** | association, authentication, link-up and IPv4 time in ms; link down, deauth, beacon lost |

## How it works

iOS gives apps no Wi-Fi RSSI and no roam events. The phone's unified log has
them, though, and a computer the phone trusts can read that log over USB.
PiRoam reads it with [idevice](https://github.com/jkcoxson/idevice) (MIT),
or with [pymobiledevice3](https://github.com/doronz88/pymobiledevice3) where
there is no idevice build, and parses the Wi-Fi lines. No diagnostic profile is needed. Confirmed on
iOS 27.3.

| kind | every | fields |
|---|---|---|
| `stats` | 5 s | SSID, moving/stationary, channel, width, band, RSSI + per antenna, noise, SNR, CCA (self / other / interference), beacon loss %, Tx PER, Tx/Rx retry %, Tx/Rx/fallback PHY rate |
| `rssi` | on change | RSSI, per-antenna RSSI, noise, SNR, channel/width/band |
| `lqm`, `lqa` | 5 s | link quality, Apple link scores, p50 / p95 latency |
| `roam_done` | per roam | from/to BSSID, channel and RSSI, reason, roam time in ms, target SNR/CCA, trigger threshold, candidates (RSSI, score, AP load) |
| `roam_start`, `roam_trigger`, `roam_target`, `roam_eval`, `roam_counters` | | roam decision, threshold, each candidate, edge of cell, scans, aborts, packets lost |
| `join` | per join | SSID, error, assoc / auth / link-up / IPv4 time in ms |
| `assoc`, `link_state` | on change | BSSID, security, PHY, channel; link up, deauth, link down |
| `ap_env`, `rrm`, `tx_ac` | | AP environment, 802.11k neighbour reports, per-AC Tx counters |

Each run is one JSON Lines file (`runs/<name>.jsonl`): one record per line, with
its timestamp. It is easy to read in any language.

## Install on a WLAN Pi

1. Copy this repository to the Pi as `/home/wlanpi/piroam`:

   ```bash
   git clone https://github.com/KjetilTeigen/PiRoam.git /home/wlanpi/piroam
   ```

   You can also copy it from a computer with `rsync` or `scp`.

2. Run the installer on the Pi (it needs internet the first time, for the Python packages):

   ```bash
   cd ~/piroam && sudo sh deploy/wlanpi/install-wlanpi.sh
   ```

It installs:

- a Python environment;
- a `piroam` systemd service, started from the front panel and not at boot;
- the clock helper, so the iPhone or your browser can set the Pi's time (see [Clock](#clock));
- **Apps > PiRoam** on the front panel, with Status, Start and Stop.

**Status** shows:

- whether the service is running;
- whether the iPhone is plugged in;
- whether its Wi-Fi log is coming in;
- RSSI, channel and roam count;
- the dashboard addresses.

A `wlanpi-fpms` update replaces the menu file: run the installer again after one.
Something wrong? `sudo sh deploy/wlanpi/doctor.sh` checks every part, and
`--fix` repairs it.

### Use it

1. Plug the iPhone into a USB port on the Pi. Unlock the phone and tap **Trust**.
2. On the front panel, choose **Apps > PiRoam > Start**.
3. Open the dashboard in any browser, using an address shown under **Status**
   (no SSH needed):
   - over Ethernet or Wi-Fi: `http://<pi address>:8080`;
   - from a laptop on the USB OTG cable: `http://198.18.42.1:8080`;
   - from your phone over Bluetooth pairing (PAN): `http://198.18.43.1:8080`.
4. Walk. When you are done, choose **Stop** on the front panel. The run is saved.

## Dashboard

**Live** has tiles with the current values, a row of charts and the roam timeline.

- **Layout:** pick **Classic** (tiles on top, charts, timeline, log), **Wide**
  for a big screen (tiles left, the event log in the middle, charts right, the
  timeline across the bottom) or **Full**: Wide with six ready charts (RSSI and
  SNR, RSSI per antenna, PHY rates with CCA, CCA with beacon loss and Tx retry,
  CCA self, other and interference, and latency with link score). **Reset
  charts** goes back to the charts of the layout in use.
  - **Edit layout** lets you drag any panel by its top bar and resize it from
    its corner. The other panels make room. **Done** keeps it as **My layout**.
  - **Saved on the Pi:** your charts and layout are kept in `runs/setup.json`
    on the computer running PiRoam, so every browser, phone and tablet gets the
    same setup, and a new port or cleared browser data loses nothing.
    **Export setup** and **Import setup** (Runs tab) move it as a file, to keep
    or to share.
  - On a phone the dashboard stays one column.

  ![Wide layout: tiles on the left, the event log in the middle, six charts on the right and the roam timeline across the bottom](docs/images/wide.png)

- **Anonymize** (top right) shows made-up BSSIDs, SSIDs, IP addresses and phone
  name everywhere: tiles, charts, timeline, log, Explore and its CSV. Good for
  screenshots on social media. The same real value always gets the same made-up
  one in your browser, and the radios of one AP still look related. Saved runs
  and **Save** keep the real values.
- **Window:** 1 min, 5 min, 15 min, 1 h or the whole run. Live views keep
  scrolling.
- **Zoom:**
  - Drag across any chart or the timeline to zoom into that stretch. All charts
    and the timeline follow.
  - On a phone, pinch to zoom.
  - On a laptop, pinch the trackpad or hold Ctrl and scroll.
  - Scroll sideways to pan.
  - **Back** steps out one zoom at a time, **-** zooms out, and **Reset zoom**
    returns to the live window.
  - When you zoom in far enough, every sample shows as a dot. Large ranges keep
    every spike: each pixel column shows its lowest and highest value.

  ![Zoomed in on 4 minutes: a roam into a 2.4 GHz AP where a microwave oven raises CCA interference, retries and latency, then a roam out](docs/images/zoom.png)
- **Charts:**
  - Click a tile to show or hide that metric.
  - Click a legend chip to hide a line.
  - **+ metric** adds any of about 20 metrics, and **+ chart** adds a panel.
  - A chart takes two units, so CCA can sit next to the PHY rate.
  - The layout is saved in the browser.
- **Crosshair:** hovering shows one crosshair across every chart and the
  timeline, with each value at that moment and the AP the phone was on.
  Double-click a chart for full screen.
- **Roam timeline:**
  - Four lanes: AP, band and channel, RSSI (green strong, red weak), and events
    (roams, joins, link drops).
  - Zoom in and the bars show the time on each AP and the average RSSI.
  - Hover for details.
  - Below it: time per AP, visits, average RSSI and roam times.

**Explore** loads a saved run and filters it:

![Explore with the Interference preset: 30 samples on the 2.4 GHz AP, with summary, overview, distribution, scatter, per-AP table and roams](docs/images/explore.png)

- **Filters:**
  - Time: drag on the overview.
  - Band and AP.
  - Conditions on any metric, such as RSSI < -70, CCA > 50 or Tx retry > 20.
  - Quick presets: weak signal, busy channel, interference, retries, beacon
    loss, slow, low PHY, and around roams.
- **Results:** a summary, a distribution, a scatter of one metric against
  another, a per-AP table and the list of roams.
- **CSV** exports the selected samples.

On a phone the same dashboard stacks into one column:

<img src="docs/images/phone.png" alt="PiRoam on a phone: tiles and charts in one column" width="300">

**Runs** lists every saved recording with its start time, length, roam count and size.

- **Replay** plays a run back through your own Live dashboard, exactly as it
  looked while it was recorded: tiles, charts, roam timeline and event log, with
  the window moving along. No iPhone needed. **Play / pause** (or the space bar),
  speed from 1x to 60x, a bar to jump to any moment, and **Whole run** to see it
  all at once. You can zoom as in live. **Back to live** ends the replay.
- **Explore** opens it in the Explore tab, where **Load** analyses the whole run and **Replay** plays it in Live.
- **Save** downloads a copy to the device you are on.
- **Load old copy** puts a saved file back on the Pi, so you can replay or
  explore it again.
- **Start new run** closes the current file and starts a new one, with an
  optional name. **Stop recording** stops saving, and the dashboard stays live.
- A run starts with the first data from the iPhone, so PiRoam waiting for a
  phone leaves no empty runs behind.
- **Delete** removes a run from the Pi, after you confirm.

## Clock

A Raspberry Pi has no battery clock. Without internet it boots with the time it
saved at shutdown, often hours off.

PiRoam fixes it from two clocks that are right:

- **The iPhone, over USB:** as soon as a trusted iPhone is plugged in, PiRoam
  reads the phone's clock over the cable, to within a few milliseconds. If the
  Pi is more than 2 s off, PiRoam sets it. It checks again every 10 minutes, and
  every 10 s while no phone answers. `--no-phone-clock` turns this off.
- **The browser:** when you open the dashboard, it compares the Pi's time with
  the time of your phone or laptop. If they differ by more than 2 s, it sends its
  own time.

How it is set:

- **Setting the Pi's clock:** the installer adds a small root helper,
  `/usr/local/sbin/piroam-settime`. The helper accepts only a number, and a
  sudoers rule lets the service run only that helper.
- **Without the helper:** PiRoam corrects only its own timestamps.
- **The current recording:** the run is moved to the right time and renamed to
  its real start time.
- **A Pi with internet (NTP):** PiRoam leaves its clock alone.

## Options

`--raw` also saves the whole device log next to the run.
`--l4 <url>` adds a repeating download test. `--no-phone-clock` stops PiRoam
from setting the clock from the iPhone (see [Clock](#clock)).
`--phone-tool idevice` or `--phone-tool pymobiledevice3` picks the reader
(default: idevice when it is installed). `run.sh` downloads idevice's tools into
`.venv/bin`, checked against their SHA-256, and installs pymobiledevice3 only
when there is no idevice build for the computer. On the WLAN Pi (arm64)
PiRoam builds idevice itself ([workflow](.github/workflows/idevice-arm64.yml));
until that build is published the Pi uses pymobiledevice3.

Prefer to set it up yourself:

```bash
python3 -m venv .venv && .venv/bin/pip install -e .
sh deploy/get-idevice.sh .venv/bin  # the reader (or: .venv/bin/pip install -e ".[ios]")
.venv/bin/piroam --wifi ios          # the plugged-in iPhone
.venv/bin/piroam --demo              # made-up data, no phone needed
```

## Development

```bash
.venv/bin/pip install -e ".[ios,dev]" && .venv/bin/python -m pytest
```

- The server is FastAPI: [piroam/server.py](piroam/server.py).
- The log parser is in [piroam/sources/ios_wifi.py](piroam/sources/ios_wifi.py).
- The dashboard is plain HTML, CSS and JavaScript with no libraries, in
  [piroam/web](piroam/web).
- The WLAN Pi front panel parts are in [deploy/wlanpi](deploy/wlanpi).
- `piroam --demo` writes the made-up demo run into the runs folder, to try the
  dashboard without a phone (Runs > Replay).
  [tools/screenshots.mjs](tools/screenshots.mjs) retakes the README pictures.

## Free forever

PiRoam was written to be free for everyone who works with Wi-Fi, and to stay free.

It is licensed under the **GNU Affero General Public License v3.0** (see
[LICENSE](LICENSE)). In plain words:

- You may use, study, copy, change and share PiRoam, at home or at work.
- If you share PiRoam or anything built from it, you must share its complete
  source code under the same license.
- The same applies if you let other people use it over a network, for example
  as a hosted service.
- You may not take PiRoam, close it up and sell it, put it in a closed product,
  or rent it out as a service while keeping your changes to yourself. Doing so
  breaks the license.

This is a plain-language summary. The license text in [LICENSE](LICENSE) is
what counts.

**A word to anyone thinking of making money from this:** don't. PiRoam is open
source and nobody should profit from locking it up.

- If someone breaks the license, we will enforce it.
- Anything built on PiRoam has to be published under AGPL-3.0 too. We will copy
  any such work and release it here, free, for everyone.

## Contributing

Contributions are very welcome: bug reports, log lines from new iOS versions,
fixes, new features and better docs. Read [CONTRIBUTING.md](CONTRIBUTING.md)
to get started.

## Where the code comes from

PiRoam was written from scratch for this project. It contains no code from
other Wi-Fi roaming or survey tools, free or commercial. It uses these open
source libraries, installed separately:

| library | license | used for |
|---|---|---|
| [idevice](https://github.com/jkcoxson/idevice) | MIT | reading the iPhone log and clock over USB (default) |
| [pymobiledevice3](https://github.com/doronz88/pymobiledevice3) | GPL-3.0-or-later | the same, where there is no idevice build |
| [FastAPI](https://github.com/fastapi/fastapi) | MIT | the web server |
| [Uvicorn](https://github.com/encode/uvicorn) | BSD-3-Clause | running the server |
| [python-multipart](https://github.com/Kludex/python-multipart) | Apache-2.0 | loading old copies of runs |

Copyright (C) 2026 Kjetil Teigen Hansen (TeigenRF) and PiRoam contributors.
