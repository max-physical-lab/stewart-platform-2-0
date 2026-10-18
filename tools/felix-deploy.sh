#!/bin/sh
# sh tools/felix-deploy.sh [ref]: deploy a commit (default main) to felix's
# always-on twin host, launchd com.stewart2.twin (tools/felix/): the page is
# http://100.118.39.104:8730/control.html from any machine on the tailnet.
# The commit is fetched from this laptop over ssh (felix's remote `oscar`,
# refs/deploy/*), checked out in felix's deploy worktree ~/deploy/sp2-live
# with its own venv (uv sync --locked), next to a copy of this checkout's
# build products (web/assets, cad/out: HEAD's, so deploy HEAD); the service
# is loaded if it is not (or its plist changed), else restarted, and this
# waits until /ws says hello from that very commit (hello.build). Every
# change worth feeling on the live machine is merged to main and deployed
# with this.
set -eu
(set -o pipefail) 2>/dev/null && set -o pipefail  # a failed tar is a failure
cd "$(dirname "$0")/.."
ref=$(git rev-parse --verify "${1:-main}^{commit}")
felix=chenliangyu@100.118.39.104
repo=project/stewart-platform-2-0
live=deploy/sp2-live
label=com.stewart2.twin
addr=100.118.39.104:8730
ssh_() { ssh -o BatchMode=yes -o ConnectTimeout=10 "$felix" "$@"; }
[ "$ref" = "$(git rev-parse HEAD)" ] || echo "felix-deploy: $ref is not HEAD: the build products are HEAD's" >&2
git diff --quiet HEAD -- || echo "felix-deploy: uncommitted changes are not deployed" >&2

ssh_ "set -e; export PATH=\$HOME/.local/bin:/opt/homebrew/bin:\$PATH; cd ~/$repo
  GIT_SSH_COMMAND='ssh -o BatchMode=yes -o ConnectTimeout=10' git fetch -q --prune oscar '+refs/heads/*:refs/deploy/*'
  [ -d ~/$live ] || { mkdir -p ~/deploy; git worktree add -q --detach ~/$live $ref; }
  cd ~/$live && git checkout -q --detach $ref && uv sync -q --locked"
tar -cf - web/assets cad/out | ssh_ "tar -C ~/$live -xf -"
ssh_ "set -e; d=gui/\$(id -u); p=~/Library/LaunchAgents/$label.plist; new=~/$live/tools/felix/$label.plist
  if launchctl print \$d/$label >/dev/null 2>&1 && cmp -s \$new \$p; then
    launchctl kickstart -k \$d/$label
  else
    launchctl bootout \$d/$label 2>/dev/null || true
    i=0; while launchctl print \$d/$label >/dev/null 2>&1 && [ \$i -lt 30 ]; do sleep 1; i=\$((i + 1)); done
    cp \$new \$p && launchctl bootstrap \$d \$p
  fi"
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
echo "felix-deploy: $(git rev-parse --short "$ref") live at http://$addr/control.html"
