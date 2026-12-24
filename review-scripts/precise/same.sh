# the tree with nothing learnt against its base, whole runs bit for bit: sh same.sh OUT BASE
D=$(cd "$(dirname "$0")" && pwd); W=$(mktemp -d)/base
PYTHONPATH=. uv run python $D/digest.py > $1/new.txt 2> $1/new.err || exit 1
git fetch -q origin $2 && git worktree add -q $W FETCH_HEAD && cd $W && sh tools/bootstrap.sh > $1/boot.txt 2>&1
PYTHONPATH=. uv run python $D/digest.py > $1/old.txt 2> $1/old.err || exit 1
cat $1/new.txt; diff $1/old.txt $1/new.txt && echo "same: $(wc -l < $1/new.txt) runs"
