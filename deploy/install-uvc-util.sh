#!/bin/sh
# deploy/install-uvc-util.sh: builds jtfrey/uvc-util (MIT; UVC control requests through IOKit) at the pinned commit into ~/.local/bin/uvc-util, the tool
# vision/uvc.py drives (camd --exposure-ms / --gain on macOS). Run on the Mac the camera is on (felix); the paths are passed to gcc, no script of the
# clone runs. Read its source after a pin change: it must open no network or file beyond IOKit (checked at 8110da7: the only fopen is a header-dump option).
# The probes after the build are read-only (device list, controls); setting exposure or gain is camd's, and not while REAL has power.
set -eu
PIN=8110da7025c95eea3096a7181af9a46c0cc7ac37  # 2024-02-26, "master" at the time of the first install (2026-12-13)
dest=${1:-$HOME/.local/bin/uvc-util}
work=$(mktemp -d "${TMPDIR:-/tmp}/uvc-util.XXXXXX")
trap 'rm -rf "$work"' EXIT
git -C "$work" init -q src
git -C "$work/src" fetch -q --depth 1 https://github.com/jtfrey/uvc-util.git "$PIN"
git -C "$work/src" checkout -q FETCH_HEAD
[ "$(git -C "$work/src" rev-parse HEAD)" = "$PIN" ] || { echo "install-uvc-util: fetched commit is not the pin $PIN" >&2; exit 1; }
s=$work/src/src
mkdir -p "$(dirname "$dest")"
gcc -o "$dest" -framework IOKit -framework Foundation "$s/uvc-util.m" "$s/UVCController.m" "$s/UVCType.m" "$s/UVCValue.m"
"$dest" -d || echo "install-uvc-util: no UVC camera on this Mac (the build itself is fine)" >&2
