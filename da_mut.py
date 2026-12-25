"""One planted fault: apply, commit (the daemon's build refuses a dirty rtcore/), run what should see it, say what went red. Exit 0: every one asked for was caught."""
import os, re, subprocess as sp, sys
OR = "host/served/orders.py"; ST = "host/served/realstart.py"; CO = "host/rtclient/conn.py"; RH = "host/served/realhold.py"
UP = "rtcore/crates/sp2-daemon/src/ipc/upload.rs"; TK = "rtcore/crates/sp2-core/src/engine/tick.rs"; IP = "rtcore/crates/sp2-daemon/src/ipc.rs"
T = lambda *n: ["tests/test_" + x + ".py" for x in n]
E2E = "tests/test_rtclient_e2e.py"
AGAIN = '''        with s.runner.lock:
            check(again=True)
            try:'''
F = {
 "p1": ("nothing looked at again before the start is sent", ST, AGAIN, AGAIN.replace("check(again=True)", "pass"), T("real_stop_epoch", "run_replaced", "balance_start", "stop_rests")),
 "p2": ("a start goes while a Stop is admitted and not yet run", OR, "        if r.stop_pending():\n            raise ValueError(PENDING_WHY)\n", "", T("stop_rests", "real_stop_epoch", "stop_sends_trim_freeze")),
 "p3": ("a stream's target goes while a Stop is admitted and not yet run", OR, ' and not r.stop_pending() and self.cal_late is None:', " and self.cal_late is None:", T("stop_rests", "stop_sends_trim_freeze")),
 "p4": ("a stream's target goes after the zeros' answer was lost", OR, " and not r.stop_pending() and self.cal_late is None:", " and not r.stop_pending():", T("cal_sync")),
 "p5": ("a start goes on zeros the daemon has not confirmed", OR, "if (late := self.cal_late) is not None or self._zeros.sent is not None:", "if (late := None) is not None:", T("cal_sync")),
 "p6": ("the daemon's answer to a start is not waited for", OR, "        if start is None:\n            return\n", "        if start is not None:\n            return\n", T("rtrun_traj_refused", "move_save_window")),
 "p7": ("a start names the path one before its own", OR, '{"traj_id": ready.path}', '{"traj_id": ready.path - 1}', T("daemon_dropped", "rtclient_e2e", "home_sends_end_with_the_state")),
 "p8": ("a motion does not forget the hold whose answer is awaited", OR, "        self._hold.forget()\n        self._put(mode, ready.path)", "        self._put(mode, ready.path)", T("stop_rests")),
 "p9": ("a hold not taken is not sent again", OR, "            elif self._hold.late is not None and self._hold.sent is None:\n                self._hold.send(client)\n", "", T("stop_rests")),
 "p10": ("a recovery's start is written without the proof's lock", OR, "        with self._r.machine.proven_send(mode.recovery_epoch) as client:\n            sent = ", "        if (client := self._client()) is not None:\n            sent = ", T("home_sends_end_with_the_state", "turns_proven_gate")),
 "p11": ("a recovery is not renewed", OR, "                if zeros.recovering(mode):\n                    self._renew(mode, self._path)", "                pass", T("home_sends_end_with_the_state")),
 "p12": ("a start the daemon refused leaves its mode in", ST, "                if s.host.mode is mode:\n                    _not_taken(s, mode, str(e))\n                    realhold.make_way(live, s, _failed(e), given)", "                pass", T("rtrun_traj_refused", "move_save_window")),
 "p13": ("a start that failed ends whatever has the machine", ST, "                if s.host.mode is mode:\n                    _not_taken(s, mode, str(e))\n                    realhold", "                if True:\n                    realhold", T("run_replaced", "rtrun_traj_refused")),
 "p14": ("what had gone in with a start that failed stays", ST, "                realhold.make_way(live, s, _failed(e), given)\n                raise\n            live.started_by", "                raise\n            live.started_by", T("run_replaced", "balance_start")),
 "p15": ("what runs is not ended before the daemon is made ready", ST, "            check(again=False)\n            realhold.make_way(live, s, f\"a {what} took its place\", given)", "            check(again=False)", T("run_replaced", "session_snapshot", "rtclient_e2e")),
 "p16": ("the board's hold a start ended is not remembered", ST, "page, ready.board_hold", "page, None", T("silence_hold_watchdog", "rtclient_e2e", "real_stop_epoch")),
 "p17": ("the whole path in one message", CO, "PIECE = 256", "PIECE = 20000", T("move_job_emu", "move_job_control_emu")),
 "p18": ("a send waits 2 s for a daemon that does not read", CO, 'struct.pack("ll", 0, 1)', 'struct.pack("ll", 2, 0)', T("rtclient_conn")),
 "p19": ("the heap's hold has no caller", RH, "        heap.powered(realsessionrec.powered(live))\n", "", T("watch_session_swap")),
 "p20": ("a hold is not told to the daemon", OR, "            with contextlib.suppress(RtError):\n                self._hold.send(client)", "            pass", T("stop_rests", "stop_install_window")),
 "p21": ("how old the last look is is asked again once what ran is held", "host/cal/zerogate.py", "ZeroTrust.WHOLE_TURNS or again:", "ZeroTrust.WHOLE_TURNS:", T("run_replaced")),
 "p22": ("a recalibration that is ending keeps the keeper's last park out", "host/served/recalibrate.py", ' or verbs.unled(msg):', ":", T("recalibrate")),
 "p23": ("the next holder's own motion is stopped for the end of the hold before it", "host/session/leasing.py", "if now is not None and names_hold(live, live.started_by) == now:", "if False:", T("move_save_window")),
 "p24": ("what ends one run holds what took its place", RH, "ends=None if broke else m)", "ends=None)", T("daemon_dropped")),
 "p25": ("a park's end does not see a Stop whose hold is not in yet", "host/served/realpark.py", " or live.stops.pending():", ":", T("real_move")),
 "r1": ("the engine starts whatever path is staged", TK, "                    || self.traj.id() != id\n", "", ["rust:sp2-core", "rust:sp2-daemon", E2E]),
 "r2": ("a piece of another path is taken", UP, "*coming != path || got.len() != first", "got.len() != first", ["rust:sp2-daemon"]),
 "r3": ("a piece out of its place is taken", UP, "*coming != path || got.len() != first || ", "*coming != path || ", ["rust:sp2-daemon"]),
 "r4": ("the whole path judged between two reads of the commands", UP, "const SLICE_TICKS: u64 = 1024;", "const SLICE_TICKS: u64 = 1_000_000;", ["rust:sp2-daemon", E2E]),
 "r5": ("a path staged before its last tick is judged", UP, "    if *next < ticks {\n        return true;\n    }\n", "", ["rust:sp2-daemon", E2E]),
 "r6": ("a path that another replaced is not told so", UP, "            && !refuse(out, staged.ipc_id(), \"another trajectory came in its place\")", "            && staged.ipc_id() == u64::MAX", ["rust:sp2-daemon"]),
 "w1": ("a frame does not say that it came", "vision/remote.py", "            self.came.set()\n", "", T("camera_lost")),
 "w2": ("a camera that broke keeps the loop turning", "host/served/realsensor.py", 'if self.held is None or self.state != "live":', "if self.held is None:", T("camera_lost")),
 "w3": ("the loop sleeps whatever the camera says", "host/served/rtrun.py", "if self.sensor is None or not self.sensor.wait_frame(FRAME_S):", "if True:", T("camera_lost")),
 "w4": ("a frame that was taken still says it is there", "vision/remote.py", "        self.came.clear()\n", "", T("camera_lost")),
 "s1": ("a second source change drops the speed (host)", "host/session/switch.py", "(d, self.v) if taken", "(d, None) if taken", T("host_switch")),
 "s2": ("a second source change drops the speed (engine)", "rtcore/crates/sp2-core/src/safety/switch.rs", "self.v = self.v.filter(|_| taken);", "self.v = None;", ["rust:sp2-core"]),
 "d1": ("a silent daemon is not told", "host/rtclient/machine.py", 'return f"sp2-daemon has said nothing for over {limit:.2g} s"', "return None", T("cal_sync")),
 "d2": ("frames that lie unread count as silence", "host/rtclient/machine.py", " or c.unread():", ":", T("rtclient_conn", "rtclient_jumps")),
 "d3": ("what drives is not ended when the daemon is silent", "host/served/rtrun.py", 'elif (why := self.machine.silent) is not None and self.host.power != "fault":', 'elif (why := self.machine.silent) is not None and self.host.power == "":', T("cal_sync")),
 "d4": ("the last frame still says on while the daemon is silent", "host/rtclient/machine.py", "return s if self.silent is None else s.unlinked()", "return s", T("cal_sync")),
}
MA = "host/rtclient/machine.py"
F.update({
 "a": ("a stream's target is sent to a machine that is not on", OR, ' and r.host.power == "on" and not r.stop_pending()', " and not r.stop_pending()", T("cal_sync", "stop_rests", "real_stream", "stop_sends_trim_freeze")),
 "b": ("a new connection starts with the last one's silent word", MA, "self._link_off, self._link_unknown, self._untimed, self._heard = None, False, 0, None", "self._link_off, self._link_unknown, self._untimed = None, False, 0", T("rtclient_conn", "rtclient_jumps", "cal_sync")),
 "c": ("a recovery whose start was not answered keeps its turns proof", ST, "    if zeros.recovering(mode):\n        zeros.end_turns_proven(s.machine)\n", "", T("home_sends_end_with_the_state", "turns_proven_gate", "rtrun_traj_refused")),
 "d": ("a start is sent before the daemon has answered the zeros", OR, "if (late := self.cal_late) is not None or self._zeros.sent is not None:", "if (late := self.cal_late) is not None:", T("cal_sync")),
 "e": ("a start does not wait for the zeros on their way", OR, "                    on_their_way.wait()\n", "                    pass\n", T("cal_sync")),
})

