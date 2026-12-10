# Changelog

All notable changes to PiRoam. The newest version is at the top.

## Unreleased

### Added
- **Full layout:** the Wide layout with six ready charts, two per row: RSSI and
  SNR, RSSI per antenna, PHY rates with CCA, CCA with beacon loss and Tx retry,
  CCA self, other and interference, and latency with link score. **Reset
  charts** goes back to the charts of the layout in use.

### Fixed
- Saved runs show the channel width again. Explore lost it when a log line had
  a band but no width, or when a roam candidate on another channel came in. The
  AP chips and the AP table show it, the Explore CSV has a `width_mhz` column,
  and Replay shows it in the timeline summary and the Network tile (no more
  `/null` or `/undefined`).
- More room between the Window buttons (1 min, 5 min, 15 min, 1 h, All).

## 1.1 (2026-12-07)

### Added
- **Replay** plays a saved run back through the Live dashboard, as it was, with
  play, pause, speed and a seek bar. Explore has a Replay button for the
  selected run.

### Changed
- Replay moves the run's clock every frame and draws up to 20 times a second,
  so 1x plays smoothly.
- The window buttons get some room under the header.

### Fixed
- No empty run files while PiRoam waits for the iPhone: a run file is made with
  the first measurement.

## 1.0.x (2026-12-04 to 2026-12-06)

### Added
- The Pi's clock is set from the iPhone over USB (a Raspberry Pi has no battery
  clock).
- `./run.sh` to try PiRoam on a Mac with one command.
- Layout editor: Classic and Wide layouts, and any panel can be moved and
  resized.
- The iPhone is read with idevice (MIT), with pymobiledevice3 as fallback.
- **Anonymize:** made-up BSSIDs, SSIDs, IP addresses and phone name, for
  screenshots to share.
- Charts and layout are kept on the server, with export and import.
- README pictures, a setup diagram and the full metric list; tested on Ubuntu
  24.04.5 LTS.

### Fixed
- Only an iPhone on the USB cable is read, and the header shows which one.
  Before, PiRoam could fall back to a phone reachable over Wi-Fi, which gave a
  few seconds of data and then dropped.
- Charts no longer jump while hovering.
- A receive chain that iOS switches off (power save) is no reading, not 0 dBm.
  Percent axes end at 100%.
- Linux: PiRoam checks that idevice starts and names any missing Ubuntu
  packages. `get-idevice` downloads with curl, wget or Python.

## 1.0 (2026-12-04)

- First public release: watch an iPhone roam, live, from a WLAN Pi.
