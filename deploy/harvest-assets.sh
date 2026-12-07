#!/bin/sh
# deploy/harvest-assets.sh <lane dir> <sha12>: take a lane run's build products into the staged deploy instead of rebuilding them. hwc/ops/sh/harvest-assets.sh; the directories and the freshness judge are deploy/ops.json `assets`.
# This file only finds hw-console's tool (hwc/ops/sh/harvest-assets.sh, tools/plat.sh) and runs it over this checkout's deploy/ops.json: `hwc ops harvest` does the same.
here=$(cd "$(dirname "$0")" && pwd)
. "$here/../tools/plat.sh" || exit 78
exec sh "$HWC_OPS_SH/harvest-assets.sh" "$@"
