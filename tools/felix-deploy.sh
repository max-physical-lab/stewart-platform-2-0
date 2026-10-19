#!/bin/sh
# sh tools/felix-deploy.sh [--allow-mismatch] [ref]: deploy a commit (default
# main) to felix's always-on twin host, launchd com.stewart2.twin
# (tools/felix/): the page is http://100.118.39.104:8730/control.html from any
# machine on the tailnet.
# The commit is fetched from this laptop over ssh (felix's remote `oscar`,
# refs/deploy/*), checked out in felix's deploy worktree ~/deploy/sp2-live
# with its own venv (uv sync --locked), next to a copy of this checkout's
# build products (web/assets, cad/out: HEAD's, so deploy HEAD); the service
# is loaded if it is not (or its plist changed), else restarted, and this
# waits until /ws says hello from that very commit (hello.build). Every change
# worth feeling on the live machine is merged to main and deployed with this.
# One deploy at a time (lockf here, and on felix around checkout, unpack and
# restart: one ssh). Only the products are staged: unpacked beside the
# worktree, hashed (every file's content, by path: that they arrived intact —
# not where they were built), and swapped in only if the hash is the one sent,
# so a file the new build no longer makes does not linger and a bad copy never
# reaches the service. The checkout and the venv change in place (git checkout,
# uv sync) while the old service still runs, up to the restart.
# Exit 2 (nothing touched, before it waits for any lock) when ref is not HEAD
# or something the products and the server are made of is uncommitted
# (`paths` below; docs and tests do not count): the products are the working
# tree's, so they would not belong to ref. --allow-mismatch deploys anyway.
set -eu
(set -o pipefail) 2>/dev/null && set -o pipefail  # a failed tar is a failure
main() {
  self=$(cd "$(dirname "$0")" && pwd)/$(basename "$0")
  usage="usage: sh tools/felix-deploy.sh [--allow-mismatch] [ref]"
  allow=0 want_ref=
  for a in "$@"; do
    case $a in
      --allow-mismatch) allow=1 ;;
      -*) echo "$usage" >&2; exit 2 ;;
      *) [ -z "$want_ref" ] || { echo "$usage" >&2; exit 2; }; want_ref=$a ;;
    esac
  done
  cd "$(dirname "$self")/.."
  ref=$(git rev-parse --verify "${want_ref:-main}^{commit}")
  paths='host balance space twin mech web cad pyproject.toml uv.lock package.json tools/felix'
  bad=
  [ "$ref" = "$(git rev-parse HEAD)" ] || bad="$ref is not HEAD: the build products are HEAD's"
  git diff --quiet HEAD -- $paths || bad="${bad:+$bad; }uncommitted changes under $paths"
  if [ -n "$bad" ]; then
    if [ "$allow" -eq 1 ]; then
      [ -n "${SP2_DEPLOY_LOCKED:-}" ] || echo "felix-deploy: $bad (--allow-mismatch)" >&2  # once, not again behind the lock
    else
      echo "felix-deploy: $bad; nothing deployed (--allow-mismatch to go on)" >&2
      exit 2
    fi
  fi
  [ -d web/assets ] && [ -d cad/out ] || { echo "felix-deploy: no web/assets or cad/out here (npm run assets)" >&2; exit 2; }
  if [ -z "${SP2_DEPLOY_LOCKED:-}" ]; then
    export SP2_DEPLOY_LOCKED=1
    set -- "$ref"; [ "$allow" -eq 0 ] || set -- --allow-mismatch "$ref"
    exec lockf -k -t 1800 /tmp/sp2-deploy.lock sh "$self" "$@"  # the checks above run again once the lock is ours
  fi
  felix=chenliangyu@100.118.39.104
  repo=project/stewart-platform-2-0
  live=deploy/sp2-live
  label=com.stewart2.twin
  addr=100.118.39.104:8730
  ssh_() { ssh -o BatchMode=yes -o ConnectTimeout=10 -o ServerAliveInterval=30 -o ServerAliveCountMax=6 "$felix" "$@"; }
  q() { printf "'%s'" "$(printf '%s' "$1" | sed "s/'/'\\\\''/g")"; }  # one shell word, quotes and all
  # The products' identity: every file's content hash, by path (mtimes differ across the copy).
  stamp='find web/assets cad/out -type f | LC_ALL=C sort | xargs shasum | shasum | cut -c1-40'
  want=$(sh -c "$stamp")

  # Checkout, unpack (stdin: the tar), verify, swap, restart: one ssh, under felix's own lock.
  remote="set -e; export PATH=\$HOME/.local/bin:/opt/homebrew/bin:\$PATH; cd ~/$repo
    GIT_SSH_COMMAND='ssh -o BatchMode=yes -o ConnectTimeout=10' git fetch -q --prune oscar '+refs/heads/*:refs/deploy/*' </dev/null
    [ -d ~/$live ] || { mkdir -p ~/deploy; git worktree add -q --detach ~/$live $ref; }
    cd ~/$live && git checkout -q --detach $ref && uv sync -q --locked </dev/null
    stage=\$HOME/deploy/.sp2-stage; rm -rf \$stage; mkdir -p \$stage
    tar -C \$stage -xf -
    for d in web/assets cad/out; do
      [ -d \$stage/\$d ] || { echo \"felix-deploy: the tar has no \$d\" >&2; rm -rf \$stage; exit 1; }
    done
    have=\$(cd \$stage && $stamp)
    [ \"\$have\" = $want ] || { echo \"felix-deploy: the products on felix hash \$have, sent $want; nothing swapped\" >&2; rm -rf \$stage; exit 1; }
    for d in web/assets cad/out; do
      mkdir -p ~/$live/\$(dirname \$d); rm -rf ~/$live/\$d.old
      [ ! -e ~/$live/\$d ] || mv ~/$live/\$d ~/$live/\$d.old
      mv \$stage/\$d ~/$live/\$d; rm -rf ~/$live/\$d.old
    done
    rm -rf \$stage
    d=gui/\$(id -u); p=~/Library/LaunchAgents/$label.plist; new=~/$live/tools/felix/$label.plist
    if launchctl print \$d/$label >/dev/null 2>&1 && cmp -s \$new \$p; then
      launchctl kickstart -k \$d/$label
    else
      launchctl bootout \$d/$label 2>/dev/null || true
      i=0; while launchctl print \$d/$label >/dev/null 2>&1 && [ \$i -lt 30 ]; do sleep 1; i=\$((i + 1)); done
      cp \$new \$p && launchctl bootstrap \$d \$p
    fi"
  tar -cf - web/assets cad/out | ssh_ "lockf -k -t 900 /tmp/sp2-deploy.lock sh -c $(q "$remote")"

  ssh_ "cd ~/$live && exec ~/.local/bin/uv run --locked python - $addr $ref" <<'PY'
import asyncio, json, sys, time
import aiohttp
addr, ref = sys.argv[1:]
async def hello():
    async with aiohttp.ClientSession() as s, s.ws_connect(f"http://{addr}/ws") as ws:
        while True:
            m = json.loads((await ws.receive(timeout=120)).data)
            if m["type"] == "hello":
                return m.get("build")
deadline = time.time() + 300
while True:
    try:
        build = asyncio.run(hello())
        if build == ref:
            break
        why = f"serving {build}"
    except Exception as e:
        why = repr(e)
    if time.time() > deadline:
        sys.exit(f"felix-deploy: {addr} never said hello from {ref[:7]} ({why}); see ~/Library/Logs/stewart2-twin.err.log")
    time.sleep(2)
PY
  echo "felix-deploy: $(git rev-parse --short "$ref") live at http://$addr/control.html (products $want)"
  exit 0  # the shell never reads on past main in a file that may have been rewritten meanwhile
}
main "$@"
exit
