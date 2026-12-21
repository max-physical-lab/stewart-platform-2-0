#!/bin/sh
# A Rust step (lint's gate: rtcore/ cargo fmt, clippy; deploy/build-rtcore.sh's daemon build) needs cargo (#1283). A node without
# it fails here, with the fix, rather than skipping the step and passing. Run from the repo root.
# Optional $1: what cannot run without cargo (the failure line's first sentence); the default names lint's Rust gate.
# Exit 0: cargo is installed; 1: it is not.
if command -v cargo >/dev/null 2>&1 || [ -x "$HOME/.cargo/bin/cargo" ]; then
  exit 0
fi
channel=$(sed -n 's/^channel = "\(.*\)"/\1/p' rust-toolchain.toml)
echo "${1:-lint: rtcore/ changed and cargo is not installed on this node, so the Rust gate (fmt, clippy) cannot run}. A skipped Rust check is not a pass (#1283)." >&2
echo "fix: install rustup (https://rustup.rs), then: rustup toolchain install $channel --profile minimal -c rustfmt -c clippy" >&2
exit 1
