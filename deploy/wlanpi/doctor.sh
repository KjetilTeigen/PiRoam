#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-only
# PiRoam on a WLAN Pi: check every part of the install and say what is wrong.
#   sudo sh deploy/wlanpi/doctor.sh          check only
#   sudo sh deploy/wlanpi/doctor.sh --fix    also repair (the Python part needs internet)
# Typical damage it finds: files left empty by a power cut shortly after installing.
PROJ=/home/wlanpi/piroam
HERE=$(cd "$(dirname "$0")" && pwd)
FIX=0; [ "$1" = "--fix" ] && FIX=1
BAD=0
ok()   { echo "  ok    $*"; }
bad()  { echo "  FAIL  $*"; BAD=$((BAD + 1)); }
info() { echo "  info  $*"; }

if [ "$(id -u)" != 0 ]; then echo "Run with sudo"; exit 1; fi

echo "== Project files ($PROJ)"
if [ -s "$PROJ/piroam/server.py" ]; then ok "project copied"; else bad "project missing or empty: copy it again with rsync from the Mac"; fi
EMPTY_SRC=$(find "$PROJ/piroam" "$PROJ/deploy" -type f -size 0 ! -name "__init__.py" 2>/dev/null)
if [ -z "$EMPTY_SRC" ]; then ok "no empty project files"; else bad "empty project files (copy again with rsync):"; echo "$EMPTY_SRC" | sed 's/^/          /'; fi

echo "== Python environment ($PROJ/.venv)"
VENV_OK=1
if [ ! -x "$PROJ/.venv/bin/python" ]; then
  bad "no .venv"; VENV_OK=0
else
  EMPTY_VENV=$(find "$PROJ/.venv" -type f -size 0 \( -name "*.py" -o -name "*.so" -o -name "piroam" -o -name "pymobiledevice3" -o -name "*.pth" \) ! -name "__init__.py" ! -name "py.typed" 2>/dev/null | head -20)
  if [ -n "$EMPTY_VENV" ]; then bad "empty files in .venv (damaged install):"; echo "$EMPTY_VENV" | sed 's/^/          /'; VENV_OK=0; else ok "no empty files in .venv"; fi
  if ERR=$(sudo -u wlanpi env HOME=/home/wlanpi "$PROJ/.venv/bin/python" -c "import piroam.server, fastapi, uvicorn, pymobiledevice3" 2>&1); then
    ok "piroam, fastapi, uvicorn, pymobiledevice3 import"
  else
    bad "imports fail:"; echo "$ERR" | tail -3 | sed 's/^/          /'; VENV_OK=0
  fi
  if [ -s "$PROJ/.venv/bin/piroam" ]; then ok "piroam command"; else bad "piroam command missing or empty"; VENV_OK=0; fi
  # the log reader is the pymobiledevice3 command: it loads far more than the package import
  if ERR=$(sudo -u wlanpi env HOME=/home/wlanpi timeout 60 "$PROJ/.venv/bin/pymobiledevice3" --help 2>&1 >/dev/null); then
    ok "pymobiledevice3 command starts"
  else
    bad "pymobiledevice3 command crashes:"; echo "$ERR" | tail -6 | sed 's/^/          /'; VENV_OK=0
  fi
fi
if [ $VENV_OK = 0 ] && [ $FIX = 1 ]; then
  # repair in place, never delete: a failed download must not cost a working install
  AS_USER="sudo -u wlanpi env HOME=/home/wlanpi http_proxy=${http_proxy:-} https_proxy=${https_proxy:-}"
  if ! $AS_USER timeout 20 "$PROJ/.venv/bin/python" -m pip download --no-deps -q -d /tmp/rl-net-test pip >/dev/null 2>&1 \
     && ! $AS_USER timeout 20 python3 -c "import urllib.request; urllib.request.urlopen('https://pypi.org/simple/pip/', timeout=10)" >/dev/null 2>&1; then
    bad "no internet on the Pi: the Python repair is skipped, nothing was changed (use the proxy, then sudo -E)"
  else
    # empty files (power cut) can sit inside pip itself: then rebuild clean.
    # Safe here: internet works, and the fresh pip comes from Python's own copy.
    CLEAR=""; [ -n "${EMPTY_VENV:-}" ] && CLEAR="--clear"
    info "repairing .venv ${CLEAR:+(clean rebuild) }this takes a few minutes"
    if $AS_USER python3 -m venv $CLEAR "$PROJ/.venv" && $AS_USER "$PROJ/.venv/bin/pip" install -q -e "$PROJ[ios]"; then
      sync; ok ".venv repaired"
    else
      bad ".venv repair failed, see the pip output above"
    fi
  fi
fi

echo "== Service"
UNIT=/etc/systemd/system/piroam.service
if cmp -s "$HERE/piroam.service" "$UNIT"; then ok "service file"; else
  bad "service file missing, empty or old"
  if [ $FIX = 1 ]; then install -m 644 "$HERE/piroam.service" "$UNIT"; sync; systemctl daemon-reload; ok "service file reinstalled"
    systemctl is-active --quiet piroam && systemctl restart piroam && ok "piroam restarted with it"; fi
