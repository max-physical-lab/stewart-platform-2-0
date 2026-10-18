#!/bin/sh
# sh tools/felix-deploy.sh [ref]: deploy a commit (default main) to felix's
# always-on twin host, launchd com.stewart2.twin (tools/felix/): the page is
# http://100.118.39.104:8730/control.html from any machine on the tailnet.
# The commit is fetched from this laptop over ssh (felix's remote `oscar`,
# refs/deploy/*), checked out in felix's deploy worktree ~/deploy/sp2-live
# with its own venv (uv sync), next to a copy of this checkout's build
# products (web/assets, cad/out); then the service is (re)installed and
# restarted, and this waits until the page answers. Every change worth
# feeling on the live machine is merged to main and deployed with this.
set -eu
(set -o pipefail) 2>/dev/null && set -o pipefail  # a failed tar is a failure
cd "$(dirname "$0")/.."
ref=$(git rev-parse --verify "${1:-main}^{commit}")
felix=chenliangyu@100.118.39.104
repo=project/stewart-platform-2-0
live=deploy/sp2-live
label=com.stewart2.twin
url=http://100.118.39.104:8730/control.html
ssh_() { ssh -o BatchMode=yes -o ConnectTimeout=10 "$felix" "$@"; }
git diff --quiet HEAD -- web/ host/ balance/ space/ twin/ 2>/dev/null || \
  echo "felix-deploy: uncommitted changes are not deployed" >&2

ssh_ "set -e; export PATH=\$HOME/.local/bin:/opt/homebrew/bin:\$PATH; cd ~/$repo
  git fetch -q oscar '+refs/heads/*:refs/deploy/*'
  [ -d ~/$live ] || { mkdir -p ~/deploy; git worktree add -q --detach ~/$live $ref; }
  cd ~/$live && git checkout -q --detach $ref && uv sync -q --frozen"
tar -cf - web/assets cad/out | ssh_ "tar -C ~/$live -xf -"
ssh_ "set -e; p=~/Library/LaunchAgents/$label.plist
  cmp -s ~/$live/tools/felix/$label.plist \$p || { launchctl bootout gui/\$(id -u)/$label 2>/dev/null || true;
    cp ~/$live/tools/felix/$label.plist \$p; launchctl bootstrap gui/\$(id -u) \$p; }
  launchctl kickstart -k gui/\$(id -u)/$label"
i=0
until curl -fsS -o /dev/null --max-time 2 "$url"; do
  i=$((i + 1)); [ $i -lt 180 ] || { echo "felix-deploy: $url not answering; see felix ~/Library/Logs/stewart2-twin.err.log" >&2; exit 1; }
  sleep 1
done
echo "felix-deploy: $(git rev-parse --short "$ref") live at $url"
