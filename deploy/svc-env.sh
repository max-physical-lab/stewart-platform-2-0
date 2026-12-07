# Sourced by deploy/sp2-host.sh and deploy/deploy-felix.sh (not run): the environment a service runs with, read one way, so the deploy's
# --check sees what the service sees. sp2_service_env <svc> <state> <endpoints.json> sets, in this shell and exported:
#   the caller's SP2_* variables dropped (launchd gives a service none), then <state>/env/<svc>.env sourced (its stdout discarded: a stray
#   echo must not become part of a value), then SP2_STATE_DIR (the SIM hub's is <state>/sim; the others' is <state>), SP2_ROUTINES_DIR (every
#   service's is <state>/routines unless its env file says otherwise: one catalogue of saved routines, whichever hub saved it; the SIM hub's
#   state is its own, the routines are not), SP2_SERVICE and SP2_ALLOW (endpoints.json `allow`). Returns 78 when the env file is unreadable, or jq cannot read the table.
# Also dropped: a build cache the caller's interactive shell moved onto a removable volume (felix's ~/.zshrc points it at a scratch volume, and
# camd.command, run by Terminal.app, inherits it). A service never depends on a removable disk: 12-07 camd's `uv run` blocked 3 h on
# Terminal's "Removable Volumes" permission prompt (nobody at the clamshell Mac to click it), with no listener and nothing in the log (#438).
sp2_service_env() {
  for _sp2_v in $(env | sed -n 's/^\(SP2_[A-Za-z0-9_]*\)=.*/\1/p'); do unset "$_sp2_v"; done
  for _sp2_v in UV_CACHE_DIR PIP_CACHE_DIR npm_config_cache npm_config_store_dir GOMODCACHE HOMEBREW_CACHE; do
    eval "_sp2_d=\${$_sp2_v:-}"
    case $_sp2_d in /Volumes/*) unset "$_sp2_v" ;; esac
  done
  _sp2_file="$2/env/$1.env"
  [ -r "$_sp2_file" ] || return 78
  set -a
  . "$_sp2_file" >/dev/null || { set +a; return 78; }
  set +a
  SP2_STATE_DIR=$2
  [ "$1" != sim ] || SP2_STATE_DIR="$2/sim"
  SP2_ROUTINES_DIR=${SP2_ROUTINES_DIR:-$2/routines}
  SP2_SERVICE=$1
  SP2_ALLOW=$(jq -r '.allow | [.[]] | join(",")' "$3") || return 78
  export SP2_STATE_DIR SP2_ROUTINES_DIR SP2_SERVICE SP2_ALLOW
}
