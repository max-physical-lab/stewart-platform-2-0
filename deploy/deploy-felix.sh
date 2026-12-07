#!/bin/sh
# deploy/deploy-felix.sh <sim|real|camd> <sha|main> [--build-assets] [--assets-from <lane dir>] [--force-human '<reason>']
# On felix, from the main checkout: put commit <sha> (main: origin/main) behind com.stewart2.<svc>. Each sha is its own worktree,
# ~/deploy/sp2-<sha12>; the service's symlink ~/deploy/<svc> says which one runs, so a rollback is `deploy-felix.sh <svc> <prev>`
# (the previous directory is kept). Every step is one line of ~/sp2-state/deploy.log (JSONL). A live switch also makes the annotated
# tag deploy/<UTC>-<sha12> (pushed to origin): a rollback can name that tag as its <ref>. docs/entrypoints.md has the commands.
#   0 one deploy at a time (lockf on ~/sp2-state/run/deploy.lock)
#   1 fetch, resolve the sha
#   2 gate (real, camd): host.tools.deploygate; real is also refused when it would be newer than what the sim hub serves (real may only lag)
#   3 the worktree (reused if there), uv sync --frozen; it must be clean (a dirty one would serve a `-dirty` commit)
#   4 assets: --assets-from (deploy/harvest-assets.sh), else an APFS clone of the running deploy's; stale -> exit 4 (rerun with
#     --build-assets: npm run assets in the background under tools/lane.sh; call again when it is done). Judged by source.assetsfresh alone
#     (the provenance's stale products, then the push gate's checks: motion space, build hashes, delivery), the same ones a test would trip on
#   5 host.server --check in the staged directory (no port, no session)
#   6 a rollback target before the switch: the directory the symlink points at now (`prev_dir`), or none (a service's first
#     deploy with no sp2-live either). A target that is gone is refused (exit 2): nothing is switched that cannot go back
#   7 gate again (real), just before the switch; the symlink, launchctl kickstart -k (not installed yet: stop here, deploy/install.sh <svc>)
#   8 poll the service's probe (endpoints.json `probe`: /api/deploy, camd /status; curl -f, so a 503 is no answer) until it answers with
#     the new sha (SP2_POLL_S, 90 s); a real deploy then restarts camd (its Terminal loop runs ~/deploy/real: restart_camd, #368); then tag it (deploy/<UTC>-<sha12>, pushed; a failed tag is
#     logged as tag "none" and the deploy stays live); otherwise roll back: to prev_dir and kickstart, polled for the previous sha
#     the same way (logged as live true|false); with no prev_dir stop the label (bootout: a failed first version is not left serving)
#     exit 6 (the previous version answers, or there is none); exit 8 when the previous version does not answer either
# Exit: 0 live (or staged, not installed) | 2 refused by the gate or no rollback target | 4 stale assets | 5 check failed | 6 rolled back | 7 dirty | 8 rolled back, but the previous version does not answer | 64 usage
# The first sim deploy: prev_dir is sp2-live (the twin's checkout, which the new label runs as well). Rollback is a symlink, never a
# name computed from a sha, so no alias has to exist.
set -u
state=${SP2_STATE_DIR:-$HOME/sp2-state}
mkdir -p "$state/run" "$state/logs"
. "$(dirname "$0")/../tools/plat.sh"  # plat_lockf_cmd: the lock below runs before the rest of this file
lockf_cmd=$(plat_lockf_cmd "$(dirname "$0")/../tools")
if [ -z "${SP2_DEPLOY_LOCKED:-}" ]; then  # 0: one at a time (-t 0: a second one says so at once instead of queueing)
  SP2_DEPLOY_LOCKED=1 exec $lockf_cmd -k -t 0 "$state/run/deploy.lock" sh "$0" "$@"
fi
svc=${1:-} ref=${2:-}
here=$(cd "$(dirname "$0")" && pwd)
. "$here/endpoints.sh"
services=$(sp2_services "$here/endpoints.json") || { echo "deploy: needs jq and $here/endpoints.json" >&2; exit 78; }
sp2_has "$services" "$svc" || { echo "usage: sh deploy/deploy-felix.sh $services <sha|main> [--build-assets] [--assets-from DIR] [--force-human REASON]" >&2; exit 64; }
[ -n "$ref" ] || { echo "deploy: which commit? <sha|main>" >&2; exit 64; }
shift 2
build=0 from= force=
while [ $# -gt 0 ]; do
  case $1 in
    --build-assets) build=1 ;;
    --assets-from) from=${2:?--assets-from <lane dir>}; shift ;;
    --force-human) force=${2:-}; [ -n "$force" ] || { echo "deploy: --force-human needs the reason" >&2; exit 64; }; shift ;;
    *) echo "deploy: unknown option $1" >&2; exit 64 ;;
  esac
  shift
