# sourced: PATH with cargo-mutants and cargo-nextest, taken once per machine
export SP2_NO_JOBDESK='cloud session: no jobdesk' PATH="$HOME/.cargo/bin:$PATH" CARGO_TERM_COLOR=never CARGO_INCREMENTAL=1 CARGO_PROFILE_DEV_DEBUG=0 CARGO_PROFILE_TEST_DEBUG=0
T=$HOME/.cargo/bin; mkdir -p "$T"
[ -z "$NXV" ] || command -v cargo-mutants >/dev/null || curl -LsSf https://github.com/sourcefrog/cargo-mutants/releases/download/v27.1.0/cargo-mutants-x86_64-unknown-linux-gnu.tar.gz | tar xz -C "$T"
[ -z "$NXV" ] || [ -x "$T/cargo-mutants" ] || find "$T" -name cargo-mutants -type f -exec mv {} "$T/cargo-mutants" \;
[ -z "$NXV" ] || command -v cargo-nextest >/dev/null || curl -LsSf "https://github.com/nextest-rs/nextest/releases/download/cargo-nextest-$NXV/cargo-nextest-$NXV-x86_64-unknown-linux-gnu.tar.gz" | tar xz -C "$T"
