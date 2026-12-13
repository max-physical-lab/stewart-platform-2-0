#!/bin/bash
# jobdesk linux [-o path …] <command …>   (= sh tools/linux-run.sh, declared in .jobdesk.toml, placed on felix): a command in a Linux
# aarch64 container (OrbStack on felix) on the committed tree, with the `-o` paths copied out. The one way to record or check what only a
# Linux run can say while the hosted runners are off (GitHub flag 2026-12-03: no workflow dispatches): a per-platform golden
# (tests/goldens/linux-aarch64-openblas), a test that only fails on Linux.
#   jobdesk linux -o tests/goldens/linux-aarch64-openblas uv run --frozen pytest -q tests/test_g474c_scenarios.py -k out_of_turn --force-regen
#   jobdesk linux uv run --frozen pytest -q tests/test_g474c_scenarios.py
# The tree is the one jobdesk ships (the pushed HEAD, or a snapshot of a dirty tree on oscar), copied into the container without .git, the
# cad/out (a Mac's meshes, not read by what runs here) and any .venv; web/assets goes in as it stands (the checkout's built products, which the
# jobdesk placement keeps fresh; a scenario reads its small rig and servo files, not platform output). `uv sync --frozen` runs first (a non-root user, the uv cache
# and the Pythons kept in ~/.cache/sp2-linux on felix, with the copy of the tree and its venv, so only the first run downloads). The outputs land under
# ~/sp2-state/linux-run/<short sha>/<path> on felix and are listed on stdout: `xcp felix:<that path> <checkout>/<path>` brings them back.
# The image is built once from the Dockerfile below (ubuntu:24.04 + gcc for the firmware core's C library, gawk and rsync, uv pinned to the
# repo's version); delete it (`docker rmi sp2-linux`) to rebuild. The one credential in the container is GH_TOKEN (felix's, from the environment or
# ~/.secrets/gh-token.env), passed by name never in argv and read only by a git credential helper for github.com: `hwc` is a git dependency of the
# org's private repo hw-console, which `uv sync` clones.
set -eu
docker=${DOCKER:-$HOME/.orbstack/bin/docker}
[ -x "$docker" ] || docker=$(command -v docker) || { echo "linux-run: no docker (OrbStack) here: this runs on felix (jobdesk linux)" >&2; exit 69; }
[ "$(uname -s)" = Darwin ] || { echo "linux-run: run it on felix through jobdesk (jobdesk linux …)" >&2; exit 69; }
here=$(cd "$(dirname "$0")/.." && pwd)
outs=()
while [ "${1:-}" = -o ]; do
  [ $# -ge 2 ] || { echo "usage: jobdesk linux [-o path …] <command …>" >&2; exit 2; }
  outs+=("$2")
  shift 2
done
[ $# -gt 0 ] || { echo "usage: jobdesk linux [-o path …] <command …>" >&2; exit 2; }
sha=$(git -C "$here" rev-parse --short=10 HEAD 2>/dev/null || echo tree)
dest=$HOME/sp2-state/linux-run/$sha
cache=$HOME/.cache/sp2-linux
mkdir -p "$dest" "$cache/uv" "$cache/python" "$cache/home"
uvver=$(sed -n 's/^required-version *= *"[=>]*\([0-9.]*\)".*/\1/p' "$here/pyproject.toml" | head -1)
uvver=${uvver:-0.8.23}

if ! "$docker" image inspect sp2-linux >/dev/null 2>&1; then
  echo "linux-run: building the image sp2-linux (once)" >&2
  "$docker" build -q -t sp2-linux - <<EOF >&2
FROM ghcr.io/astral-sh/uv:$uvver AS uv
FROM ubuntu:24.04
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends build-essential git curl ca-certificates gawk rsync \
    && rm -rf /var/lib/apt/lists/*
COPY --from=uv /uv /uvx /usr/local/bin/
EOF
fi

# the container's own script: copy the tree in, sync, run, copy the outputs out (it runs as the caller's uid, never root)
inner='set -eu
mkdir -p /cache/work && cd /cache/work
rsync -a --delete --exclude=.venv-linux --exclude=.git --exclude=.venv --exclude=cad/out --exclude=node_modules --exclude=__pycache__ /src/ /cache/work/
export UV_PROJECT_ENVIRONMENT=/cache/work/.venv-linux
uv sync --frozen -q
rc=0
"$@" || rc=$?
for p in $OUTS; do
  [ -e "$p" ] && { mkdir -p "/out/$(dirname "$p")"; rsync -a "$p" "/out/$(dirname "$p")/"; }
done
exit $rc'

[ -n "${GH_TOKEN:-}" ] || { [ ! -r "$HOME/.secrets/gh-token.env" ] || . "$HOME/.secrets/gh-token.env"; }
export GH_TOKEN="${GH_TOKEN:-}"
export GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=credential.https://github.com.helper
export GIT_CONFIG_VALUE_0='!f() { echo username=x-access-token; echo "password=$GH_TOKEN"; }; f'
rc=0
"$docker" run --rm -e GH_TOKEN -e GIT_CONFIG_COUNT -e GIT_CONFIG_KEY_0 -e GIT_CONFIG_VALUE_0 --user "$(id -u):$(id -g)" \
  -e HOME=/cache/home -e UV_CACHE_DIR=/cache/uv -e UV_PYTHON_INSTALL_DIR=/cache/python -e "OUTS=${outs[*]:-}" \
  -v "$here":/src:ro -v "$cache":/cache -v "$dest":/out sp2-linux \
  bash -c "$inner" linux-run "$@" || rc=$?
for p in "${outs[@]:-}"; do
  [ -n "$p" ] && [ -e "$dest/$p" ] && echo "linux-run: out felix:$dest/$p"
done
exit $rc