done
. "$here/../tools/plat.sh"
# felix only: run on oscar it made ~/deploy there and built the assets on oscar's lane, exit 4 telling it to come back (11-30)
m=$(plat_machine)
[ "$m" = felix ] || { echo "deploy: the services run on felix, this is $m: run it there, from felix's main checkout (docs/entrypoints.md)" >&2; exit 64; }
deploys=${SP2_DEPLOY_DIR:-$HOME/deploy}
repo=${SP2_REPO:-$(dirname "$here")}
label=com.stewart2.$svc
t0=$(date +%s)
who=agent
[ -z "$force" ] || who=human
asset_flag=; [ "$build" = 1 ] && asset_flag=--assets
(cd "$here/.." && uv run python tools/estimate.py deploy --svc "$svc" $asset_flag) >&2 2>/dev/null || true  # the time to expect (tools/estimate.py; best effort)
prev_dir=$(readlink "$deploys/$svc" 2>/dev/null | sed 's|.*/||')  # the version the switch replaces, by its directory
if [ -z "$prev_dir" ] && [ "$svc" = sim ] && [ -d "$deploys/sp2-live" ]; then  # the first sim deploy replaces com.stewart2.twin's checkout
  prev_dir=sp2-live
fi
prev=
if [ -n "$prev_dir" ] && [ -d "$deploys/$prev_dir" ]; then prev=$(git -C "$deploys/$prev_dir" rev-parse --short=12 HEAD 2>/dev/null); fi
sha12=

