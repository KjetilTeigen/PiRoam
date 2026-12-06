#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-only
# PiRoam, Copyright (C) 2026 Kjetil Teigen Hansen (TeigenRF) and PiRoam contributors. See LICENSE.
#
# Run PiRoam on a Mac (or a Linux PC) straight from this folder. No installer:
# the first run sets up a Python environment in ./.venv (it needs internet once),
# and nothing is put outside this folder. Delete the folder to remove PiRoam.
#
#   ./run.sh                 the plugged-in iPhone
#   ./run.sh --demo          made-up data, no phone needed
#   ./run.sh --port 8090     any piroam option works
set -e
export PYTHONWARNINGS=ignore     # hide library warnings (old LibreSSL on macOS Python 3.9)
cd "$(dirname "$0")"

# Python 3.9 or newer: macOS has it (it may offer to install the command line tools once)
PY=""
for c in python3.13 python3.12 python3.11 python3.10 python3; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(sys.version_info < (3, 9))' 2>/dev/null; then
    PY=$c; break
  fi
done
if [ -z "$PY" ]; then
  echo "PiRoam needs Python 3.9 or newer."
  echo "On a Mac, run:  xcode-select --install   then run ./run.sh again."
  exit 1
fi

# Linux: Python's venv module and usbmuxd (it talks to the iPhone) come as packages
if [ "$(uname -s)" = Linux ]; then
  MISSING=""
  "$PY" -c "import ensurepip, venv" 2>/dev/null || MISSING="$MISSING python3-venv"
  case " $* " in *" --demo "*) ;; *) command -v usbmuxd >/dev/null 2>&1 || [ -S /var/run/usbmuxd ] || MISSING="$MISSING usbmuxd" ;; esac
  if [ -n "$MISSING" ]; then
    echo "PiRoam needs:$MISSING"
    echo "Install with:  sudo apt install$MISSING   then run ./run.sh again."
    exit 1
  fi
fi

if [ ! -x .venv/bin/piroam ] || [ pyproject.toml -nt .venv/.piroam-ok ]; then
  echo "First run: setting up PiRoam in $(pwd)/.venv, this takes about a minute..."
  "$PY" -m venv .venv
  .venv/bin/python -m pip install -q --disable-pip-version-check --upgrade pip
  .venv/bin/python -m pip install -q --disable-pip-version-check -e .
  touch .venv/.piroam-ok
fi

# the iPhone reader: idevice (MIT, a small download, checked against its SHA-256),
# or pymobiledevice3 when there is no idevice build for this computer or it is asked for
case " $* " in *" --demo "*) NEED=none ;; *" pymobiledevice3 "*) NEED=pmd ;; *) NEED=any ;; esac
if [ "$NEED" = pmd ] || { [ "$NEED" = any ] && ! sh deploy/get-idevice.sh .venv/bin; }; then
  if [ ! -x .venv/bin/pymobiledevice3 ]; then
    echo "Installing pymobiledevice3, this takes about a minute..."
    .venv/bin/python -m pip install -q --disable-pip-version-check -e ".[ios]"
  fi
fi

# no source given: read the plugged-in iPhone
case " $* " in
  *" --demo "*|*" --wifi "*) ;;
  *) set -- --wifi ios "$@" ;;
esac

# no port given: 8080, or the next free one
case " $* " in
  *" --port "*) PORT=$(echo " $* " | sed -n 's/.* --port \([0-9]*\).*/\1/p') ;;
  *)
    PORT=$(.venv/bin/python - <<'EOF'
import socket
for p in range(8080, 8100):
    s = socket.socket()
    try:
        s.bind(("0.0.0.0", p)); print(p); break
    except OSError:
        pass
    finally:
        s.close()
EOF
)
    set -- "$@" --port "$PORT"
    ;;
esac

echo ""
echo "  PiRoam dashboard:  http://localhost:$PORT"
echo "  Stop with Ctrl+C. Runs are saved in $(pwd)/runs"
echo ""
# open the dashboard in the browser once the server is up (Mac: open, Linux: xdg-open);
# PIROAM_NO_BROWSER=1 skips it
[ -n "$PIROAM_NO_BROWSER" ] || ( for _ in 1 2 3 4 5 6 7 8 9 10; do
    sleep 1
    if .venv/bin/python -c "import urllib.request; urllib.request.urlopen('http://localhost:$PORT/api/status', timeout=1)" 2>/dev/null; then
      if command -v open >/dev/null 2>&1; then open "http://localhost:$PORT"; elif command -v xdg-open >/dev/null 2>&1; then xdg-open "http://localhost:$PORT" >/dev/null 2>&1; fi
      break
    fi
  done ) &
exec .venv/bin/piroam "$@"
