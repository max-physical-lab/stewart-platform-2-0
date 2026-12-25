E=rtcore/crates/sp2-core/src/engine
t() {
  cp $E/$2 /tmp/keep.rs; sed -i "$3" $E/$2
  if cmp -s /tmp/keep.rs $E/$2; then echo "$1 NOT PLANTED"; return; fi
  sh tools/rust-test.sh -p sp2-core --lib > /tmp/out.txt 2>&1; rc=$?
  echo "$1 rc=$rc $(grep -E '^test .*FAILED|^error|premise:|deg/s, cranks' /tmp/out.txt | head -5 | tr '\n' ';')"
  cat /tmp/keep.rs > $E/$2
}
t clean tube.rs '$a // clean'
t a_g_plan crank_check.rs '499s/A_G/A_G * 1.1/'
t a_g_kept crank_check.rs '503s/A_G/A_G * 1.1/'
sh tools/test-one.sh tests/test_g474c_scenarios.py -k estop --force-regen 2>&1 | tail -3; git diff --stat; mkdir -p "$OUT"; cp tests/goldens/linux-x86_64-openblas/test_g474c_scenarios.estop_*.json "$OUT"/; for f in 5 9; do echo "FILE $f"; cat tests/goldens/linux-x86_64-openblas/test_g474c_scenarios.estop_$f.json; done
