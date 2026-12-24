#!/bin/sh
# The tests next to the change on calm-ball joined with train-balance2; OUT: where the logs go.
export SP2_NO_JOBDESK='cloud session: no jobdesk'
one() { f=$1; b=$(basename "$f" .py); sh tools/test-one.sh "$f" -s > "$OUT/$b.log" 2>&1; echo "rc=$? $b $(tail -1 "$OUT/$b.log")"; }
if [ "$1" = one ]; then one "$2"; exit 0; fi
printf 'tests/test_%s.py\n' repo_rules one_implementation heard plate_pose_history balance_heard host require_on_settle brake_jump modectx ballplay ball_score ballgate balance_stamp balance_sensing balance_target realsensor drive_label rtrun_tape_ticks command_age rtrun_host_died daemon_dropped sense_ball vision_sensor script_pause rtclient_e2e session_rec doc_refs |
  while read -r f; do [ -f "$f" ] && echo "$f"; done | xargs -P4 -I{} sh "$0" one {}
printf 'tests/test_%s.py\n' order_emu plate_pose_emu balance_ending_emu brake_emu playground_emu cmachine_enable_emu continuity_emu real_emu realpowerup move_jobs move_save_window recovery_replan g474c_real real_stop_modes stop_rests balltest_emu routine_emu real_modes_emu real_move emu_stall |
  while read -r f; do [ -f "$f" ] && echo "$f"; done | xargs -P2 -I{} sh "$0" one {}
