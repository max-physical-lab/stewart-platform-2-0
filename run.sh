#!/bin/sh
# A cloud session as a plain test runner (branch cloud/runner, not part of main).
#   sh run.sh start shard BRANCH I K        shard I of K of the files BRANCH reaches (source.cloudgreen pushes the verdict itself)
#   sh run.sh start cmd BRANCH NAME CMD     CMD in BRANCH's checkout with OUT=/tmp/run/out set; OUT is pushed as review/run-NAME
#   sh run.sh wait                          returns within 9 minutes; prints ENDED once the run is over
#   sh run.sh report                        what to say at the end
D=/tmp/run
export SP2_NO_JOBDESK='cloud session: no jobdesk'
case $1 in
start) shift; rm -rf $D; mkdir -p $D/out; nohup sh "$0" do "$@" > $D/log 2>&1 & echo started ;;
do)
  kind=$2 branch=$3
  { nproc; free -g | head -2; } > $D/machine
  git fetch -q origin "$branch" && git checkout -q -B "$branch" FETCH_HEAD || { echo 1 > $D/rc; exit 1; }
  git log --oneline -1 > $D/tested
  echo "== bootstrap"
  npm run bootstrap > $D/boot.log 2>&1; rc=$?; echo "bootstrap rc=$rc"
  [ $rc -eq 0 ] || { grep -v 'npm notice' $D/boot.log | tail -15; echo "$rc" > $D/rc; exit 1; }
  if [ "$kind" = shard ]; then
    uv run python -m source.cloudgreen run "$branch" --shard "$4/$5" -j 4; rc=$?
  else
    name=$4; export OUT=$D/out; sh -c "$5"; rc=$?
    git checkout -q --detach && mkdir -p run-out && cp -R $D/out/. run-out/ && cp $D/tested run-out/TESTED && git add -f run-out \
      && git -c core.hooksPath=/dev/null commit -q -m "Raw output of $name on $(cat $D/tested)" \
      && git -c core.hooksPath=/dev/null push -q -f origin "HEAD:refs/heads/review/run-$name"; echo "push rc=$?"
  fi
  echo $rc > $D/rc ;;
wait) i=0; while [ $i -lt 52 ] && [ ! -f $D/rc ]; do sleep 10; i=$((i + 1)); done; [ -f $D/rc ] && echo "ENDED rc=$(cat $D/rc)" || { echo "still running"; tail -2 $D/log | cut -c1-200; } ;;
report) [ "$(cat $D/rc)" = 0 ] && echo DONE || echo FAILED; cat $D/tested $D/machine; grep -E 'RED|red|FAILED|Traceback|rc=' $D/log | cut -c1-300 | tail -60; echo ...; tail -25 $D/log | cut -c1-400 ;;
esac
