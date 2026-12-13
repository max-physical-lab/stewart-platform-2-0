#!/bin/sh
# deploy/deploy-felix.sh <sim|real|camd> <sha|main> [--force-human <reason>]: the switch, seconds: put a prepared commit behind a service (gate, freshness, check, symlink ~/deploy/<svc>, poll, rollback, tag). deploy/deploy-felix.sh --prepare-only <sha|main> [--build-assets] [--assets-from <lane dir>]: everything slow beforehand (worktree ~/deploy/sp2-<sha12>, uv sync, assets, prune); run it as `jobdesk run --why ... -c 4 -- sh deploy/deploy-felix.sh --prepare-only <sha>`. The steps and exit codes are in hwc/ops/sh/deploy.sh; what is this project's is in deploy/ops.json (deploy, assets, the services' not_ahead_of and post_deploy). docs/entrypoints.md.
# This file only finds hw-console's tool (hwc/ops/sh/deploy.sh, tools/plat.sh) and runs it over this checkout's deploy/ops.json: `hwc ops deploy` does the same.
# `deploy-felix.sh --build-assets <sha>` (jobdesk deploy-build) is `--prepare-only <sha> --build-assets`.
if [ "${1:-}" = --build-assets ]; then ref=${2:-}; shift $(($# < 2 ? $# : 2)); set -- --prepare-only "$ref" --build-assets "$@"; fi
# The asset build runs inside this job's grant (tools/lane.sh: processes = what the job holds / 1 GB). A job sized for a plain prepare (0.6 GB)
# ran the whole build with one process, space alone over 55 min (12-13): refused, with the command that sizes it.
case " $* " in *" --build-assets "*)
  if [ -n "${SP2_LANE_HELD:-}" ] && [ "$SP2_LANE_HELD" -lt 8 ]; then
    echo "deploy: --build-assets in a job that holds $SP2_LANE_HELD half-GB would build with one process; submit it with \`jobdesk deploy-build <sha>\` (or jobdesk run -c 4 -m 4)" >&2
    exit 64
  fi ;;
esac
here=$(cd "$(dirname "$0")" && pwd)
. "$here/../tools/plat.sh" || exit 78
exec sh "$HWC_OPS_SH/deploy.sh" "$@"
