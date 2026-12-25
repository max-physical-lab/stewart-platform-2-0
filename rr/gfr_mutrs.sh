#!/bin/sh
# Reader's mutants of the daemon's half (frames.rs, decode.rs), its own tests (throwaway).
F=rtcore/crates/sp2-daemon/src/rt_loop/frames.rs; D=rtcore/crates/sp2-core/src/wire/decode.rs
try() {
  cp "$2" /tmp/keep; [ -z "$3" ] || sed -i "$3" "$2"
  if [ -n "$3" ] && cmp -s "$2" /tmp/keep; then echo "$1: NOT APPLIED"; return; fi
  cargo test -q --manifest-path rtcore/Cargo.toml -p "$4" $5 > /tmp/out 2>&1; echo "$1: rc $? | $(grep "^test .*FAILED\|^    .*::\|error\[" /tmp/out | head -4 | tr '\n' ';' | cut -c1-300) [$(date +%T)]"
  cat /tmp/keep > "$2"
}
date +%T
try clean $F "" sp2-daemon --lib
try no-flag $F 's/0x80 | (m \& 0x3F)/(m \& 0x3F)/' sp2-daemon --lib
try old-board-means-nobody $F 's/\.map_or(0, |m| 0x80/.map_or(0x80, |m| 0x80/' sp2-daemon --lib
try decode-ignores-pings $D 's/let back_mask = if flags \& ST_PINGS != 0/let back_mask = if flags \& ST_PINGS != 0 || true/' sp2-core "--test safety_and_wire_edges"
