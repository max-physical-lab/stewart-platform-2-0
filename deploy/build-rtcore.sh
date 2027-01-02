#!/bin/sh
# deploy/build-rtcore.sh [--ship] [--hash] [--bin] [--key-of FILE] [--target ARCH-unknown-linux-gnu]: build and cache the release `sp2-daemon` binary
# keyed by the machine it is built for (`SP2_BUILD_MACHINE`, a directory of firmware/g474/machines/; "stewart" when unset), the git tree hash of
# `rtcore/`, the hwc pin (the player's library) and the content hash of each file in deploy/rtcore-inputs.txt (the files outside rtcore/ that the build reads). The Stewart builds in
# rtcore/target, every other machine in rtcore/target/<machine>.
# With `--target`, cross-compiles for a Linux host (aarch64 or x86_64; deploy/pack.sh takes it from the host table) with zig as the linker (cargo-zigbuild and ziglang, pinned below, fetched by uvx), against
# glibc 2.36 (Bookworm; newer releases run it). The key then names the target and both tools too.
# With `--ship`, copies the cached arm64 binary to felix (`~/.cache/sp2-rtcore/`), so felix
# does not need a Rust toolchain installed to run the daemon (#1303: the only runner).
# `--hash` prints that key; `--bin` prints where the cached binary for it lives (no build, no dirty check, no existence check).
# Every binary this script writes is stamped beside it ("<key> <sha256 of the binary>"): the local build (`rtcore/target/release/sp2-daemon.stamp`),
# the cache write (`sp2-daemon-<key>.stamp`) and the copy `--ship` sends to felix (`sp2-daemon-<key>.stamp` there). `--key-of FILE` prints the key
# the stamp beside FILE names when it names FILE's own bytes, else nothing: the one check for every source. A cached binary no stamp vouches for
# is built again (a cache written before the stamp existed has no proof of its bytes).
# A shipped release has no git and builds nothing: `--hash` and `--bin` answer from the bin/sp2-daemon its pack put there (deploy/pack.sh).
# This script is the one place the key, the cache layout and the stamp are computed: host/rtclient/env.py and deploy/hooks/env.sh
# ask it for `--bin`, and host/rtclient/env.py for `--hash` and `--key-of`.
set -eu
here=$(cd "$(dirname "$0")" && pwd -P)
root=$(dirname "$here")
usage="usage: sh deploy/build-rtcore.sh [--ship] [--hash] [--bin] [--key-of FILE] [--target aarch64-unknown-linux-gnu|x86_64-unknown-linux-gnu]"
zigbuild=0.25.1
zig=0.17.1
glibc=2.36
triple=
ship=0
hash_only=0
bin_only=0
key_of=
while [ $# -gt 0 ]; do
  case "$1" in
    --ship) ship=1 ;;
    --hash) hash_only=1 ;;
    --bin) bin_only=1 ;;
    --target)
      case ${2:-} in aarch64-unknown-linux-gnu | x86_64-unknown-linux-gnu) ;; *) echo "$usage" >&2; exit 64 ;; esac
      triple=$2
      shift ;;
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

# the key the stamp beside FILE names, when the stamp names FILE's own bytes; nothing otherwise (a binary built by hand has none)
stamped_key() {
  if [ -f "$1" ] && [ -f "$1.stamp" ]; then
    stamp_key=$(awk 'NR == 1 { print $1 }' "$1.stamp")
    stamp_sha=$(awk 'NR == 1 { print $2 }' "$1.stamp")
    if [ -n "$stamp_key" ] && [ -n "$stamp_sha" ] && [ "$stamp_sha" = "$(sha256_of "$1")" ]; then
      printf '%s\n' "$stamp_key"
    fi
  fi
}

if [ -n "$key_of" ]; then
  stamped_key "$key_of"
  exit 0
fi

if [ ! -e "$root/.git" ] && [ -f "$root/bin/sp2-daemon.stamp" ]; then  # a shipped release
  sh "$root/tools/core-link.sh" || exit 1  # the emulator compiles from the installed hwc core, linked on the host
  if [ "$hash_only" = 1 ]; then awk 'NR == 1 { print $1 }' "$root/bin/sp2-daemon.stamp"; else printf '%s\n' "$root/bin/sp2-daemon"; fi
  exit 0
fi

rt_tree=$(git -C "$root" rev-parse --verify -q HEAD:rtcore) || { echo "build-rtcore: cannot resolve HEAD:rtcore" >&2; exit 1; }
# the build's other inputs, one path a line (comments and blank lines skipped): their committed blobs are part of the key, their working copies part of the dirty check
inputs=$(grep -v -e '^#' -e '^$' "$here/rtcore-inputs.txt") || { echo "build-rtcore: cannot read deploy/rtcore-inputs.txt" >&2; exit 1; }
SP2_BUILD_MACHINE=${SP2_BUILD_MACHINE:-stewart}
export SP2_BUILD_MACHINE
export RTCORE_MACHINE="$SP2_BUILD_MACHINE"  # what the player's library reads (.cargo/config.toml says stewart)
git -C "$root" rev-parse --verify -q "HEAD:firmware/g474/machines/$SP2_BUILD_MACHINE/machine.h" >/dev/null || { echo "build-rtcore: SP2_BUILD_MACHINE=$SP2_BUILD_MACHINE has no firmware/g474/machines/$SP2_BUILD_MACHINE/machine.h" >&2; exit 64; }
target=${SP2_CARGO_TARGET:-$root/rtcore/target}  # a deploy's is shared between releases, so it stays warm
if [ "$SP2_BUILD_MACHINE" != stewart ]; then
  target=$target/$SP2_BUILD_MACHINE
  inputs="$inputs firmware/g474/machines/$SP2_BUILD_MACHINE/machine.h"  # the list names the Stewart's
