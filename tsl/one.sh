#!/bin/sh
# one.sh OUT "SET SET" SPACES TRIM
set -eu
O=$1; T=$(mktemp -d)
echo $2 | tr " " "\n" | xargs -P4 -I{} uv run python tsl/gen.py "$T/in" {}
ls "$T/in" | wc -l
TSL_IN="$T/in" TSL_OUT="$O/r.jsonl" TSL_SPACES=$3 TSL_TRIM=$4 cargo test -q --release --locked --manifest-path rtcore/Cargo.toml -p sp2-core --test zz_tsl
uv run python tsl/table.py "$O/r.jsonl" | tee "$O/table"
