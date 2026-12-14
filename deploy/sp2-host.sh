#!/bin/sh
# deploy/sp2-host.sh <sim|real|camd>: what launchd runs for each service, from ~/deploy/<svc> (environment, the wait for the tailnet address, log rotation, the child and its signals, the liveness probe, the crash report). This project's part is deploy/hooks/env.sh and deploy/hooks/launch.sh; the rest is hwc/ops/sh/service-host.sh.
# This file only finds hw-console's tool (hwc/ops/sh/service-host.sh, tools/plat.sh) and runs it over this checkout's deploy/ops.json: `hwc ops host` does the same.
# A service runs the checkout this file is in, whoever starts it: the table and the tools a caller's environment names are dropped (#1190: camd's
# Terminal window, opened from a jobdesk task, named the main checkout's, and every restart ran that one's code). The path is the release's own,
# not the ~/deploy/<svc> link, which moves at the next deploy. Without a .hwc-ops (a development checkout) tools/plat.sh finds the tools.
here=$(cd "$(dirname "$0")" && pwd -P)
HWC_ROOT=$(dirname "$here")
HWC_OPS_FILE=$HWC_ROOT/deploy/ops.json
export HWC_ROOT HWC_OPS_FILE
[ ! -r "$HWC_ROOT/.hwc-ops/ops-lib.sh" ] || { HWC_OPS_SH=$HWC_ROOT/.hwc-ops; export HWC_OPS_SH; }
. "$here/../tools/plat.sh" || exit 78
exec sh "$HWC_OPS_SH/service-host.sh" "$@"
