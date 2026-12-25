# the C part: sh c.sh K N [pick]; OUT: a folder; never on the user's own Mac
case $(hostname) in MacBook-Air-7*|MacBook-Air-43*) echo "nothing is built on this Mac"; exit 75 ;; esac
. review-scripts/trs/tools.sh
OUT=${OUT:-design/out/trs-c}; mkdir -p "$OUT"
uv run --no-project --with tree-sitter --with tree-sitter-c python review-scripts/trs/ckill.py "$OUT" review-scripts/trs/cdrop.json "$@" 2>&1 | tee "$OUT/say.txt" | cut -c1-900