out = os.environ.get("OUT", "."); env = {**os.environ, "SP2_NO_JOBDESK": "cloud session: no jobdesk"}
git = lambda *a: sp.run(["git", "-c", "core.hooksPath=/dev/null", "-c", "user.name=x", "-c", "user.email=x@x", *a], check=True)
missed = []
ALL = sorted({r for v in F.values() for r in v[4]})
half = lambda i: ("nothing planted", OR, "", "", ALL[i::3])
F.update({f"ctl{i}": half(i) for i in range(3)})
for k in sys.argv[1:]:
    why, p, a, b, runs = F[k]
    if a:
        t = open(p).read(); assert t.count(a) == 1, (k, t.count(a), a)
        open(p, "w").write(t.replace(a, b)); git("commit", "-qam", "planted " + k)
    red = []
    for r in runs:
        c = ["sh", "tools/rust-test.sh", "-p", r[5:]] if r.startswith("rust:") else ["sh", "tools/test-one.sh", r]
        name = re.sub(r"\W+", "-", r)
        with open(f"{out}/{k}-{name}.txt", "w") as fh: rc = sp.run(c, stdout=fh, stderr=sp.STDOUT, env=env).returncode
        txt = open(f"{out}/{k}-{name}.txt").read()
        if rc: red += sorted({l.strip()[:170] for l in txt.splitlines() if l.startswith("FAILED ") or l.rstrip().endswith("... FAILED") or "error[" in l}) or [f"{r} rc {rc}: {txt[-200:]}"]
    if a: git("reset", "-q", "--hard", "HEAD~1")
    print(("CONTROL-RED" if red else "CONTROL-GREEN") if not a else "CAUGHT" if red else "SURVIVED", k, why, *red[:6], sep="\n    " if red else "  ", flush=True)
    if bool(red) != bool(a): missed.append(k)
print("missed:", missed)
sys.exit(1 if missed else 0)
