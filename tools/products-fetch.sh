#!/bin/sh
# sh tools/products-fetch.sh [--repair] (#166): the built products (web/assets, cad/out) from the newest archive on the public GitHub release
# `products`, which .github/workflows/products.yml publishes from felix main only when they are judged fresh for their commit. Plain HTTPS,
# no login: gh when present (it may be unauthenticated), else curl. The release's LATEST names the archive; its sha256 must match; the
# archive may hold only web/assets and cad/out. The copy is unpacked into a staging dir and judged there (source.assetsfresh, against this
# checkout's inputs), and placed only when it is fresh. A local web/assets that is fresh already is left alone, with no download.
# A copy the judge refuses may lack only the tables another machine measured for these inputs: those are taken from the branch cloud/made
# (tools/products_made.py) into the staged copy, which is judged again. With --repair, a copy that is still stale but that the judge says a
# repair makes fresh (`source.assetsfresh --repairable`: minutes, never a build) is placed, its tables are measured here and shared, and it stays only
# when the judge then accepts it: else what was here comes back.
# Exit: 0 placed and fresh, or already fresh; 1 nothing placed (the reason on stderr); 2 not run from a checkout, or a usage error.
# --commit: print the commit the published archive was made for (the sha its name carries: products.yml judged it fresh there) and exit,
# reading LATEST alone; nothing is judged, downloaded or placed. Exit 0 printed; 1 no LATEST, or it names no commit (on stderr). A sweep
# tests that commit when the archive is not fresh for its own (.github/workflows/tests.yml, #1851).
# The caller judges the result again (tools/bootstrap.sh). Test hooks: SP2_PRODUCTS_BASE=<URL or file:// directory> replaces the release's
# URL (and gh is not used); SP2_PRODUCTS_JUDGE=<command> replaces the judge, which is called with the directory to judge.
set -u
cd "$(dirname "$0")/.." || exit 2
repo=max-physical-lab/stewart-platform-2-0
base=${SP2_PRODUCTS_BASE:-https://github.com/$repo/releases/download/products}
mode=place repair=
case ${1:-} in
--commit) mode=commit ;;
--repair) repair=1 ;;
"") ;;
*) echo "usage: sh tools/products-fetch.sh [--commit | --repair]" >&2; exit 2 ;;
esac

judge() {  # judge <dir>: 0 fresh; the judge's reasons on stderr
  if [ -n "${SP2_PRODUCTS_JUDGE:-}" ]; then $SP2_PRODUCTS_JUDGE "$1"; else uv run python -m source.assetsfresh "$1" >/dev/null; fi
}
sha256_of() {  # sha256_of <file>: the hex digest alone (macOS has shasum; most Linux has sha256sum)
  if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | cut -d' ' -f1; else shasum -a 256 "$1" | cut -d' ' -f1; fi
}

if [ "$mode" = place ] && judge "$PWD/web/assets" 2>/dev/null; then
  echo "products-fetch: built products are fresh here: nothing fetched"
  exit 0
fi

mkdir -p design/out || exit 1
stage=$(mktemp -d design/out/.products-fetch.XXXXXX) || exit 1
trap 'rm -rf "$stage"' EXIT

# get <asset>: the release's <asset> into $stage; status 0 when it is there
get() {
  if [ -z "${SP2_PRODUCTS_BASE:-}" ] && command -v gh >/dev/null 2>&1 &&
    gh release download products -R "$repo" -p "$1" -D "$stage" --clobber >/dev/null 2>&1; then
    return 0
  fi
  curl -fsSL -o "$stage/$1" "$base/$1" 2>/dev/null
}

get LATEST || { echo "products-fetch: no published products at $base (the release has no LATEST)" >&2; exit 1; }
name=$(head -n 1 "$stage/LATEST")
printf '%s\n' "$name" | grep -Eq '^products-[A-Za-z0-9._-]+\.tar\.gz$' || { echo "products-fetch: LATEST names no archive: '$name'" >&2; exit 1; }
if [ "$mode" = commit ]; then
  made=$(printf '%s\n' "$name" | sed -nE 's/^products-[0-9]{8}T[0-9]{6}Z-([0-9a-f]{40})\.tar\.gz$/\1/p')
  [ -n "$made" ] || { echo "products-fetch: LATEST's archive '$name' names no commit" >&2; exit 1; }
  echo "$made"
  exit 0
fi
get "$name" && get "$name.sha256" || { echo "products-fetch: $name or $name.sha256 did not download from $base" >&2; exit 1; }
want=$(cut -d' ' -f1 "$stage/$name.sha256")
have=$(sha256_of "$stage/$name")
[ -n "$want" ] && [ "$have" = "$want" ] || { echo "products-fetch: $name has sha256 $have, its .sha256 says '$want': not placed" >&2; exit 1; }

tar -tzf "$stage/$name" >"$stage/list" 2>/dev/null || { echo "products-fetch: $name is not a gzip tar: not placed" >&2; exit 1; }
if grep -Ev '^(web/assets|cad/out)(/|$)' "$stage/list" | grep -q . || grep -q '\.\.' "$stage/list"; then
  echo "products-fetch: $name holds a path outside web/assets and cad/out: not placed" >&2
  exit 1
fi
mkdir "$stage/unpack" && tar -xzf "$stage/$name" -C "$stage/unpack" || { echo "products-fetch: $name did not unpack: not placed" >&2; exit 1; }
[ -d "$stage/unpack/web/assets" ] || { echo "products-fetch: $name holds no web/assets: not placed" >&2; exit 1; }
staged=$stage/unpack/web/assets
unfinished=
if ! judge "$staged" 2>/dev/null; then
  uv run python -m tools.products_made take "$staged"
  if ! judge "$staged"; then
    if [ -z "$repair" ] || ! uv run python -m source.assetsfresh --repairable "$staged" >/dev/null 2>&1; then
      echo "products-fetch: $name is not fresh for this checkout (the reasons above): not placed" >&2
      exit 1
    fi
    unfinished=1
  fi
fi

# back: what was here before returns (a placed copy the judge did not come to accept, a move that failed, an interrupted repair)
back() {
  for d in web/assets cad/out; do
    [ ! -e "$stage/placed/$d" ] || rm -rf "$d"
    [ ! -d "$stage/was/$d" ] || mv "$stage/was/$d" "$d"
  done
}
trap 'back; rm -rf "$stage"' EXIT
trap 'exit 1' HUP INT TERM
for d in web/assets cad/out; do  # a local cad/out stays when the archive has none
  [ -d "$stage/unpack/$d" ] || continue
  mkdir -p "${d%/*}" "$stage/was/${d%/*}"
  { [ ! -e "$d" ] || mv "$d" "$stage/was/$d"; } && mkdir -p "$stage/placed/$d" && mv "$stage/unpack/$d" "$d" || { echo "products-fetch: could not place $d" >&2; exit 1; }
done
if [ -n "$unfinished" ]; then
  echo "products-fetch: measuring the stale tables here (about 3 min on 4 cores); the next machine with these inputs takes them"
  uv run python -m tools.products_made remake || true
  judge "$PWD/web/assets" || { echo "products-fetch: still not fresh after the repair (the reasons above): not placed" >&2; exit 1; }
fi
trap 'rm -rf "$stage"' EXIT
echo "products-fetch: placed $name from the published products (fresh for this checkout)"
