#!/bin/sh
# deploy/deploy-felix.sh <sim|real|camd> <sha|main> [--force-human <reason>]: the switch, seconds: put a prepared commit behind a service (gate, freshness, check, symlink ~/deploy/<svc>, poll, rollback, tag). deploy/deploy-felix.sh --prepare-only <sha|main> [--build-assets] [--assets-from <lane dir>]: everything slow beforehand (worktree ~/deploy/sp2-<sha12>, uv sync, assets, prune); run it as `jobdesk run --why ... -c 4 -- sh deploy/deploy-felix.sh --prepare-only <sha>`. The steps and exit codes are in hwc/ops/sh/deploy.sh; what is this project's is in deploy/ops.json (deploy, assets, the services' not_ahead_of and post_deploy). docs/entrypoints.md.
# This file only finds hw-console's tool (hwc/ops/sh/deploy.sh, tools/plat.sh) and runs it over this checkout's deploy/ops.json: `hwc ops deploy` does the same.
here=$(cd "$(dirname "$0")" && pwd)
. "$here/../tools/plat.sh" || exit 78
exec sh "$HWC_OPS_SH/deploy.sh" "$@"
