#!/bin/sh
# sh rr/gfr_surv.sh MUTANT: one surviving mutant, in place, under every other test that reads a frame, a report or a reboot, a file at a time.
export SP2_NO_JOBDESK='cloud session: no jobdesk'
npm run -s delivery > /dev/null 2>&1; echo "delivery $? $(date +%T)"
uv run python - "$1" <<'P'
import pathlib, sys
g = {}; exec(pathlib.Path("rr/gfr_mut.py").read_text().split("k, n = map")[0], g)
for p, o, w in g["MUT"][sys.argv[1]]:
    f = pathlib.Path(p); t = f.read_text(); assert t.count(o) == 1; f.write_text(t.replace(o, w))
P
git diff --stat -- host | tail -1
for f in fault_matrix_supply_emu continuity_emu realturn_emu reboot_limit_emu client_hub playframe continuity_slowboot_emu realpowerup_emu turns_away_from_home_emu real_safety real_client replug readiness_push readiness_push_faults zeros_frame_log real_fatal_exit gate_rows client_power_wait enable_after_stop enable_barrier recalibrate reboot_refused; do echo $f; done |
  xargs -P4 -I{} sh -c 'timeout 230 uv run python -m pytest -q -x -p no:cacheprovider -m "not timing" tests/test_{}.py > $OUT/{}.txt 2>&1; echo {} $? "$(grep "^FAILED\|passed\|failed" $OUT/{}.txt | tr "\n" " " | cut -c1-200)"'
date +%T
