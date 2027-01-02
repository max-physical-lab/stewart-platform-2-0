#!/bin/sh
# The Rust gate (rtcore/: cargo fmt --check, then clippy): one definition, run by lint (tools/lint.sh, its Rust stage: when rtcore/
# changed or --all) and by the jobdesk task rust-lint (.jobdesk.toml). Run from the repo root. It never skips: a node without cargo fails
# here with the fix (tools/rust_toolchain_check.sh, #1283). It puts the directory of the cargo it found first on PATH, so cargo's own
# subcommands (cargo-fmt, cargo-clippy) are that cargo's too (#1315: a bare `cargo` in a job found another one, "Unrecognized option: 'locked'").
set -eu
sh tools/rust_toolchain_check.sh
sh tools/core-link.sh
PATH="$(dirname "$(command -v cargo || echo "$HOME/.cargo/bin/cargo")"):$PATH"
export PATH
# (the machines' sources come in through build.rs, which cargo fmt does not follow: they are named)
cargo fmt --manifest-path rtcore/Cargo.toml --all -- --check rtcore/machines/*/*/mod.rs
cargo clippy --locked --manifest-path rtcore/Cargo.toml --all-targets -- -D warnings
# the other machine of the same sources (build.rs), in a target directory of its own
RTCORE_MACHINE=gimbal CARGO_TARGET_DIR=rtcore/target/gimbal cargo clippy --locked --manifest-path rtcore/Cargo.toml --all-targets -- -D warnings
