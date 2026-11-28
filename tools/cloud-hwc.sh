# Sourced by tools/cloud-ship.sh: the private hwc (max-physical-lab/hw-console) reaches the box the way the code does
# when GitHub cannot serve it, as a git bundle from this machine; no credential is added to the box. Each rev uv.lock
# pins goes once per rev and box (the box keeps them in ~/hwc.git, refs/heads/pin-<rev>); the job's `uv sync` reads it
# there through git's url.<file>.insteadOf (tools/cloud-job.sh `hwc_env`). A bundle is the whole history up to the rev
# (~400 kB), cached here by rev in $CLOUD_STATE/hwc/. Needs $top, $tmp, $box (ssh_).
HWC_URL=https://github.com/max-physical-lab/hw-console

# hwc_revs <lockfile|->: the hw-console revs a uv.lock pins, one a line, sorted, unique
hwc_revs() {
  { if [ "$1" = - ]; then cat; else cat "$1" 2>/dev/null; fi; } \
    | grep -oE 'max-physical-lab/hw-console\?rev=[0-9a-f]{40}' | sed 's/.*rev=//' | sort -u
}

# hwc_ref_revs <ref>: the revs the uv.lock of commit <ref> pins (the working tree's own: cloud_work_ref commits it)
hwc_ref_revs() { git -C "$top" show "$1:uv.lock" 2>/dev/null | hwc_revs -; }

# hwc_clone: the local hw-console checkout, a sibling of this repo's main checkout (worktrees share its common dir)
hwc_clone() {
  [ -z "${SP2_HWC_REPO:-}" ] || { echo "$SP2_HWC_REPO"; return; }
  local common
  common=$(cd "$top" && cd "$(git rev-parse --git-common-dir)" && pwd) || return 1
  echo "$(dirname "$(dirname "$common")")/hw-console"
}

# hwc_probe <rev…>: the shell the box runs in the ship's first ssh: NEED-HWC-<rev> for each rev its ~/hwc.git lacks
hwc_probe() {
  [ $# -gt 0 ] || return 0
  printf 'for r in %s; do git -C hwc.git cat-file -e $r^{commit} 2>/dev/null || echo NEED-HWC-$r; done;' "$*"
}

# hwc_bundle <rev>: prints the path of the cached bundle of <rev> (refs/heads/pin-<rev>), making it when missing.
# Made in a throwaway bare repo that borrows the clone's objects (alternates): the clone's refs are never touched.
hwc_bundle() {
  local rev=$1 dir clone t
  dir=${CLOUD_STATE:-$HOME/.cache/sp2-cloud}/hwc
  [ -s "$dir/$rev.bundle" ] && { echo "$dir/$rev.bundle"; return 0; }
  clone=$(hwc_clone) || return 1
  [ -d "$clone/.git" ] || [ -f "$clone/HEAD" ] || { echo "cloud-hwc: no hw-console checkout at $clone (SP2_HWC_REPO)" >&2; return 1; }
  git -C "$clone" cat-file -e "$rev^{commit}" 2>/dev/null || git -C "$clone" fetch -q origin >&2 \
    && git -C "$clone" cat-file -e "$rev^{commit}" 2>/dev/null \
    || { echo "cloud-hwc: hw-console $rev is not in $clone nor its origin" >&2; return 1; }
  t=$(mktemp -d "${tmp:-/tmp}/hwc.XXXXXX") || return 1
  git init -q --bare "$t/b.git" && (cd "$clone" && cd "$(git rev-parse --git-common-dir)" && pwd -P | sed 's|$|/objects|') > "$t/b.git/objects/info/alternates" \
    && git -C "$t/b.git" update-ref "refs/heads/pin-$rev" "$rev" \
    && git -C "$t/b.git" bundle create -q "$t/b.bundle" "refs/heads/pin-$rev" 2>/dev/null \
    && mkdir -p "$dir" && mv "$t/b.bundle" "$dir/$rev.bundle.$$" && mv "$dir/$rev.bundle.$$" "$dir/$rev.bundle" || { rm -rf "$t"; return 1; }
  rm -rf "$t"
  echo "$dir/$rev.bundle"
}

# hwc_ship <id> <rev…>: each rev's bundle to the box, fetched into ~/hwc.git (cloud-job.sh `hwcget`)
hwc_ship() {
  local id=$1 rev b; shift
  for rev in "$@"; do
    b=$(hwc_bundle "$rev") || return 1
    ssh_ "$box" 9>&- "cat > hwc-$id.bundle && sh job.sh hwcget $id $rev" < "$b" || { echo "cloud-hwc: the box could not take hw-console ${rev:0:9}" >&2; return 1; }
    echo "${tool:-cloud-hwc}: hw-console ${rev:0:9} sent as a bundle ($(du -h "$b" | cut -f1))" >&2
  done
}
