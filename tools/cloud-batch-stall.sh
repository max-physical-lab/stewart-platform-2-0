# Sourced (bash) by tools/cloud-batch.sh: when is a running job "stalled"? A log that stays quiet is not a dead job: j22 (`npm run assets`, n=24) was killed after 2016 s while its
# space search printed nothing for 1200 s on a box at load 54 on 32 cores (every job ~1.7x slower), alive and burning CPU. So the log is only the first half of the test:
#   silent   the job's log has not grown for SP2_BATCH_STALL_S (1200) s, AND
#   idle     the CPU of its unit on the box (tools/cloud-cpu-remote.sh: cgroup usage_usec of sp2-job-<id>, read by the scheduler's 10 s probe into <bdir>/jcpu.log "<t> <pid> <usec>";
#            the job's id on the box ends in the pid of its cloud-run) grew by less than SP2_BATCH_STALL_CPU_S (1) CPU-seconds a minute over that window.
# A job that is silent but burning CPU is "alive but silent": not killed, counted once per silence in the KPI (stall_saves). With no usable CPU reading for the window (probe
# failing, the unit's readings started late, a counter that went back) the log rule alone applies, scaled by the box's load: the silence needed is
# STALL_S x max(1, load / vCPU), since a box at load 54 on 32 cores runs everything 1.7x slower and so prints 1.7x less often.

stall_cpu() {  # stall_cpu <pid> <now> <window s>: "alive <cpu-s>" | "idle <cpu-s>" | "-" (no usable reading: the newest older than SP2_BATCH_CPU_STALE_S, or none that
  # reaches back to the start of the window, or a counter that went back)
  awk -v p="$1" -v now="$2" -v win="$3" -v stale="${SP2_BATCH_CPU_STALE_S:-30}" -v slack="${SP2_BATCH_CPU_SPAN_S:-15}" -v lim="${SP2_BATCH_STALL_CPU_S:-1}" '
    $2 == p { n++; t[n] = $1; u[n] = $3 }
    END { if (n < 2 || now - t[n] > stale) { print "-"; exit }
          b = 0
          for (k = 1; k <= n; k++) if (t[k] <= now - win) b = k
          if (b == 0) { if (t[1] > now - win + slack) { print "-"; exit } b = 1 }  # (no sample at the start of the window: the first one will do if it is close to it)
          if (u[n] < u[b] || t[n] <= t[b]) { print "-"; exit }
          d = (u[n] - u[b]) / 1000000; span = t[n] - t[b]
          printf "%s %.1f\n", (d * 60 < lim * span ? "idle" : "alive"), d }' "$bdir/jcpu.log" 2>/dev/null || echo -
}

stall_check() {  # stall_check <index> <now> <stall s>: 0 = kill it (stalled); the log has been silent for >= <stall> s already when this is asked
  local i=$1 now=$2 stall=$3 v pid eff scale=100
  pid=$(cat "$bdir/${J_id[i]}.pid" 2>/dev/null) || pid=
  v=$(stall_cpu "$pid" "$now" "$stall")
  case $v in
    alive*)
      if [ "${J_save[i]:-0}" != 1 ]; then
        J_save[i]=1; stall_saves=$((stall_saves + 1))
        echo "cloud-batch: ${J_id[i]} alive but silent: no log for ${stall}s, ${v#alive } CPU-s used on the box in that window; not stalled" >&2
      fi
      return 1 ;;
    idle*) why="its CPU on the box grew ${v#idle } CPU-s in the window"; return 0 ;;
  esac
  # no CPU reading: the log alone, scaled by the load the box is under
  [ "$load_c" -lt 0 ] || scale=$((load_c / nvcpu))
  [ "$scale" -ge 100 ] || scale=100
  eff=$((stall * scale / 100))
  [ $((now - J_oat[i])) -ge "$eff" ] || return 1
  why="no CPU reading to go by; the log was silent ${eff}s, the limit scaled to the box's load"
}
