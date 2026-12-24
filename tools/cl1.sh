#!/bin/sh
# review probes (not for main): sh tools/cl1.sh probe 'K' ... (one pytest per K, four at a time) | old 'K' ... (the host of 7ba4c0231) | mut ID...
export SP2_NO_JOBDESK='cloud session: no jobdesk'
what=$1; shift
case $what in
  old) git fetch -q --depth 1 origin 7ba4c023123530ec059a0e8d7cf22a6ed6915c78 || exit 9
       git checkout -q 7ba4c023123530ec059a0e8d7cf22a6ed6915c78 -- host/served/rtrun.py host/cal/zerogate.py host/served/realsession.py host/session/ready.py || exit 9
       TAG=old; export TAG; what=probe ;;
esac
case $what in
  probe) printf '%s\n' "$@" | xargs -P"${P:-2}" -I{} sh -c 'uv run pytest -q -s -rA -p no:cacheprovider -m "not timing" tests/test_cl1_probe.py -k "$(echo "{}" | sed "s,+, and ,g")" 2>&1 | grep -v "^{" | tail -40' ;;
  mut) uv run python tools/cl1_mutants.py "$@" ;;
esac