log() {  # log <phase> [key json]…: one deploy.log line
  phase=$1; shift
  extra='{}'
  while [ $# -ge 2 ]; do extra=$(printf '%s' "$extra" | jq -c --arg k "$1" --argjson v "$2" '. + {($k): $v}'); shift 2; done
  jq -nc --arg utc "$(date -u +%Y-%m-%dT%H:%M:%SZ)" --arg svc "$svc" --arg sha "$sha12" --arg prev "$prev" --arg phase "$phase" \
    --arg who "$who" --arg force "$force" --argjson el "$(( $(date +%s) - t0 ))" --argjson x "$extra" \
    '{utc: $utc, svc: $svc, sha: $sha, prev: $prev, phase: $phase, who: $who, force_reason: (if $force == "" then null else $force end), elapsed_s: $el} + $x' \
    >> "$state/deploy.log"
}
say() { echo "deploy[$svc]: $*"; }
gate() {  # gate <dir>: host.tools.deploygate in that checkout; 0 ok, else logs `refused` and exits 2
  out=$(cd "$1" && uv run --frozen python -m host.tools.deploygate "$svc" ${force:+--force-human "$force"}) && return 0
  why=$(printf '%s' "$out" | jq -c . 2>/dev/null); log refused gate "${why:-null}"  # no or bad output: null, never an empty --argjson
  say "refused by the gate: $out"
  exit 2
}

# 1
git -C "$repo" fetch -q origin || { say "git fetch failed"; exit 1; }
[ "$ref" = main ] && ref=origin/main
sha=$(git -C "$repo" rev-parse --verify -q "$ref^{commit}") || { say "no commit $ref"; exit 64; }
sha12=$(printf '%s' "$sha" | cut -c1-12)
staging="$deploys/sp2-$sha12"
say "$ref = $sha12 (now: ${prev:-none})"

# 2
if [ "$svc" = real ]; then  # real may lag sim, never lead it. Sim's commit is what the sim hub serves (its /api/deploy), not a
  # directory name: com.stewart2.twin runs sp2-live, which no symlink names, and a checkout switched but not restarted is not what runs
  simsha=$(curl -s -m 5 "$(cd "$repo" && uv run --frozen python -m core.paths url sim)/api/deploy" | jq -r '.sha // empty' 2>/dev/null)
  if [ -z "$force" ] && { [ -z "$simsha" ] || ! git -C "$repo" merge-base --is-ancestor "$sha" "$simsha"; }; then
    log refused gate "$(jq -nc --arg s "${simsha:-none}" '{code: "real_ahead_of_sim", msg: ("sim runs " + $s)}')"
    say "refused: $sha12 is not sim's commit (${simsha:-none}) or an ancestor of it: deploy sim first"
    exit 2
  fi
fi

# 3
mkdir -p "$deploys"
if [ ! -d "$staging" ]; then
  git -C "$repo" worktree add -q --detach "$staging" "$sha" || { say "worktree add failed"; exit 1; }
fi
log staged
[ "$svc" = sim ] || gate "$staging"
(cd "$staging" && uv sync --frozen -q) || { say "uv sync failed in $staging"; exit 1; }
if [ -n "$(git -C "$staging" status --porcelain)" ]; then
  say "$staging is not clean (git status): it would serve a -dirty commit"
  git -C "$staging" status --short | head -n 20
  exit 7
fi

# 4
if [ -n "$from" ]; then
  sh "$here/harvest-assets.sh" "$from" "$sha12"
  rc=$?
  if [ "$rc" -ne 0 ]; then
    log refused gate "$(jq -nc --arg f "$from" --argjson rc "$rc" '{code: "harvest_refused", msg: ("harvest-assets.sh " + $f + " exited " + ($rc | tostring))}')"
    exit "$rc"
  fi
  assets=harvested
elif [ "$build" = 1 ]; then
  log building
  # 4 workers, as tools/bootstrap.sh builds them: 6 asked 12 half-GB slots, more than a 16 GB felix with its hubs and camd can ever
  # admit (the lane's exit 76, #319); 4 is 8 slots
  say "npm run assets in the background (lane, 4 workers): $state/logs/assets-$sha12.log; deploy again when it is done"
  (cd "$staging" && nohup sh tools/lane.sh 4 npm run assets > "$state/logs/assets-$sha12.log" 2>&1 < /dev/null &)
  exit 0
else
  assets=kept
  if [ ! -e "$staging/web/assets/rig.json" ]; then
    for src in "$deploys/$svc" "$deploys/sim" "$deploys/sp2-live"; do
      if [ -e "$src/web/assets/rig.json" ]; then
        say "assets: an APFS clone of $(cd "$src" && pwd -P)"
        plat_clone "$src/web/assets" "$staging/web/" && { [ ! -d "$src/cad/out" ] || plat_clone "$src/cad/out" "$staging/cad/"; } || exit 1
        assets=cloned
        break
      fi
    done
  fi
fi
rc=0
fresh=$(cd "$staging" || { echo "no staged checkout: $staging"; exit 2; }; uv run --frozen python -m source.assetsfresh 2>&1) || rc=$?  # a failed cd is a crash (2), not a stale verdict  # the one freshness judgement (harvest-assets.sh asks the same); --repair: a collision.npz whose stamp alone moved is stamped again here (twin.restamp) instead of served to a session that refuses to open (#467)
case $rc in
  0) stale= ;;
  1) stale=${fresh:-"source.assetsfresh exited 1 without output"} ;;  # a stale verdict with no words still refuses
  *)  # the judge crashed: not a stale product, so no rebuild; the deploy stops before the switch
    log refused gate "$(jq -nc --arg m "$fresh" --arg rc "$rc" '{code: "freshness_check_failed", msg: ("source.assetsfresh exited " + $rc + ": " + $m)}')"
    say "the freshness check failed (exit $rc, not a stale product): fix it, then deploy again"
    printf '%s\n' "$fresh"
    exit 1 ;;
esac
if [ -n "$stale" ]; then
  log refused gate "$(jq -nc --arg m "$stale" '{code: "stale_assets", msg: $m}')"
  say "stale assets: rerun with --build-assets"
  printf '%s\n' "$stale"
  exit 4
fi

# 5
# the environment sp2-host.sh gives this service (deploy/svc-env.sh, the same reading): the check judges the rig, camera and machine it will run with
. "$staging/deploy/svc-env.sh"
check=$(cd "$staging" && { sp2_service_env "$svc" "$state" "$staging/deploy/endpoints.json" || { echo "no environment for $svc: $state/env/$svc.env"; exit 78; }; } && uv run --frozen python -m host.server --check --machine "${SP2_MACHINE:-emu}" ${SP2_CAMERA:+--camera "$SP2_CAMERA"})
rc=$?
checked=$(printf '%s' "$check" | jq -c . 2>/dev/null); checked=${checked:-null}  # jq exits 0 on empty input
if [ "$rc" -ne 0 ]; then
  log refused check "$checked"
  say "host.server --check failed:"
  printf '%s\n' "$check"
  exit 5
fi
log checked check "$checked" assets "\"$assets\""

