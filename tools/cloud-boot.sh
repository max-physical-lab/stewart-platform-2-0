#!/bin/sh
# Piped over ssh by tools/cloud-run.sh into a stock Ubuntu 24.04 arm64 box
# (`ssh box sh -s`): what the sim stack needs and the image does not have.
# Idempotent; a baked image (tools/cloud-run.sh header) carries the marker and
# skips it. NODE_VERSION comes from the caller (its own `node -v`).
#   apt: a C toolchain (numba/llvmlite and sdist fallbacks), git, and the GL/X
#   runtime libraries OCP (build123d's OpenCASCADE wheel) links.
#   /usr/local: node (nodejs.org tarball; apt's is 18) and uv.
#   uv installs Python 3.13 itself (the system one is 3.12).
set -eu
[ ! -e /var/lib/sp2-boot-done ] || { echo "boot: image already prepared"; exit 0; }
t0=$(date +%s)
SUDO=${SUDO-sudo}
$SUDO env DEBIAN_FRONTEND=noninteractive apt-get update -qq
$SUDO env DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends build-essential git curl ca-certificates xz-utils zstd \
  libgl1 libglu1-mesa libegl1 libxrender1 libxext6 libx11-6 >/dev/null
curl -fsSL "https://nodejs.org/dist/${NODE_VERSION:?}/node-${NODE_VERSION}-linux-arm64.tar.xz" \
  | $SUDO tar -xJ -C /usr/local --strip-components=1 --exclude='*.md' --exclude=LICENSE
curl -fsSL https://astral.sh/uv/install.sh | $SUDO env UV_INSTALL_DIR=/usr/local/bin UV_NO_MODIFY_PATH=1 sh >/dev/null
uv python install 3.13 >/dev/null
node --version; uv --version; uv python find 3.13
$SUDO touch /var/lib/sp2-boot-done
echo "boot: done in $(($(date +%s) - t0)) s"