fi
key_text=$(printf '%s\n%s' "$SP2_BUILD_MACHINE" "$rt_tree")
# the player's library comes with the installed hwc, outside git: its files' contents are the key's part, so a pin that leaves them alone
# rebuilds nothing
if [ -f "$root/tools/core-link.sh" ]; then
  sh "$root/tools/core-link.sh" || exit 1
  lib=$(cd "$root/rtcore/hwc/" && files=$(find . -type f ! -path './target/*' | LC_ALL=C sort) && printf '%s\n' "$files" &&
    printf '%s\n' "$files" | xargs git hash-object) || lib=
  [ -n "$lib" ] || { echo "build-rtcore: no player library in rtcore/hwc" >&2; exit 1; }
  key_text=$(printf '%s\n%s' "$key_text" "$lib")
fi
committed=
for input in $inputs; do
  case $input in
  firmware/g474/core/*) # the installed hwc core, outside git: its content is the key's part
    blob=$(git -C "$root" hash-object "$root/$input") || { echo "build-rtcore: cannot read $input" >&2; exit 1; } ;;
  *)
    blob=$(git -C "$root" rev-parse --verify -q "HEAD:$input") || { echo "build-rtcore: cannot resolve HEAD:$input" >&2; exit 1; }
    committed="$committed $input" ;;
  esac
  key_text=$(printf '%s\n%s' "$key_text" "$blob")
done
[ -z "$triple" ] || key_text=$(printf '%s\n%s' "$key_text" "$triple glibc $glibc cargo-zigbuild $zigbuild ziglang $zig")
if command -v shasum >/dev/null 2>&1; then
  key=$(printf '%s\n' "$key_text" | shasum -a 256 | cut -c1-12)
else
  key=$(printf '%s\n' "$key_text" | sha256sum | cut -c1-12)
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

dirty=$(git -C "$root" status --porcelain -- rtcore $committed)
if [ -n "$dirty" ]; then
  echo "build-rtcore: refusing to cache dirty rtcore/ working tree under HEAD key $key; commit first" >&2
  exit 2
fi

mkdir -p "$cache_dir"
if [ ! -x "$bin" ] || [ "$(stamped_key "$bin")" != "$key" ]; then
  PATH="$HOME/.cargo/bin:$PATH"
  # no cargo: fail with the rustup fix (tools/rust_toolchain_check.sh, #1283), the one wording every Rust step fails with
  (cd "$root" && sh tools/rust_toolchain_check.sh "build-rtcore: cargo is not installed on this node, so sp2-daemon cannot be built") || exit 1
  if [ -z "$triple" ]; then
    (cd "$root" && CARGO_TARGET_DIR=$target cargo build --release --locked --manifest-path rtcore/Cargo.toml -p sp2-daemon) || exit 1  # cargo reads .cargo/config.toml from where it runs
    built=$target/release/sp2-daemon
  else
    (cd "$root/rtcore" && rustup target add "$triple") || exit 1
    (cd "$root/rtcore" && CARGO_TARGET_DIR=$target uvx --from "cargo-zigbuild==$zigbuild" --with "ziglang==$zig" \
      cargo-zigbuild zigbuild --release --locked -p sp2-daemon --target "$triple.$glibc") || exit 1
    built=$target/$triple/release/sp2-daemon
  fi
  tmp=$bin.tmp.$$
  trap 'rm -f "$tmp"' EXIT INT TERM
  cp "$built" "$tmp"
  chmod 755 "$tmp"
  mv -f "$tmp" "$bin"
  trap - EXIT INT TERM
  # each stamp names the key its binary answers to and the bytes it is for, written just after the binary; `--key-of` reads it back
  built_sha=$(sha256_of "$built")
  [ -n "$built_sha" ] || { echo "build-rtcore: failed to hash $built" >&2; exit 1; }
  printf '%s %s\n' "$key" "$built_sha" > "$built.stamp"
  printf '%s %s\n' "$key" "$built_sha" > "$bin.stamp"
fi
echo "build-rtcore: ready $bin" >&2

if [ "$ship" = 1 ]; then
  [ -z "$triple" ] || { echo "build-rtcore: --ship sends the binary of a Mac; --target builds a Linux host's" >&2; exit 64; }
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
  ssh -o BatchMode=yes "$host" "mkdir -p ~/.cache/sp2-rtcore && tmp=~/.cache/sp2-rtcore/sp2-daemon-$key.tmp.\$\$ && trap 'rm -f \"\$tmp\"' EXIT INT TERM && cat > \"\$tmp\" && got_sha=\$(shasum -a 256 \"\$tmp\" | awk '{print \$1}') && [ \"\$got_sha\" = \"$want_sha\" ] && chmod 755 \"\$tmp\" && mv -f \"\$tmp\" ~/.cache/sp2-rtcore/sp2-daemon-$key && printf '%s %s\\n' \"$key\" \"$want_sha\" > ~/.cache/sp2-rtcore/sp2-daemon-$key.stamp && trap - EXIT INT TERM" < "$bin"
  echo "build-rtcore: shipped sp2-daemon-$key to $host (sha256=$want_sha)" >&2
fi
