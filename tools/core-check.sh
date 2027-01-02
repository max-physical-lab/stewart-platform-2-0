#!/bin/sh
# firmware/g474/core is a link into the installed hwc package: refuse a build when nothing is installed there, or another
# hwc than uv.lock pins.
root=$(cd "$(dirname "$0")/.." && pwd -P)
fail() { echo "firmware/g474/core $1: run uv sync" >&2; exit 1; }
[ -f "$root/firmware/g474/core/fw_cfg.h" ] || fail "has no installed hwc core"
pin=$(sed -n 's/.*hw-console?rev=[0-9a-f]*#\([0-9a-f]*\).*/\1/p' "$root/uv.lock" | head -n 1)
grep -qs "\"commit_id\":\"$pin\"" "$root"/.venv/lib/python3.13/site-packages/hwc-*.dist-info/direct_url.json || fail "is not the hwc uv.lock pins (${pin:-no pin found})"
