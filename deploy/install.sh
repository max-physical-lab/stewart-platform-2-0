#!/bin/sh
# deploy/install.sh <sim|real|camd|backup|lanewatch|resume> [--uninstall|status]: (re)load com.stewart2.<svc> in this user's launchd from deploy/launchd/<label>.plist.in. This project's steps (the lanewatch retirement) are deploy/hooks/install.sh; the rest is hwc/ops/sh/install.sh.
# This file only finds hw-console's tool (hwc/ops/sh/install.sh, tools/plat.sh) and runs it over this checkout's deploy/ops.json: `hwc ops install` does the same.
here=$(cd "$(dirname "$0")" && pwd)
. "$here/../tools/plat.sh" || exit 78
exec sh "$HWC_OPS_SH/install.sh" "$@"
