#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-only
# Install PiRoam on a WLAN Pi and add Apps > PiRoam to the front panel.
# Run on the Pi from the project folder:  sudo sh deploy/wlanpi/install-wlanpi.sh
# Re-run after a wlanpi-fpms update (that replaces the menu file).
set -e
HERE=$(cd "$(dirname "$0")" && pwd)
PROJ=$(cd "$HERE/../.." && pwd)

if [ "$(id -u)" != 0 ]; then echo "Run with sudo"; exit 1; fi
if [ "$PROJ" != /home/wlanpi/piroam ]; then
  echo "Note: the service expects the project in /home/wlanpi/piroam (found $PROJ)"
fi

# 1. Python environment (needs internet the first time)
if [ ! -x "$PROJ/.venv/bin/piroam" ]; then
  apt-get install -y python3-venv usbmuxd
  # sudo -u drops the environment: pass a proxy through explicitly (ssh -R setups)
  AS_USER="sudo -u wlanpi env HOME=/home/wlanpi http_proxy=${http_proxy:-} https_proxy=${https_proxy:-} HTTP_PROXY=${HTTP_PROXY:-} HTTPS_PROXY=${HTTPS_PROXY:-}"
  [ -x "$PROJ/.venv/bin/pip" ] || $AS_USER python3 -m venv "$PROJ/.venv"
  $AS_USER "$PROJ/.venv/bin/pip" install -e "$PROJ[ios]"
fi
# idevice (MIT) reads the iPhone when its arm64 build is available; pymobiledevice3
# above stays as the fallback. Checked against its SHA-256.
apt-get install -y libavahi-client3 >/dev/null 2>&1 || true
sudo -u wlanpi env HOME=/home/wlanpi https_proxy=${https_proxy:-} HTTPS_PROXY=${HTTPS_PROXY:-} \
  sh "$PROJ/deploy/get-idevice.sh" "$PROJ/.venv/bin" || true

# 2. systemd service (started from the front panel, not at boot)
install -m 644 "$HERE/piroam.service" /etc/systemd/system/piroam.service
sync
systemctl daemon-reload
echo "Service installed: systemctl start piroam"

# 3. Clock: the Pi has no battery clock; PiRoam reads the iPhone's time over USB,
# and the dashboard sends the browser's time.
# A root helper that only accepts a number, and a sudoers rule for just that helper.
install -m 755 "$HERE/piroam-settime" /usr/local/sbin/piroam-settime
if visudo -cf "$HERE/sudoers-piroam" >/dev/null; then
  install -m 440 "$HERE/sudoers-piroam" /etc/sudoers.d/piroam
else
  echo "sudoers rule did not validate, skipped (PiRoam then corrects only its own time)"
fi
sync

# 4. Front panel menu
FPMS_PY=/opt/wlanpi-fpms/bin/python
if [ ! -x "$FPMS_PY" ]; then
  echo "wlanpi-fpms not found in /opt/wlanpi-fpms, skipping the front panel button"
  exit 0
fi
PKG=$("$FPMS_PY" -c 'import fpms, os; print(os.path.dirname(fpms.__file__))')
MOD="$PKG/modules/apps/piroam.py"

restore() {
  echo "Restoring the original front panel menu"
  [ -f "$PKG/fpms.py.piroam-bak" ] && cp "$PKG/fpms.py.piroam-bak" "$PKG/fpms.py"
  rm -f "$MOD"
  systemctl restart wlanpi-fpms
}

install -m 644 "$HERE/fpms_piroam.py" "$MOD"
rm -rf "$PKG/modules/apps/__pycache__"
# the copy must be complete and must compile before the menu refers to it
if ! cmp -s "$HERE/fpms_piroam.py" "$MOD" || ! grep -q "^class PiRoam" "$MOD" \
   || ! "$FPMS_PY" -m py_compile "$MOD"; then
  echo "The PiRoam menu module did not copy correctly:"
  ls -l "$HERE/fpms_piroam.py" "$MOD"
  restore
  exit 1
fi
"$FPMS_PY" "$HERE/patch_fpms.py" "$PKG/fpms.py"
# flush to the SD card now: a power cut shortly after installing could
# otherwise leave a new file empty (that broke the menu before)
sync
systemctl restart wlanpi-fpms
sleep 4
if systemctl is-active --quiet wlanpi-fpms; then
  echo "Done: front panel > Apps > PiRoam"
else
  echo "The front panel did not start. Last log lines:"
  journalctl -u wlanpi-fpms -n 15 --no-pager
  restore
  exit 1
fi
