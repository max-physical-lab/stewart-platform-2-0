# deploy.live_cmd (hwc deploy.sh runs it in the staged checkout once the new version answers): leaves the camd launcher the deployed code
# expects. ~/sp2-state/camd.command is rewritten from deploy/camd.command when they differ (#548: nothing wrote it, so a deploy kept the
# launcher it was given). The file is replaced whole (a temp file, then mv), so a loop that reads it sees the old file or the new one.
# A running Terminal loop keeps the copy of its loop it started with: when the file changed, this says the loop must restart.
here=$(cd "$(dirname "$0")/../.." && pwd) || exit 1
src=$here/deploy/camd.command
dst=$HOME/sp2-state/camd.command
[ -r "$src" ] || { echo "launcher: no $src" >&2; exit 1; }
mkdir -p "$(dirname "$dst")" || { echo "launcher: cannot create $(dirname "$dst")" >&2; exit 1; }
[ -f "$dst" ] && cmp -s "$src" "$dst" && exit 0
was=missing
[ -f "$dst" ] && was=different
cp "$src" "$dst.new" && chmod 755 "$dst.new" && mv -f "$dst.new" "$dst" || { echo "launcher: cannot write $dst" >&2; exit 1; }
echo "launcher: $dst was $was; rewritten from deploy/camd.command"
echo "launcher: camd's Terminal loop must restart to run it: close the camd window (its loop and camd), then: open $dst"
