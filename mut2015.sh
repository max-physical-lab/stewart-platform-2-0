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
