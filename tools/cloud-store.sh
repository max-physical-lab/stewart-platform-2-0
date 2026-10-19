#cloud-store
# The box's content-addressed file store for the build products (web/assets, cad/out). Run on the box as
#   sh -c "$(cat cloud-store.sh)" store <verb> <id> [<ah>]       (tools/cloud-ship.sh; stdin = the verb's data)
# so a verb can read its data on stdin (a script piped to `sh -s` could not). Layout under $HOME/assets:
#   objects/<sha256>     one file a distinct content (hardlink source; pruned when no asset set links it, > 1 day)
#   man.<id>             the caller's manifest, "<sha256>  <path>" a line (path relative to the checkout)
#   <ah>                 an asset set: hardlinks into objects/ at the manifest's paths
# Verbs:
#   need <id>        stdin: the manifest. Prints "#zstd" when the box has zstd, then the shas objects/ lacks, one a line.
#   put <id> <ah> <z>  stdin: a tar of files (their manifest paths), compressed by z = zstd | gzip | none. Verified by sha256, moved into objects/, then build.
#   build <id> <ah>  assemble assets/<ah> from objects/ by the manifest (rename into place when whole).
#   clean <id> <ah>  remove what an interrupted put left.
#   prune <id>       a restarted box: keep the 3 newest asset sets, drop the objects no set links any more.
# Hardlinks: a job's `cp -a assets/<ah>/. jobs/<id>/` copies content, so jobs never write into the store.
cd "$HOME" || exit 1
verb=$1 id=$2 ah=${3:-}
mkdir -p assets/objects
man=assets/man.$id
sha() { if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1"; else shasum -a 256 "$1"; fi | cut -d' ' -f1; }
build() {
  new=assets/$ah.new.$id
  rm -rf "$new"; mkdir -p "$new"
  while IFS= read -r line; do
    p=${line#*  }
    case $p in */*) mkdir -p "$new/${p%/*}" ;; esac
    ln "assets/objects/${line%% *}" "$new/$p" || { echo "cloud-store: object ${line%% *} for $p is missing" >&2; rm -rf "$new"; return 1; }
  done < "$man"
  if [ -d "assets/$ah" ]; then rm -rf "$new"; else mv "$new" "assets/$ah"; fi  # (two ships of one hash are serialised by the caller)
  find assets/objects -type f -links 1 -mmin +1440 -delete 2>/dev/null
  rm -f "$man"
}
case $verb in
  need)
    cat > "$man"
    ! command -v zstd >/dev/null 2>&1 || echo "#zstd"
    while IFS= read -r line; do s=${line%% *}; [ -e "assets/objects/$s" ] || echo "$s"; done < "$man" | sort -u ;;
  put)
    up=assets/up.$id
    rm -rf "$up"; mkdir -p "$up"
    case ${4:-none} in zstd) zstd -dc ;; gzip) gzip -dc ;; *) cat ;; esac | tar -C "$up" -xf - || { rm -rf "$up"; exit 1; }
    while IFS= read -r line; do
      s=${line%% *} p=${line#*  }
      [ ! -e "assets/objects/$s" ] || continue
      [ -f "$up/$p" ] || continue
      [ "$(sha "$up/$p")" = "$s" ] || { echo "cloud-store: $p arrived damaged" >&2; rm -rf "$up"; exit 1; }
      mv "$up/$p" "assets/objects/$s"
    done < "$man"
    rm -rf "$up"
    build ;;
  build) build ;;
  prune)
    ls -dt assets/????????????????  2>/dev/null | grep -E "^assets/[0-9a-f]{16}$" | tail -n +4 | xargs rm -rf
    find assets/objects -type f -links 1 -delete 2>/dev/null; rm -rf assets/up.* assets/*.new.* ;;
  clean) rm -rf "assets/up.$id" "assets/$ah.new.$id" "$man" ;;
esac
