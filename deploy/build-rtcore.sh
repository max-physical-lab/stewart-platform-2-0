#!/bin/sh
# deploy/build-rtcore.sh [--ship] [--hash] [--bin]: build and cache the release `sp2-daemon` binary
# keyed by the git tree hash of `rtcore/` + `rust-toolchain.toml`.
# With `--ship`, copies the cached arm64 binary to felix (`~/.cache/sp2-rtcore/`), so felix
# does not need a Rust toolchain installed to run `SP2_RTCORE=1`.
# `--hash` prints that key; `--bin` prints where the cached binary for it lives (no build, no dirty check, no existence check).
# This script is the one place the key and the cache layout are computed: host/rtclient/env.py and deploy/hooks/env.sh
# ask it for `--bin`.
set -eu
here=$(cd "$(dirname "$0")" && pwd -P)
root=$(dirname "$here")
ship=0
hash_only=0
bin_only=0
for arg in "$@"; do
  case "$arg" in
    --ship) ship=1 ;;
    --hash) hash_only=1 ;;
    --bin) bin_only=1 ;;
    *) echo "usage: sh deploy/build-rtcore.sh [--ship] [--hash] [--bin]" >&2; exit 64 ;;
  esac
done

rt_tree=$(git -C "$root" rev-parse --verify -q HEAD:rtcore) || { echo "build-rtcore: cannot resolve HEAD:rtcore" >&2; exit 1; }
tc_blob=$(git -C "$root" rev-parse --verify -q HEAD:rust-toolchain.toml) || { echo "build-rtcore: cannot resolve HEAD:rust-toolchain.toml" >&2; exit 1; }
if command -v shasum >/dev/null 2>&1; then
  key=$(printf '%s\n%s\n' "$rt_tree" "$tc_blob" | shasum -a 256 | cut -c1-12)
else
  key=$(printf '%s\n%s\n' "$rt_tree" "$tc_blob" | sha256sum | cut -c1-12)
fi
if [ "$hash_only" = 1 ]; then
  printf '%s\n' "$key"
  exit 0
fi

cache_dir=${SP2_RTCORE_CACHE:-$HOME/.cache/sp2-rtcore}
bin=$cache_dir/sp2-daemon-$key
if [ "$bin_only" = 1 ]; then
  printf '%s\n' "$bin"
  exit 0
fi

dirty=$(git -C "$root" status --porcelain -- rtcore rust-toolchain.toml)
if [ -n "$dirty" ]; then
  echo "build-rtcore: refusing to cache dirty rtcore/ working tree under HEAD key $key; commit first" >&2
  exit 2
fi

mkdir -p "$cache_dir"
if [ ! -x "$bin" ]; then
  PATH="$HOME/.cargo/bin:$PATH"
  command -v cargo >/dev/null 2>&1 || { echo "build-rtcore: cargo not found on this machine" >&2; exit 1; }
  cargo build --release --locked --manifest-path "$root/rtcore/Cargo.toml" -p sp2-daemon
  tmp=$bin.tmp.$$
  trap 'rm -f "$tmp"' EXIT INT TERM
  cp "$root/rtcore/target/release/sp2-daemon" "$tmp"
  chmod 755 "$tmp"
  mv -f "$tmp" "$bin"
  trap - EXIT INT TERM
fi
echo "build-rtcore: ready $bin" >&2

if [ "$ship" = 1 ]; then
  if [ "$(uname -s)" != "Darwin" ] || [ "$(uname -m)" != "arm64" ]; then
    echo "build-rtcore: --ship requires Darwin/arm64 host (got $(uname -s)/$(uname -m))" >&2
    exit 2
  fi
  . "$root/tools/plat.sh" || exit 78
  ops_need || exit 78
  host=$(ops_get .hosts.felix.ssh)
  [ -n "$host" ] || { echo "build-rtcore: missing .hosts.felix.ssh in deploy/ops.json" >&2; exit 1; }
  if [ "$(plat_machine)" = "felix" ]; then
    echo "build-rtcore: already on felix ($bin)" >&2
    exit 0
  fi
  if command -v shasum >/dev/null 2>&1; then
    want_sha=$(shasum -a 256 "$bin" | awk '{print $1}')
  else
    want_sha=$(sha256sum "$bin" | awk '{print $1}')
  fi
  [ -n "$want_sha" ] || { echo "build-rtcore: failed to hash $bin" >&2; exit 1; }
  ssh -o BatchMode=yes "$host" "mkdir -p ~/.cache/sp2-rtcore && tmp=~/.cache/sp2-rtcore/sp2-daemon-$key.tmp.\$\$ && trap 'rm -f \"\$tmp\"' EXIT INT TERM && cat > \"\$tmp\" && got_sha=\$(shasum -a 256 \"\$tmp\" | awk '{print \$1}') && [ \"\$got_sha\" = \"$want_sha\" ] && chmod 755 \"\$tmp\" && mv -f \"\$tmp\" ~/.cache/sp2-rtcore/sp2-daemon-$key && trap - EXIT INT TERM" < "$bin"
  echo "build-rtcore: shipped sp2-daemon-$key to $host (sha256=$want_sha)" >&2
fi
