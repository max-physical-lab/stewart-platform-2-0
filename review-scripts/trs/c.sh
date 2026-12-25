# the C part: sh c.sh K N [pick]; OUT: a folder; never on the user's own Mac
[ "$(uname)" = Linux ] || { echo "cloud or rented Linux machines only: nothing on the Macs"; exit 75; }
. review-scripts/trs/tools.sh
OUT=${OUT:-design/out/trs-c}; mkdir -p "$OUT"
uv run --no-project --with tree-sitter --with tree-sitter-c python -u review-scripts/trs/ckill.py "$OUT" review-scripts/trs/cdrop.json "$@" 2>&1 | tee "$OUT/say.txt"
