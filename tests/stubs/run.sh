#!/bin/bash
shift; n=$1; shift                      # -w n [--assets AH] [--mem GB] [--lane-prio N] [--opp] ref cmd paths…
opp=
while [ "${1#--}" != "$1" ]; do
  case $1 in --opp) opp=1; shift; continue ;; esac
  case $1 in --assets) echo "A $2" >> "$STUB_EVENTS" ;; --mem) echo "M $2" >> "$STUB_EVENTS" ;; --lane-prio) echo "L $2" >> "$STUB_EVENTS" ;; esac
  shift 2
done
cmd=$2; name=${cmd#*:}
[ -z "$opp" ] || echo "O $cmd" >> "$STUB_EVENTS"
case $cmd in
  down:*) touch "$STUB_STATE/down" ;;
  downstay:*) touch "$STUB_STATE/down" "$STUB_STATE/stay" ;;
  once69:*) if [ ! -e "$STUB_STATE/tried.$name" ]; then
      : > "$STUB_STATE/tried.$name"; touch "$STUB_STATE/down"
      echo "S $n $cmd" >> "$STUB_EVENTS"; echo "C $cmd $(pwd -P)" >> "$STUB_EVENTS"; echo "P $cmd $$" >> "$STUB_EVENTS"
      echo "E $n $cmd" >> "$STUB_EVENTS"; exit 69; fi ;;
esac
echo "S $n $cmd" >> "$STUB_EVENTS"; echo "C $cmd $(pwd -P)" >> "$STUB_EVENTS"; echo "P $cmd $$" >> "$STUB_EVENTS"
case $cmd in
  stall) echo "one line"; exec sleep 3600 ;;
  fail) echo "E $n $cmd" >> "$STUB_EVENTS"; exit 7 ;;
  fail69) echo "E $n $cmd" >> "$STUB_EVENTS"; exit 69 ;;
  gone:*) echo "cloud-ship: SET-GONE: the build products abc this job was queued with are no longer in S3 (1 missing, first objects/ab web/assets/a.json)"
    echo "E $n $cmd" >> "$STUB_EVENTS"; exit 66 ;;
esac
echo working
[ ! -e "$STUB_STATE/peak.$name" ] || cat "$STUB_STATE/peak.$name"  # what the box's job.sh appends to a job's log (tools/cloud-job.sh)
until [ -e "$STUB_STATE/finish.$name" ]; do sleep 0.01; done
rc=$(cat "$STUB_STATE/finish.$name"); echo "E $n $cmd" >> "$STUB_EVENTS"; exit "${rc:-0}"
