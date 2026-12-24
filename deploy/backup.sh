#!/bin/sh
# deploy/backup.sh: ~/sp2-state -> the SSD offload disk (backup.dest) then a pure backup to the cold HDD (backup.mirror), on the schedule of deploy/launchd/com.stewart2.backup.plist.in (com.stewart2.backup, launched through uv: it holds the Full Disk Access a launchd /bin/sh lacks for a removable volume). What it backs up and where is deploy/ops.json `backup`; the rules are hwc/ops/sh/backup.sh.
# This file only finds hw-console's tool (hwc/ops/sh/backup.sh, tools/plat.sh) and runs it over this checkout's deploy/ops.json: `hwc ops backup` does the same.
[ -z "${SP2_LINKS_LOCAL_H:-}" ] || { SP2_ARCHIVE_LOCAL_H=${SP2_ARCHIVE_LOCAL_H:-$SP2_LINKS_LOCAL_H}; export SP2_ARCHIVE_LOCAL_H; }  # the knob's name before the move
here=$(cd "$(dirname "$0")" && pwd)
. "$here/../tools/plat.sh" || exit 78
exec sh "$HWC_OPS_SH/backup.sh" "$@"
