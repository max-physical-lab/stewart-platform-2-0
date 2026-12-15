#!/bin/sh
# deploy/build-rtcore.sh [--ship] [--hash]: build and cache the release `sp2-daemon` binary
# keyed by the git tree hash of `rtcore/` + `rust-toolchain.toml`.
# With `--ship`, copies the cached arm64 binary to felix (`~/.cache/sp2-rtcore/`), so felix
# does not need a Rust toolchain installed to run `SP2_RTCORE=1`.
set -eu
here=$(cd "$(dirname "$0")" && pwd -P)
root=$(dirname "$here")
ship=0
hash_only=0
for arg in "$@"; do
  case "$arg" in
    --ship) ship=1 ;;
    --hash) hash_only=1 ;;
    *) echo "usage: sh deploy/build-rtcore.sh [--ship] [--hash]" >&2; exit 64 ;;
  esac
done

key=$(git -C "$root" rev-parse HEAD:rtcore HEAD:rust-toolchain.toml 2>/dev/null | shasum -a 256 | cut -c1-12)
[ -n "$key" ] || { echo "build-rtcore: could not hash rtcore/" >&2; exit 1; }
if [ "$hash_only" = 1 ]; then
  printf '%s\n' "$key"
  exit 0
fi

cache_dir=${SP2_RTCORE_CACHE:-$HOME/.cache/sp2-rtcore}
bin=$cache_dir/sp2-daemon-$key
mkdir -p "$cache_dir"
if [ ! -x "$bin" ]; then
  PATH="$HOME/.cargo/bin:$PATH"
  command -v cargo >/dev/null 2>&1 || { echo "build-rtcore: cargo not found on this machine" >&2; exit 1; }
  cargo build --release --locked --manifest-path "$root/rtcore/Cargo.toml" -p sp2-daemon
  tmp=$bin.tmp.$$
  cp "$root/rtcore/target/release/sp2-daemon" "$tmp"
  chmod 755 "$tmp"
  mv -f "$tmp" "$bin"
fi
echo "build-rtcore: ready $bin" >&2

if [ "$ship" = 1 ]; then
  . "$root/tools/plat.sh" || exit 78
  host=$(ops_get .hosts.felix.ssh)
  ssh -o BatchMode=yes "$host" "mkdir -p ~/.cache/sp2-rtcore"
  scp -q -o BatchMode=yes "$bin" "$host:~/.cache/sp2-rtcore/sp2-daemon-$key.tmp.$$"
  ssh -o BatchMode=yes "$host" "chmod 755 ~/.cache/sp2-rtcore/sp2-daemon-$key.tmp.$$ && mv -f ~/.cache/sp2-rtcore/sp2-daemon-$key.tmp.$$ ~/.cache/sp2-rtcore/sp2-daemon-$key"
  echo "build-rtcore: shipped sp2-daemon-$key to $host" >&2
fi
