#!/bin/sh
# deploy/crashreport.sh <svc> <status> <state dir> <checkout dir>: the crash reporter service-host.sh runs after a service exits abnormally (counts, files or comments a GitHub issue). Its rules are hwc/ops/sh/crashreport.sh.
# This file only finds hw-console's tool (hwc/ops/sh/crashreport.sh, tools/plat.sh) and runs it over this checkout's deploy/ops.json: `hwc ops crash` does the same.
here=$(cd "$(dirname "$0")" && pwd)
. "$here/../tools/plat.sh" || exit 78
exec sh "$HWC_OPS_SH/crashreport.sh" "$@"