# 6
if [ -n "$prev_dir" ] && [ ! -d "$deploys/$prev_dir" ]; then
  log refused gate "$(jq -nc --arg d "$prev_dir" '{code: "no_rollback_target", msg: ($d + " is gone")}')"
  say "refused: $deploys/$prev_dir is gone: a failed switch could not be rolled back"
  exit 2
fi

# 7
[ "$svc" = sim ] || gate "$staging"
ln -sfn "sp2-$sha12" "$deploys/$svc"
if ! launchctl print "gui/$(id -u)/$label" >/dev/null 2>&1; then
  say "$deploys/$svc -> sp2-$sha12; $label is not installed: sh deploy/install.sh $svc"
  exit 0
fi
launchctl kickstart -k "gui/$(id -u)/$label" || say "kickstart failed (launchd will retry)"

# 8
url=$(cd "$staging" && uv run --frozen python -m core.paths url "$svc")
probe=$(sp2_probe "$here/endpoints.json" "$svc")
answers() {  # answers <sha12>: poll $url$probe until it reports <sha12> (SP2_POLL_S); 0 when it does, 1 at the deadline (no sha: 1 at once)
  [ -n "$1" ] || return 1
  until_t=$(( $(date +%s) + ${SP2_POLL_S:-90} ))
  while [ "$(date +%s)" -lt "$until_t" ]; do
    got=$(curl -sf -m 3 "$url$probe" | jq -r '.sha // empty' 2>/dev/null)
    [ "$got" = "$1" ] && return 0
    sleep 2
  done
  return 1
}
restart_camd() {  # restart_camd <sha12>: camd runs ~/deploy/real's code from its Terminal loop (~/sp2-state/camd.command, camera TCC), which
  # restarts it only when it exits: a real deploy ends the running camd and waits for the loop to bring up this deploy's (#368)
  cport=$(jq -r '.services.camd.port' "$here/endpoints.json")
  cpid=$(lsof -tnP -iTCP:"$cport" -sTCP:LISTEN 2>/dev/null | head -1)
  if [ -z "$cpid" ]; then say "camd: nothing listens on $cport (is camd.command running in Terminal?)"; log camd restarted false; return 0; fi
  kill "$cpid"
  until_t=$(( $(date +%s) + ${SP2_POLL_S:-90} ))
  while [ "$(date +%s)" -lt "$until_t" ]; do
    [ "$(curl -sf -m 3 "http://127.0.0.1:$cport/status" | jq -r '.sha // empty' 2>/dev/null)" = "$1" ] && { say "camd: restarted at $1"; log camd restarted true; return 0; }
    sleep 2
  done
  say "camd: not answering $1 within ${SP2_POLL_S:-90} s after its restart (see ~/sp2-state/logs/camd.out.log and camd.err.log)"; log camd restarted false
}
if answers "$sha12"; then
  tag="deploy/$(date -u +%Y%m%dT%H%M%SZ)-$sha12"  # the name a rollback takes (docs/entrypoints.md)
  if git -C "$repo" tag -a "$tag" -m "$svc: $sha12 (replaces ${prev:-nothing})" "$sha" && git -C "$repo" push -q origin "$tag"; then
    log live tag "\"$tag\""
    say "live: $url answers $sha12; tagged $tag"
  else
    log live tag '"none"'
    say "live: $url answers $sha12; the tag $tag was not made or pushed (git -C $repo push origin $tag)"
  fi
  [ "$svc" = real ] && restart_camd "$sha12"
  sh "$here/prune-deploys.sh" "$deploys" | while IFS= read -r line; do say "$line"; done  # the releases this one leaves behind (#349)
  exit 0
fi
say "$url did not answer $sha12 within ${SP2_POLL_S:-90} s: rolling back to ${prev_dir:-nothing}"
if [ -n "$prev_dir" ]; then
  ln -sfn "$prev_dir" "$deploys/$svc"
  launchctl kickstart -k "gui/$(id -u)/$label" || say "rollback: kickstart failed (launchd will retry)"
  if answers "$prev"; then  # the restored version is checked like the new one: a rollback is live only when it answers
    log rolled_back to "\"$prev_dir\"" live true
    say "rolled back: $url answers $prev (the previous version)"
    exit 6
  fi
  log rolled_back to "\"$prev_dir\"" live false
  say "rolled back to $prev_dir, but $url does not answer $prev either: nothing is serving"
  exit 8
fi
launchctl bootout "gui/$(id -u)/$label" 2>/dev/null || say "rollback: $label was not loaded"
say "no previous version: stopped $label (nothing to restore)"
log rolled_back to '"none"' live false
exit 6
