#!/bin/sh
# deploy.ship.pack_cmd (hwc/ops/sh/deploy-ship.sh), run in the commit's tree on the deploying machine ($SHIP_REPO the checkout, $SHIP_HOST, $SHIP_SHA):
# adds what git does not hold, so the host builds nothing. web/assets and cad/out: the checkout's, else the public release `products`, refused when not
# fresh for this commit. bin/sp2-daemon and its stamp: built for the host's target (deploy/ops.json hosts.<name>.target; none: this machine's own).
set -eu
tree=$PWD
target=$(jq -r --arg h "$SHIP_HOST" '.hosts[$h].target // empty' deploy/ops.json)
src=${SP2_PACK_DIR:-$HOME/.cache/sp2-pack}  # one worktree, kept, so a pack is warm
unset VIRTUAL_ENV UV_PROJECT_ENVIRONMENT
[ -e "$src/.git" ] || git -C "$SHIP_REPO" worktree add -q --detach "$src" "$SHIP_SHA"
git -C "$src" checkout -q --detach "$SHIP_SHA"
cd "$src"
uv sync --frozen -q
for d in web/assets cad/out; do
  mkdir -p "$d"
  [ ! -d "$SHIP_REPO/$d" ] || cp -R "$SHIP_REPO/$d/." "$d/"
done
sh tools/products-fetch.sh >&2
set -- ${target:+--target "$target"}
sh deploy/build-rtcore.sh "$@"
bin=$(sh deploy/build-rtcore.sh "$@" --bin)
mkdir -p "$tree/bin" "$tree/web" "$tree/cad"
cp -R web/assets "$tree/web/"
cp -R cad/out "$tree/cad/"
cp "$bin" "$tree/bin/sp2-daemon"
cp "$bin.stamp" "$tree/bin/sp2-daemon.stamp"
