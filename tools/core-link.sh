#!/bin/sh
# firmware/g474/core (not in git) is a link to the C core in the installed hwc package, made here for the environment
# this checkout runs in; another hwc than uv.lock pins is refused.
root=$(cd "$(dirname "$0")/.." && pwd -P)
venv=${UV_PROJECT_ENVIRONMENT:-${VIRTUAL_ENV:-$root/.venv}}
site=$venv/lib/python3.13/site-packages
fail() { echo "firmware/g474/core: $1: run uv sync" >&2; exit 1; }
[ -f "$site/hwc/motor/core/fw_cfg.h" ] || fail "no hwc core is installed in $venv"
pin=$(sed -n 's/.*hw-console?rev=[0-9a-f]*#\([0-9a-f]*\).*/\1/p' "$root/uv.lock" | head -n 1)
grep -qs "\"commit_id\":\"$pin\"" "$site"/hwc-*.dist-info/direct_url.json || fail "$venv has another hwc than uv.lock pins (${pin:-no pin found})"
[ "$(readlink "$root/firmware/g474/core")" = "$site/hwc/motor/core" ] || ln -sfn "$site/hwc/motor/core" "$root/firmware/g474/core"
