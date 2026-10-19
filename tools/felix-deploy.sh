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
# waits until /ws says hello from that very commit (hello.build); the
# products on felix must hash like the ones sent. Every change worth feeling
# on the live machine is merged to main and deployed with this.
# One deploy at a time (lockf here, and on felix around checkout, unpack and
# restart: one ssh). The products are unpacked to a staging directory and
# swapped in, so a file the new build no longer makes does not linger.
# Exit 2 (nothing touched) when ref is not HEAD or the tree is dirty: the
# products are the working tree's, so they would not belong to ref.
# --allow-mismatch deploys anyway.
set -eu
(set -o pipefail) 2>/dev/null && set -o pipefail  # a failed tar is a failure
main() {
  self=$(cd "$(dirname "$0")" && pwd)/$(basename "$0")
  allow=0
  if [ "${1:-}" = --allow-mismatch ]; then allow=1; shift; fi
  cd "$(dirname "$self")/.."
  if [ -z "${SP2_DEPLOY_LOCKED:-}" ]; then
    export SP2_DEPLOY_LOCKED=1
    if [ "$allow" -eq 1 ]; then exec lockf -k -t 1800 /tmp/sp2-deploy.lock sh "$self" --allow-mismatch "$@"; fi
    exec lockf -k -t 1800 /tmp/sp2-deploy.lock sh "$self" "$@"
  fi
  ref=$(git rev-parse --verify "${1:-main}^{commit}")
  felix=chenliangyu@100.118.39.104
  repo=project/stewart-platform-2-0
  live=deploy/sp2-live
  label=com.stewart2.twin
  addr=100.118.39.104:8730
  ssh_() { ssh -o BatchMode=yes -o ConnectTimeout=10 -o ServerAliveInterval=30 -o ServerAliveCountMax=6 "$felix" "$@"; }
  q() { printf "'%s'" "$(printf '%s' "$1" | sed "s/'/'\\\\''/g")"; }  # one shell word, quotes and all
  bad=
  [ "$ref" = "$(git rev-parse HEAD)" ] || bad="$ref is not HEAD: the build products are HEAD's"
  git diff --quiet HEAD -- || bad="uncommitted changes are not deployed"
  if [ -n "$bad" ]; then
    if [ "$allow" -eq 1 ]; then
      echo "felix-deploy: $bad (--allow-mismatch)" >&2
    else
      echo "felix-deploy: $bad; nothing deployed (--allow-mismatch to go on)" >&2
      exit 2
    fi
  fi
  [ -d web/assets ] && [ -d cad/out ] || { echo "felix-deploy: no web/assets or cad/out here (npm run assets)" >&2; exit 2; }
  # The products' identity: every file's content hash, by path (mtimes differ across the copy).
  stamp='find web/assets cad/out -type f | LC_ALL=C sort | xargs shasum | shasum | cut -c1-40'
  want=$(sh -c "$stamp")

  # Checkout, unpack (stdin: the tar), swap, restart: one ssh, under felix's own lock.
  remote="set -e; export PATH=\$HOME/.local/bin:/opt/homebrew/bin:\$PATH; cd ~/$repo
    GIT_SSH_COMMAND='ssh -o BatchMode=yes -o ConnectTimeout=10' git fetch -q --prune oscar '+refs/heads/*:refs/deploy/*' </dev/null
    [ -d ~/$live ] || { mkdir -p ~/deploy; git worktree add -q --detach ~/$live $ref; }
    cd ~/$live && git checkout -q --detach $ref && uv sync -q --locked </dev/null
    stage=\$HOME/deploy/.sp2-stage; rm -rf \$stage; mkdir -p \$stage
    tar -C \$stage -xf -
    for d in web/assets cad/out; do
      [ -d \$stage/\$d ] || { echo \"felix-deploy: the tar has no \$d\" >&2; exit 1; }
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
    fi
    cd ~/$live && $stamp"
  have=$(tar -cf - web/assets cad/out | ssh_ "lockf -k -t 900 /tmp/sp2-deploy.lock sh -c $(q "$remote")")
  [ "$have" = "$want" ] || { echo "felix-deploy: the products on felix hash $have, sent $want" >&2; exit 1; }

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
}
main "$@"
exit
