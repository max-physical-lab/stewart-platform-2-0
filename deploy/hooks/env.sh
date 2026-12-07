# Sourced by hwc's ops_service_env (hwc/ops/sh/ops-lib.sh) after <state>/env/<service>.env, with $svc and $state set: the part of a
# service's environment that is this project's. Every service's routines are one catalogue, <state>/routines, unless its env file says
# otherwise: whichever hub saved a routine, the others list it (the SIM hub's state is its own, the routines are not).
SP2_ROUTINES_DIR=${SP2_ROUTINES_DIR:-$state/routines}
export SP2_ROUTINES_DIR
