# Sourced by hwc's ops_service_env (hwc/ops/sh/ops-lib.sh) after <state>/env/<service>.env, with $svc and $state set: the part of a
# service's environment that is this project's. Every service's routines are one catalogue, <state>/routines, unless its env file says
# otherwise: whichever hub saved a routine, the others list it (the SIM hub's state is its own, the routines are not).
SP2_ROUTINES_DIR=${SP2_ROUTINES_DIR:-$state/routines}
export SP2_ROUTINES_DIR
# When SP2_RTCORE=1 is enabled in <state>/env/<svc>.env, resolve the matching cached
# `sp2-daemon` release binary (built by `sh deploy/build-rtcore.sh --ship`) if unset.
if [ "${SP2_RTCORE:-0}" = 1 ] && [ -z "${SP2_DAEMON_BIN:-}" ] && [ -n "${HWC_ROOT:-}" ]; then
  rt_key=$(sh "$HWC_ROOT/deploy/build-rtcore.sh" --hash 2>/dev/null || true)
  if [ -n "$rt_key" ] && [ -x "$HOME/.cache/sp2-rtcore/sp2-daemon-$rt_key" ]; then
    SP2_DAEMON_BIN=$HOME/.cache/sp2-rtcore/sp2-daemon-$rt_key
    export SP2_DAEMON_BIN
  fi
fi
