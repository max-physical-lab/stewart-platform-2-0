#!/bin/sh
# firmware/g474/{core,src,include,build tools} and rtcore/hwc (not in git) are links to the C core, HAL, firmware tools and player's library in the installed hwc
# package, made here for the environment this checkout runs in; another hwc than uv.lock pins is refused.
root=$(cd "$(dirname "$0")/.." && pwd -P)
venv=${UV_PROJECT_ENVIRONMENT:-${VIRTUAL_ENV:-}}
if [ -z "$venv" ]; then
  venv=$root/.venv
  # a release has no .venv of its own: the link names the shared environment it was made for (a service asks before uv runs)
  if [ ! -d "$venv" ]; then
    linked=$(readlink "$root/firmware/g474/core")
    venv=${linked%/lib/python3.13/site-packages/hwc/motor/core}
  fi
fi
site=$venv/lib/python3.13/site-packages
fail() { echo "hwc sources: $1: run uv sync" >&2; exit 1; }
[ -f "$site/hwc/motor/core/fw_cfg.h" ] || fail "no hwc core is installed in ${venv:-any environment}"
[ -f "$site/hwc/motor/rtcore/core/Cargo.toml" ] || fail "no hwc player library is installed in $venv"
pin=$(sed -n 's/.*hw-console?rev=[0-9a-f]*#\([0-9a-f]*\).*/\1/p' "$root/uv.lock" | head -n 1)
grep -qs "\"commit_id\":\"$pin\"" "$site"/hwc-*.dist-info/direct_url.json || fail "$venv has another hwc than uv.lock pins (${pin:-no pin found})"
link() {
  [ -L "$root/$1" ] || [ ! -e "$root/$1" ] || fail "$1 is a folder, not the link: remove it, then"
  [ "$(readlink "$root/$1")" = "$site/$2" ] || ln -sfn "$site/$2" "$root/$1"
}
link firmware/g474/core hwc/motor/core
link firmware/g474/src hwc/motor/hal
link firmware/g474/include hwc/motor/hal_include
for f in platformio.ini extra.py fwid.py target.py flash.sh bootdrill.sh pio.sh; do link "firmware/g474/$f" "hwc/motor/g474/$f"; done
link rtcore/hwc hwc/motor/rtcore
