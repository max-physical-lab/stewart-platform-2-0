#!/bin/sh
# deploy/build-rtcore.sh [--ship] [--hash] [--bin] [--key-of FILE]: build and cache the release `sp2-daemon` binary
# keyed by the git tree hash of `rtcore/` + `rust-toolchain.toml`.
# With `--ship`, copies the cached arm64 binary to felix (`~/.cache/sp2-rtcore/`), so felix
# does not need a Rust toolchain installed to run `SP2_RTCORE=1`.
# `--hash` prints that key; `--bin` prints where the cached binary for it lives (no build, no dirty check, no existence check).
# A build also stamps the local build it made, `rtcore/target/release/sp2-daemon.stamp` ("<key> <sha256 of the binary>"), so the
# local build can say which key it answers to; `--key-of FILE` prints that key when the stamp names FILE's own bytes, else nothing.
# This script is the one place the key, the cache layout and the stamp are computed: host/rtclient/env.py and deploy/hooks/env.sh
# ask it for `--bin`, and host/rtclient/env.py for `--hash` and `--key-of`.
set -eu
here=$(cd "$(dirname "$0")" && pwd -P)
root=$(dirname "$here")
usage="usage: sh deploy/build-rtcore.sh [--ship] [--hash] [--bin] [--key-of FILE]"
ship=0
hash_only=0
bin_only=0
key_of=
while [ $# -gt 0 ]; do
  case "$1" in
    --ship) ship=1 ;;
    --hash) hash_only=1 ;;
    --bin) bin_only=1 ;;
    --key-of)
      [ $# -ge 2 ] && [ -n "$2" ] || { echo "$usage" >&2; exit 64; }
      key_of=$2
      shift ;;
    *) echo "$usage" >&2; exit 64 ;;
  esac
  shift
done

# the sha256 hex digest of FILE: shasum on macOS, sha256sum elsewhere
sha256_of() {
  if command -v shasum >/dev/null 2>&1; then shasum -a 256 "$1" | awk '{print $1}'; else sha256sum "$1" | awk '{print $1}'; fi
}

if [ -n "$key_of" ]; then
  # the key the stamp beside FILE names, when the stamp names FILE's own bytes; nothing otherwise (a binary built by hand has none)
  if [ -f "$key_of" ] && [ -f "$key_of.stamp" ]; then
    stamp_key=$(awk 'NR == 1 { print $1 }' "$key_of.stamp")
    stamp_sha=$(awk 'NR == 1 { print $2 }' "$key_of.stamp")
    if [ -n "$stamp_key" ] && [ -n "$stamp_sha" ] && [ "$stamp_sha" = "$(sha256_of "$key_of")" ]; then
      printf '%s\n' "$stamp_key"
    fi
  fi
  exit 0
fi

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
  built=$root/rtcore/target/release/sp2-daemon
  tmp=$bin.tmp.$$
  trap 'rm -f "$tmp"' EXIT INT TERM
  cp "$built" "$tmp"
  chmod 755 "$tmp"
  mv -f "$tmp" "$bin"
  trap - EXIT INT TERM
  # the stamp names the key this local build answers to and the bytes it is for; `--key-of` reads it back
  built_sha=$(sha256_of "$built")
  [ -n "$built_sha" ] || { echo "build-rtcore: failed to hash $built" >&2; exit 1; }
  printf '%s %s\n' "$key" "$built_sha" > "$built.stamp"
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
  want_sha=$(sha256_of "$bin")
  [ -n "$want_sha" ] || { echo "build-rtcore: failed to hash $bin" >&2; exit 1; }
  ssh -o BatchMode=yes "$host" "mkdir -p ~/.cache/sp2-rtcore && tmp=~/.cache/sp2-rtcore/sp2-daemon-$key.tmp.\$\$ && trap 'rm -f \"\$tmp\"' EXIT INT TERM && cat > \"\$tmp\" && got_sha=\$(shasum -a 256 \"\$tmp\" | awk '{print \$1}') && [ \"\$got_sha\" = \"$want_sha\" ] && chmod 755 \"\$tmp\" && mv -f \"\$tmp\" ~/.cache/sp2-rtcore/sp2-daemon-$key && trap - EXIT INT TERM" < "$bin"
  echo "build-rtcore: shipped sp2-daemon-$key to $host (sha256=$want_sha)" >&2
fi
