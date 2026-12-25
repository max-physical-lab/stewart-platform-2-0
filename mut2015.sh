E=rtcore/crates/sp2-core/src/engine
t() { # NAME FILE SED
  cp $E/$2 /tmp/keep.rs; sed -i "$3" $E/$2
  if cmp -s /tmp/keep.rs $E/$2; then echo "$1 NOT PLANTED"; return; fi
  sh tools/rust-test.sh -p sp2-core --lib > /tmp/out.txt 2>&1; rc=$?
  echo "$1 rc=$rc $(grep -E '^test .*FAILED|^error' /tmp/out.txt | head -4 | tr '\n' ';')"
  cat /tmp/keep.rs > $E/$2
}
t clean tube.rs '$a // clean'
t turn_dir tube.rs '358s,c\[i\] / dist,c[i] * dist,'
t turn_share tube.rs '51s/= 1.0/= 1.1/'
t trav_abs modes.rs '677s/dir\[i\].abs()/dir[i]/'
t trav_abs2 modes.rs '676s/dir\[i\].abs()/dir[i]/'
t trav_two modes.rs '685s/2.0 \* a/2.2 * a/'
t dt_min modes.rs '398s/lo.min(dt)/lo.max(dt)/'
t a_g_plan crank_check.rs '499s/A_G/A_G * 1.1/'
t a_g_kept crank_check.rs '503s/A_G/A_G * 1.1/'
t limited crank_check.rs '338s/+= 1/+= 2/'
t work_max crank_check.rs '383s/\.max(/.min(/'
