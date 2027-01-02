#!/bin/sh
# rtcore's tests (cargo test), bounded (#1394): the jobdesk task rust-test (.jobdesk.toml). Run from the repo root; arguments go to cargo test.
# A run that stops making progress once sat 2 h 20 min at 0 % CPU and held the Mac (job 28887). Passing full runs take at most 167 s
# (258 runs, compile included); 1500 s leaves a cold build room. The limit sends KILL to the whole process group (GNU timeout without
# --foreground), so a test's sp2-daemon children end with it. KILL, not TERM: a TERM can be caught, and one daemon outlived a group TERM
# (job 34305, pid 54402; not reproduced in 8 runs, job 34313, cause not isolated). A KILL ended a child left in the group (job 34310).
# The daemon_e2e watchdog (TURN_BUDGET) names the stuck test first. No timeout here: fail with the fix, never run unbounded (CLAUDE.md rule 13).
set -eu
sh tools/rust_toolchain_check.sh
sh tools/core-link.sh
PATH="$(dirname "$(command -v cargo || echo "$HOME/.cargo/bin/cargo")"):$PATH"
export PATH
command -v timeout >/dev/null || {
    echo "rust-test: no GNU timeout on this node, so the run would have no limit (#1394). fix: brew install coreutils (macOS) or apt install coreutils" >&2
    exit 127
}
# --verbose: a stopped run says so ("timeout: sending signal KILL to command 'cargo'"), rc 137.
timeout --verbose -s KILL 1500 cargo test --locked --manifest-path rtcore/Cargo.toml "$@"
# the gimbal's build of the same sources
export RTCORE_MACHINE=gimbal CARGO_TARGET_DIR=rtcore/target/gimbal
exec timeout --verbose -s KILL 1500 cargo test --locked --manifest-path rtcore/Cargo.toml "$@"
