# Sourced by hwc's ops_service_env (hwc/ops/sh/ops-lib.sh) after <state>/env/<service>.env, with $svc and $state set: the part of a
# service's environment that is this project's. Every service's routines are one catalogue, <state>/routines, unless its env file says
# otherwise: whichever hub saved a routine, the others list it (the SIM hub's state is its own, the routines are not).
SP2_ROUTINES_DIR=${SP2_ROUTINES_DIR:-$state/routines}
export SP2_ROUTINES_DIR
# Rust hard-real-time daemon (`sp2-daemon`) is the default for sim/real when a matching
# cached binary exists; set SP2_RTCORE=0 in <state>/env/<svc>.env for legacy fallback.
case "$(printf '%s' "${SP2_RTCORE:-1}" | tr '[:upper:]' '[:lower:]')" in
  0|false|no|off) ;;
  *)
    if [ -z "${SP2_DAEMON_BIN:-}" ]; then
      rt_root=${HWC_ROOT:-$(ops_root 2>/dev/null || true)}
      rt_key=
      rt_bin=
      [ -z "$rt_root" ] || rt_key=$(sh "$rt_root/deploy/build-rtcore.sh" --hash 2>/dev/null || true)
      [ -z "$rt_root" ] || rt_bin=$(sh "$rt_root/deploy/build-rtcore.sh" --bin 2>/dev/null || true)
      if [ -n "$rt_key" ] && [ -n "$rt_bin" ] && [ -x "$rt_bin" ]; then
        SP2_DAEMON_BIN=$rt_bin
        SP2_RTCORE=1
        export SP2_DAEMON_BIN SP2_RTCORE
      else
        # #1285: no daemon for this commit's key, and SP2_RTCORE=0 was not set: the service would run the frozen Python runner without a
        # trace. The marker is never silent: the deploy's check refuses it (host/tools/preflight.py daemon_problems).
        SP2_RTCORE_MISSING=${rt_key:-unknown}
        export SP2_RTCORE_MISSING
      fi
      unset rt_root rt_key rt_bin
    fi
    ;;
esac