fi
if systemctl is-active --quiet piroam; then ok "piroam is running"; else info "piroam is not running"; fi
if PORT_USER=$(ss -ltnpH 'sport = :8080' 2>/dev/null) && [ -n "$PORT_USER" ] && ! echo "$PORT_USER" | grep -q piroam; then
  bad "port 8080 is used by something else: $PORT_USER"
else ok "port 8080 free or used by piroam"; fi
echo "  last service log:"
journalctl -u piroam -n 12 --no-pager -o cat 2>/dev/null | sed 's/^/          /'

echo "== Clock (set from your browser)"
info "time now: $(date)"
if cmp -s "$HERE/piroam-settime" /usr/local/sbin/piroam-settime && cmp -s "$HERE/sudoers-piroam" /etc/sudoers.d/piroam; then
  ok "clock helper installed"
else
  bad "clock helper missing or old (PiRoam still corrects its own time)"
  if [ $FIX = 1 ]; then
    install -m 755 "$HERE/piroam-settime" /usr/local/sbin/piroam-settime
    visudo -cf "$HERE/sudoers-piroam" >/dev/null && install -m 440 "$HERE/sudoers-piroam" /etc/sudoers.d/piroam
    sync; ok "clock helper installed"
  fi
fi
journalctl -t piroam -n 1 --no-pager -o cat 2>/dev/null | grep -E "clock set|iPhone clock read" | sed 's/^/  info  last: /'

echo "== iPhone"
if lsusb 2>/dev/null | grep -qi "apple"; then ok "iPhone on USB: $(lsusb | grep -i apple | head -1 | cut -d' ' -f7-)"; else bad "no iPhone on USB (plug it in, tap Trust)"; fi
if systemctl is-active --quiet usbmuxd; then ok "usbmuxd running"; else info "usbmuxd not running (it starts when the iPhone is plugged in)"; fi
if [ -x "$PROJ/.venv/bin/idevice_id" ]; then
  DEV=$(sudo -u wlanpi env HOME=/home/wlanpi timeout 15 "$PROJ/.venv/bin/idevice_id" 2>&1)
  case "$DEV" in *"connection_type: Usb"*) ok "iPhone visible to idevice (reader: idevice)";;
    *) bad "idevice does not see the iPhone (Trust on the phone?): $(echo "$DEV" | tail -2 | tr '\n' ' ')";; esac
elif [ -x "$PROJ/.venv/bin/pymobiledevice3" ]; then
  info "reader: pymobiledevice3 (no idevice build installed)"
  DEV=$(sudo -u wlanpi env HOME=/home/wlanpi timeout 30 "$PROJ/.venv/bin/pymobiledevice3" usbmux list 2>&1)
  case "$DEV" in *Identifier*|*UniqueDeviceID*|*DeviceName*) ok "iPhone visible to pymobiledevice3";;
    *Traceback*) info "pymobiledevice3 crashed, see above";;
    *) bad "pymobiledevice3 does not see the iPhone (Trust on the phone?): $(echo "$DEV" | tail -2 | tr '\n' ' ')";; esac
fi

echo "== Front panel"
FPMS_PY=/opt/wlanpi-fpms/bin/python
if [ -x "$FPMS_PY" ]; then
  PKG=$("$FPMS_PY" -c 'import fpms, os; print(os.path.dirname(fpms.__file__))')
  MOD="$PKG/modules/apps/piroam.py"
  if cmp -s "$HERE/fpms_piroam.py" "$MOD"; then ok "menu module intact"; else
    bad "menu module missing, empty or old"
    if [ $FIX = 1 ]; then install -m 644 "$HERE/fpms_piroam.py" "$MOD"; rm -rf "$PKG/modules/apps/__pycache__"; sync; ok "menu module reinstalled"; NEED_FPMS=1; fi
  fi
  if grep -q "piroam-menu" "$PKG/fpms.py" && "$FPMS_PY" -m py_compile "$PKG/fpms.py" 2>/dev/null; then ok "menu entry present"; else
    bad "menu entry missing or menu file damaged"
    if [ $FIX = 1 ]; then "$FPMS_PY" "$HERE/patch_fpms.py" "$PKG/fpms.py" && sync && NEED_FPMS=1; fi
  fi
  [ "${NEED_FPMS:-0}" = 1 ] && systemctl restart wlanpi-fpms
  if systemctl is-active --quiet wlanpi-fpms; then ok "front panel running"; else bad "front panel not running"; fi
fi

echo
if [ $BAD = 0 ]; then echo "All good."; else
  echo "$BAD problem(s) found."
  if [ $FIX = 0 ]; then echo "Repair: sudo -E sh deploy/wlanpi/doctor.sh --fix"
  else echo "Repairs done where possible. Check again: sudo sh deploy/wlanpi/doctor.sh"; fi
fi
