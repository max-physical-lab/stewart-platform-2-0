#!/bin/sh
# deploy/sp2-host.sh <sim|real|camd>: what launchd runs for each service, from ~/deploy/<svc> (environment, the wait for the tailnet address, log rotation, the child and its signals, the liveness probe, the crash report). This project's part is deploy/hooks/env.sh and deploy/hooks/launch.sh; the rest is hwc/ops/sh/service-host.sh.
# This file only finds hw-console's tool (hwc/ops/sh/service-host.sh, tools/plat.sh) and runs it over this checkout's deploy/ops.json: `hwc ops host` does the same.
here=$(cd "$(dirname "$0")" && pwd)
. "$here/../tools/plat.sh" || exit 78
exec sh "$HWC_OPS_SH/service-host.sh" "$@"
