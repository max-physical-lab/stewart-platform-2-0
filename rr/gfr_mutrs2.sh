#!/bin/sh
# The two frames.rs mutants the daemon's unit tests let live: all of the daemon's tests, then the emulated hub on the mutated daemon.
export SP2_NO_JOBDESK='cloud session: no jobdesk'
F=rtcore/crates/sp2-daemon/src/rt_loop/frames.rs
git config user.email probe@example.invalid; git config user.name probe
sed -i 's/0x80 | (m \& 0x3F)/(m \& 0x3F)/' $F; git diff --stat | tail -1
cargo test -q --manifest-path rtcore/Cargo.toml -p sp2-daemon > /tmp/out 2>&1; echo "no-flag, all the daemon's tests: $? $(grep "FAILED" /tmp/out | head -3 | tr '\n' ';') $(date +%T)"
git commit -qam "mutant" ; npm run -s delivery > /tmp/dl 2>&1; echo "delivery $? $(date +%T)"
timeout 200 uv run python -m pytest -q -p no:cacheprovider -m 'not timing' tests/test_continuity_emu.py tests/test_reboot_limit_emu.py > $OUT/py.txt 2>&1; echo "no-flag, the emulated hub: $? $(grep "^FAILED\|passed\|failed" $OUT/py.txt | tr '\n' ' ' | cut -c1-300) $(date +%T)"
