#!/bin/bash
# deploy/backup.sh: ~/sp2-state -> the cold drive, daily (com.stewart2.backup, launched through uv: it holds the Full Disk Access a
# launchd /bin/bash lacks for a removable volume; ~/butler/docs/cold-drive-access.md). Three jobs:
#   1. the mirror: rsync -rt (local to local: macOS's openrsync copies locally, it cannot push to a host) of everything but run/
#      (owner files, sockets) and *.part, to "$SP2_BACKUP_DEST" (/Volumes/TOSHIBA EXT/sp2-state); MANIFEST.sha256 in the state dir
#      is brought up to date first (files changed since the last one are hashed again; gone ones dropped) and goes with it;
#   2. logs over 100 MB (logs/*.log) are copied to .1 (.1 -> .2 -> .3) and truncated (launchd holds them open with O_APPEND);
#   3. old deploys: ~/deploy/sp2-* that no ~/deploy/<svc> symlink points at, beyond the newest 3, are removed (git worktree remove).
# A missing cold drive is exit 3 (nothing is written); every run appends one line to deploy.log's sibling backup.log.
set -u
state=${SP2_STATE_DIR:-$HOME/sp2-state}
dest=${SP2_BACKUP_DEST:-/Volumes/TOSHIBA EXT/sp2-state}
deploys=${SP2_DEPLOY_DIR:-$HOME/deploy}
here=$(cd "$(dirname "$0")" && pwd)
. "$here/../tools/plat.sh"
t0=$(date +%s)
note() { printf '{"utc":"%s","step":"%s","msg":"%s","elapsed_s":%d}\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$1" "$2" $(( $(date +%s) - t0 )) >> "$state/backup.log"; echo "backup: $1: $2"; }

[ -d "$state" ] || { echo "backup: no $state" >&2; exit 2; }
[ -d "$(dirname "$dest")" ] || { note skipped "$(dirname "$dest") is not mounted"; exit 3; }

# 2. logs
for f in "$state"/logs/*.log; do
  [ -e "$f" ] || continue
  if [ "$(plat_size "$f")" -gt $((${SP2_BACKUP_LOG_MAX_MB:-100} * 1048576)) ]; then
    [ ! -e "$f.2" ] || mv -f "$f.2" "$f.3"
    [ ! -e "$f.1" ] || mv -f "$f.1" "$f.2"
    cp -p "$f" "$f.1" && : > "$f" && note rotated "${f#"$state"/}"
  fi
done

# 1. the manifest, then the mirror
man="$state/MANIFEST.sha256"
new="$man.part"
(
  cd "$state" || exit 1
  if [ -e MANIFEST.sha256 ]; then
    find . -type f ! -path './run/*' ! -name '*.part' ! -name MANIFEST.sha256 -newer MANIFEST.sha256 -print | sed 's|^\./||' > "$new.changed"
  else
    find . -type f ! -path './run/*' ! -name '*.part' ! -name MANIFEST.sha256 -print | sed 's|^\./||' > "$new.changed"
  fi
  { [ ! -e MANIFEST.sha256 ] || cat MANIFEST.sha256; } | while IFS= read -r line; do
    p=${line#*  }
    [ -f "$p" ] && ! grep -qxF "$p" "$new.changed" && printf '%s\n' "$line"
  done > "$new"
  while IFS= read -r p; do plat_sha256 "$p"; done < "$new.changed" >> "$new"
  sort -k2 "$new" > "$new.sorted" && mv -f "$new.sorted" MANIFEST.sha256
  n=$(wc -l < "$new.changed" | tr -d ' ')
  rm -f "$new" "$new.changed"
  echo "$n"
) > "$state/run/backup.hashed" || { note failed "the manifest"; exit 1; }
note manifest "$(cat "$state/run/backup.hashed") file(s) hashed"
mkdir -p "$dest" || { note failed "cannot create $dest"; exit 1; }
if rsync -rt ${SP2_BACKUP_RSYNC_OPTS:-} --exclude 'run/' --exclude '*.part' "$state/" "$dest/"; then
  note mirrored "$state -> $dest"
else
  note failed "rsync exited $?"
  exit 1
fi

# 3. old deploys
if [ -d "$deploys" ]; then
  live=$(for l in "$deploys"/*; do [ -L "$l" ] && readlink "$l" | sed 's|.*/||'; done)
  ls -dt "$deploys"/sp2-* 2>/dev/null | while IFS= read -r d; do
    name=${d##*/}
    [ "$name" != sp2-live ] || continue  # com.stewart2.twin's rollback (removed by hand once sim has run 7 days: 00-R28)
    printf '%s\n' "$live" | grep -qxF "$name" && continue
    echo "$d"
  done | tail -n +4 | while IFS= read -r d; do
    repo=$(git -C "$d" rev-parse --path-format=absolute --git-common-dir 2>/dev/null)
    if [ -n "$repo" ] && git -C "$repo" worktree remove --force "$d"; then note pruned "${d##*/}"; else note failed "could not remove $d"; fi
  done
fi
note done ok
