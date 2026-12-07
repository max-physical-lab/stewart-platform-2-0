#!/bin/sh
# deploy/prune-deploys.sh [<deploy dir>]: the releases a deploy leaves behind (deploy.sh runs it after each switch that answers). hwc/ops/sh/prune-deploys.sh.
# This file only finds hw-console's tool (hwc/ops/sh/prune-deploys.sh, tools/plat.sh) and runs it over this checkout's deploy/ops.json: `hwc ops prune` does the same.
here=$(cd "$(dirname "$0")" && pwd)
. "$here/../tools/plat.sh" || exit 78
exec sh "$HWC_OPS_SH/prune-deploys.sh" "$@"
