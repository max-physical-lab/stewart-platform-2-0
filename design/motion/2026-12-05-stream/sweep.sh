#!/bin/zsh
# Phase 5 (#390): synthetic hands through the emulator hub (this worktree's host.server on :8712), per omega x sender x hand x seed;
# every tape analysed by streamana, one JSON line each, into the study's sim.jsonl (raw tapes stay in the state dir).
# SWEEP_PREFIX (the tapes' names, p5), SWEEP_OMEGAS ("25 50 80 150 300"), SWEEP_OUT (sim.jsonl): phase 6 is
#   SWEEP_PREFIX=p6 SWEEP_OMEGAS="50 80 120" SWEEP_OUT=hold.jsonl zsh design/motion/2026-12-05-stream/sweep.sh
cd "${0:A:h}/../../.." || exit 2  # (the repo root: this file is design/motion/<study>/)
out=design/motion/2026-12-05-stream/${SWEEP_OUT:-sim.jsonl}
prefix=${SWEEP_PREFIX:-p5}
omegas=(${=SWEEP_OMEGAS:-25 50 80 150 300})
uv run --quiet python -m host.client --hub emu:8712 power enable >/dev/null || { echo "the hub on :8712 would not enable" >&2; exit 2; }  # (a stream needs the machine on)
: > $out.part
failed=0
for seed in 1 2; do for hand in smooth flick; do for sender in drag60 slider30; do for w in $omegas; do
  name="$prefix-$hand-$sender-w$w-s$seed"
  r=$(uv run --quiet python -m host.analysis.streamreplay --synth $hand --sender $sender --seed $seed --secs 7 --hub emu:8712 --omega $w --name $name --hold 1.0) || { echo "FAIL $name"; failed=$((failed + 1)); continue; }
  tape=$(print -r -- "$r" | uv run --quiet python -c 'import json,sys; print(json.loads(sys.stdin.read())["tape"])')
  uv run --quiet python -m host.analysis.streamana "$tape" | uv run --quiet python -c "
import json,sys; d=json.loads(sys.stdin.read()); d.update(hand='$hand', sender='$sender', omega=$w, seed=$seed); print(json.dumps(d))" >> $out.part
  echo "done $name $(date +%T)"
done; done; done; done
mv $out.part $out
(( failed )) && { echo "$failed runs failed: not in $out" >&2; exit 1; }
echo ALL-DONE
