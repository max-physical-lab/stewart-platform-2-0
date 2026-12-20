#!/bin/sh
# deploy/deploy-felix.sh <sim|real|camd> <sha|main> [--force-human <reason>]: the switch, seconds: put a prepared commit behind a service (gate, freshness, check, symlink ~/deploy/<svc>, poll, rollback, tag). deploy/deploy-felix.sh --prepare-only <sha|main> [--build-assets] [--assets-from <lane dir>]: everything slow beforehand (worktree ~/deploy/sp2-<sha12>, uv sync, assets, prune); run it as `jobdesk run --why ... -c 4 -- sh deploy/deploy-felix.sh --prepare-only <sha>`. The steps and exit codes are in hwc/ops/sh/deploy.sh; what is this project's is in deploy/ops.json (deploy, assets, the services' not_ahead_of and post_deploy). docs/entrypoints.md.
# This file only finds hw-console's tool (hwc/ops/sh/deploy.sh, tools/plat.sh) and runs it over this checkout's deploy/ops.json: `hwc ops deploy` does the same.
# `deploy-felix.sh --build-assets <sha>` is `--prepare-only <sha> --build-assets`: the build on felix itself, the last resort (#836). The usual way is
# `jobdesk deploy-build <sha>` (deploy/build-assets.sh --ship, on a Mac with room: the set is shipped into felix's product cache unless it was built there), then `jobdesk deploy-prepare <sha>`.
# The build is not the prepare's: deploy/build-assets.sh makes the set under no deploy lock, then the prepare takes it from the cache (#830).
if [ "${1:-}" = --build-assets ]; then ref=${2:-}; shift $(($# < 2 ? $# : 2)); set -- --prepare-only "$ref" --build-assets "$@"; fi
# The asset build runs inside this job's grant (tools/lane.sh: processes = what the job holds / 1 GB). A job sized for a plain prepare (0.6 GB)
# ran the whole build with one process, space alone over 55 min (12-13): refused exactly there (under 4 half-GB, or one core: the lane
# then fits one process, #900), with the command that sizes it as .jobdesk.toml's deploy-build does.
case " $* " in *" --build-assets "*)
  if { [ -n "${SP2_LANE_HELD:-}" ] && [ "$SP2_LANE_HELD" -lt 4 ]; } || [ "${SP2_WORKERS:-2}" -lt 2 ]; then
    echo "deploy: --build-assets in a job that holds ${SP2_LANE_HELD:-no} half-GB and ${SP2_WORKERS:-2} processes would build with one process. The products are built on a Mac with room and shipped to felix's cache by \`jobdesk deploy-build <sha>\`, then \`jobdesk deploy-prepare <sha>\` takes them (#836); this form builds on felix itself, the last resort: jobdesk run -c 2 -m 3" >&2
    exit 64
  fi ;;
esac
here=$(cd "$(dirname "$0")" && pwd)
case " $* " in *" --build-assets "*)
  if [ "${1:-}" = --prepare-only ]; then
    case " $* " in *" --assets-from "*) echo "deploy --prepare-only: --build-assets and --assets-from are two ways to get the assets: pick one" >&2; exit 64 ;; esac
    [ -n "${2:-}" ] || { echo "usage: sh deploy/deploy-felix.sh --prepare-only <sha|main> --build-assets" >&2; exit 64; }
    sha=$(sh "$here/build-assets.sh" --resolve "$2") || exit $?
    sh "$here/build-assets.sh" "$sha" || exit $?
    shift 2
    n=$#
    while [ "$n" -gt 0 ]; do a=$1; shift; [ "$a" = --build-assets ] || set -- "$@" "$a"; n=$((n - 1)); done
    set -- --prepare-only "$sha" "$@"
  fi ;;
esac
. "$here/../tools/plat.sh" || exit 78
# The switch's check refuses a commit with no cached rtcore daemon, but only after the prepare has passed. The prepare runs the same check
# (host/tools/preflight.py daemon_problems) first, so the missing daemon is found before the sync, the judge or the build. Felix only:
# deploy.sh refuses the prepare on any other Mac first.
case " $* " in *" --prepare-only "*)
  [ "$(plat_machine)" != felix ] || (cd "$here/.." && uv run --frozen python -m host.tools.preflight) || exit 1 ;;
esac
exec sh "$HWC_OPS_SH/deploy.sh" "$@"
