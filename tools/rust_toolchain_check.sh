#!/bin/sh
# lint's Rust gate (rtcore/: cargo fmt, clippy) needs cargo (#1283). A node without it fails here, with the fix, rather than skipping
# the gate and passing. Run from the repo root. Exit 0: cargo is installed; 1: it is not.
if command -v cargo >/dev/null 2>&1 || [ -x "$HOME/.cargo/bin/cargo" ]; then
  exit 0
fi
channel=$(sed -n 's/^channel = "\(.*\)"/\1/p' rust-toolchain.toml)
echo "lint: rtcore/ changed and cargo is not installed on this node, so the Rust gate (fmt, clippy) cannot run. A skipped gate is not a pass (#1283)." >&2
echo "fix: sh deploy/node-bootstrap.sh (in the jobdesk checkout: installs rustup and the rust-toolchain.toml pin), or: rustup toolchain install $channel --profile minimal -c rustfmt -c clippy" >&2
exit 1
