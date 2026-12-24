#!/bin/sh
# review probes (not for main): sh tools/cl1.sh probe 'K' ... (one pytest per K, four at a time) | old 'K' ... (the host of 1b17414f4) | mut ID...
export SP2_NO_JOBDESK='cloud session: no jobdesk'
what=$1; shift
case $what in
  old) git fetch -q --depth 1 origin 1b17414f45eb6e864814148a76e72b5c4b07e728 || exit 9
       git checkout -q 1b17414f45eb6e864814148a76e72b5c4b07e728 -- host/served/rtrun.py host/cal/zerogate.py host/served/realsession.py host/session/ready.py || exit 9
       TAG=old; export TAG; what=probe ;;
esac
case $what in
  probe) printf '%s\n' "$@" | xargs -P"${P:-2}" -I{} sh -c 'uv run pytest -q -s -rA -p no:cacheprovider -m "not timing" tests/test_cl1_probe.py -k "$(echo "{}" | sed "s,+, and ,g")" 2>&1 | grep -v "^{" | tail -40' ;;
  mut) uv run python tools/cl1_mutants.py "$@" ;;
esac
case $what in
  a) P=2 sh tools/cl1.sh probe test_pause+go+1.3 test_pause+go+2.5 test_pause+go+5.0 test_pause+still+2.5 test_pause+newzero+1.3 test_pause+newzero+2.5 test_pause+newzero+5.0 test_go_waiting+1.3+True test_go_waiting+0.5+True
     uv run python tools/cl1_mutants.py fast L7 L9 L11 L14 L15 L16 ;;
  b) P=3 sh tools/cl1.sh probe test_chord test_every_other test_stop_latency+True+stopScript "test_stop_latency+True-stop+not stopScript" test_stop_latency+False+stopScript test_ready_meets_rest ;;
esac
