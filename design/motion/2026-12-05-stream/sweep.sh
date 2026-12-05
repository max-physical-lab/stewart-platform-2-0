#!/bin/zsh
# Phase 5 (#390): synthetic hands through the emulator hub (this worktree's host.server on :8712), per omega x sender x hand x seed;
# every tape analysed by streamana, one JSON line each, into the study's sim.jsonl (raw tapes stay in the state dir).
cd /tmp/sp2-omega || exit 2
out=design/motion/2026-12-05-stream/sim.jsonl
: > $out.part
for seed in 1 2; do for hand in smooth flick; do for sender in drag60 slider30; do for w in 25 50 80 150 300; do
  name="p5-$hand-$sender-w$w-s$seed"
  r=$(uv run --quiet python -m host.analysis.streamreplay --synth $hand --sender $sender --seed $seed --secs 7 --hub emu:8712 --omega $w --name $name --hold 1.0) || { echo "FAIL $name"; continue; }
  tape=$(print -r -- "$r" | uv run --quiet python -c 'import json,sys; print(json.loads(sys.stdin.read())["tape"])')
  uv run --quiet python -m host.analysis.streamana "$tape" | uv run --quiet python -c "
import json,sys; d=json.loads(sys.stdin.read()); d.update(hand='$hand', sender='$sender', omega=$w, seed=$seed); print(json.dumps(d))" >> $out.part
  echo "done $name $(date +%T)"
done; done; done; done
mv $out.part $out
echo ALL-DONE
