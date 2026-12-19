# Sourced by hwc's ops_service_env (hwc/ops/sh/ops-lib.sh) after <state>/env/<service>.env, with $svc and $state set: the part of a
# service's environment that is this project's. Every service's routines are one catalogue, <state>/routines, unless its env file says
# otherwise: whichever hub saved a routine, the others list it (the SIM hub's state is its own, the routines are not).
SP2_ROUTINES_DIR=${SP2_ROUTINES_DIR:-$state/routines}
export SP2_ROUTINES_DIR
# The rtcore daemon (`sp2-daemon`) is the only runner (#1303). Its cached binary for this commit's key is named here when one exists; with
# none, the hub refuses to start and prints the fix (`sh deploy/build-rtcore.sh`), so nothing is silently run without it.
if [ -z "${SP2_DAEMON_BIN:-}" ]; then
  rt_root=${HWC_ROOT:-$(ops_root 2>/dev/null || true)}
  rt_bin=
  [ -z "$rt_root" ] || rt_bin=$(sh "$rt_root/deploy/build-rtcore.sh" --bin 2>/dev/null || true)
  if [ -n "$rt_bin" ] && [ -x "$rt_bin" ]; then
    SP2_DAEMON_BIN=$rt_bin
    export SP2_DAEMON_BIN
  fi
  unset rt_root rt_bin
fi
