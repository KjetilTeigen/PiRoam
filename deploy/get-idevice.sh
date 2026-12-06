#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-only
# PiRoam, Copyright (C) 2026 Kjetil Teigen Hansen (TeigenRF) and PiRoam contributors. See LICENSE.
#
# Put idevice's tools (idevice-tools, idevice_id) into a folder, usually the
# PiRoam venv's bin. idevice (https://github.com/jkcoxson/idevice) is MIT
# licensed; PiRoam uses it to read the iPhone and falls back to pymobiledevice3
# when it is missing. A pinned release, checked against its SHA-256.
#
#   sh deploy/get-idevice.sh .venv/bin
#
# Exit 0: installed (or already there). Exit 1: no build for this computer, or
# the download failed; PiRoam then uses pymobiledevice3.
set -e
DEST=${1:-.venv/bin}
TAG=v0.1.68
UP=https://github.com/jkcoxson/idevice/releases/download/$TAG
OWN=https://github.com/KjetilTeigen/PiRoam/releases/download/idevice-$TAG    # arm64 Linux, built by .github/workflows/idevice-arm64.yml

case "$(uname -s)/$(uname -m)" in
  Darwin/arm64)          URL=$UP/idevice-tools-macos-arm-$TAG.zip;   SUM=fc4c2a74a3d2899bc33a7c2ed42d367e843b9dd6854bb3b1b257274b1ce712fa ;;
  Darwin/x86_64)         URL=$UP/idevice-tools-macos-intel-$TAG.zip; SUM=ba27ffd646a06ac411e185607343a8e8da437d1fa52a24a2d7c6411d4d8d1447 ;;
  Linux/x86_64)          URL=$UP/idevice-tools-linux-$TAG.zip;       SUM=87132c556db29b4fbaab8315f17fd0aa4eda0eee7c887ee80dad59ded68ce87f ;;
  Linux/aarch64|Linux/arm64) URL=$OWN/idevice-tools-linux-arm64-$TAG.zip; SUM=${IDEVICE_ARM64_SHA256:-} ;;
  *) echo "idevice: no build for $(uname -s) $(uname -m), using pymobiledevice3"; exit 1 ;;
esac

# the tools must start here: the Linux build needs glibc 2.38 (Ubuntu 24.04 or newer)
runs() { "$DEST/idevice-tools" --version >/dev/null 2>&1 && "$DEST/idevice_id" --version >/dev/null 2>&1; }
if [ -x "$DEST/idevice-tools" ] && [ -x "$DEST/idevice_id" ] && [ "$(cat "$DEST/.idevice-version" 2>/dev/null)" = "$TAG" ]; then
  if runs; then exit 0; fi
  rm -f "$DEST/idevice-tools" "$DEST/idevice_id" "$DEST/.idevice-version"
  echo "idevice does not start on this computer (too old a Linux?), using pymobiledevice3"; exit 1
fi

# download with curl, wget or Python (a fresh Ubuntu has no curl)
fetch() {   # url file
  if command -v curl >/dev/null 2>&1; then curl -fsSL --retry 2 -o "$2" "$1"
  elif command -v wget >/dev/null 2>&1; then wget -q -O "$2" "$1"
  else python3 -c 'import sys, urllib.request; urllib.request.urlretrieve(sys.argv[1], sys.argv[2])' "$1" "$2" 2>/dev/null
  fi
}

TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
if ! fetch "$URL" "$TMP/idevice.zip"; then
  echo "idevice: download failed ($URL), using pymobiledevice3"; exit 1
fi
if [ -z "$SUM" ]; then
  # the arm64 build carries its checksum next to it
  fetch "$URL.sha256" "$TMP/sum" && SUM=$(cut -d' ' -f1 < "$TMP/sum") || true
fi
GOT=$( (shasum -a 256 "$TMP/idevice.zip" 2>/dev/null || sha256sum "$TMP/idevice.zip") | cut -d' ' -f1)
if [ -z "$SUM" ] || [ "$GOT" != "$SUM" ]; then
  echo "idevice: checksum mismatch, not installed, using pymobiledevice3"; exit 1
fi
mkdir -p "$TMP/x" "$DEST"
python3 -m zipfile -e "$TMP/idevice.zip" "$TMP/x"
for f in idevice-tools idevice_id; do
  install -m 755 "$TMP/x/$f" "$DEST/$f"
done
if ! runs; then
  rm -f "$DEST/idevice-tools" "$DEST/idevice_id"
  echo "idevice does not start on this computer (too old a Linux?), using pymobiledevice3"; exit 1
fi
echo "$TAG" > "$DEST/.idevice-version"
echo "idevice $TAG installed in $DEST (MIT, https://github.com/jkcoxson/idevice)"
