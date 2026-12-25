# probe only: 40 loaded repeats of the silent-PC test; $1 = 0 the code as it is, 1 wait until link time has passed `end`
export SP2_NO_JOBDESK="cloud session: no jobdesk" PROBE_WAIT=$1 PROBE_OUT=/tmp/g4/power.txt
T=tests/test_g474c_real.py::test_a_silent_pc_is_a_hold_however_long_and_never_a_release
mkdir -p /tmp/g4
sh tools/test-one.sh "$T" >/tmp/g4/warm.txt 2>&1; tail -2 /tmp/g4/warm.txt
load=
for i in 1 2 3 4; do (while :; do :; done) & load="$load $!"; done
for r in 1 2 3 4 5 6 7 8 9 10; do
  jobs=
  for j in 1 2 3 4; do
    (uv run pytest -q -p no:cacheprovider --basetemp=/tmp/g4/t-$r-$j "$T" >/tmp/g4/$r-$j.txt 2>&1; echo "run $r-$j rc=$?" >>/tmp/g4/rc.txt) & jobs="$jobs $!"
  done
  for p in $jobs; do wait $p; done
done
for p in $load; do kill $p; done
echo "green $(grep -c 'rc=0' /tmp/g4/rc.txt) red $(grep -vc 'rc=0' /tmp/g4/rc.txt)"
cp /tmp/g4/power.txt /tmp/g4/rc.txt "$OUT"/; cat /tmp/g4/power.txt
grep -h '^E  ' /tmp/g4/*-*.txt | sort | uniq -c
