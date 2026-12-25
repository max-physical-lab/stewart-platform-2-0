/* Constants of the G474 firmware core: each one's owner is the file named at its definition (hw/,
 * host/base/, the rig JSON); Python reads them through host/base/fwcfg.py, never copies. The core is
 * plain C99 with no HAL: times are G474 seconds (double), the port converts from its timer. Compile with
 * -ffp-contract=off: the host tests compare the core's IEEE operations one for one (a fused multiply-add
 * would differ in the last bit). */
#ifndef FW_CFG_H
#define FW_CFG_H

#include <math.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>

/* isfinite/isnan on the exponent bits: on the G474 (no double FPU) the libm macros are two soft-double compares each, hundreds of cycles, and the
 * scheduler tests them dozens of times an event. Same truth value for every double (NaN, infinities, finite). */
static inline uint64_t fw_dbits(double x) {
    uint64_t u;
    memcpy(&u, &x, sizeof u);
    return u;
}
#undef isfinite
#undef isnan
#define isfinite(x) (((fw_dbits(x) >> 52) & 0x7FFU) != 0x7FFU)
#define isnan(x) ((fw_dbits(x) << 1) > 0xFFE0000000000000ULL)
/* IEEE ordering on the integer bits (a few cycles against a soft-double compare's tens): the same answers as <, <=, > and >=, NaN included (false), -0 == +0 */
static inline int64_t fw_ord(double x) {
    uint64_t b = fw_dbits(x);
    return (int64_t)((b >> 63) ? 0x8000000000000000ULL - b : b);
}
#define FW_UNORD(a, b) (isnan(a) || isnan(b))
#define fw_lt(a, b) (!FW_UNORD(a, b) && fw_ord(a) < fw_ord(b))
#define fw_le(a, b) (!FW_UNORD(a, b) && fw_ord(a) <= fw_ord(b))
#define fw_gt(a, b) (!FW_UNORD(a, b) && fw_ord(a) > fw_ord(b))
#define fw_ge(a, b) (!FW_UNORD(a, b) && fw_ord(a) >= fw_ord(b))

#define FW_N 6  /* drives (legs) */
#define FW_NB 2      /* CAN buses: legs {0,1,2} {3,4,5} (hw/can.py BUSES) */
#define FW_PER_BUS 3 /* drives on a bus (drive ids 1-3 on bus 0, 4-6 on bus 1: fw_config.c) */

#define FW_CAN_RATE 500e3 /* bit/s (hw/can.py CAN_BIT_RATE) */
/* a drive's reply whose first bit lies within this of another frame's end began where that frame ended: it waited for the bus (fw_reply_tick).
 * One bit, not the clock's tick: the port's end and the reply's SOF are whole ticks but may differ by a tick at the frame's edge */
#define FW_WAIT_TOL (1.0 / FW_CAN_RATE)
/* a classic frame of n data bytes with 10 % stuffing: the board's own TX prediction, before the frame is on the wire (a frame seen on it is timed exactly: fw_can_bits; the TX-complete report corrects `free`) */
#define FW_FT(n) ((double)(47 + 8 * (n)) * 1.1 / FW_CAN_RATE)
/* FW_FT for the lengths 0..8 as compile-time constants: the same doubles, without the divide at run time */
static const double fw_ft_t[9] = {FW_FT(0), FW_FT(1), FW_FT(2), FW_FT(3), FW_FT(4), FW_FT(5), FW_FT(6), FW_FT(7), FW_FT(8)};
#define FW_FTV(n) (fw_ft_t[(unsigned)(n) > 8U ? 8U : (unsigned)(n)])
#define FW_ASK_TX FW_FT(2)
#define FW_F5_TX FW_FT(8)

/* delivery (g474-delivery) */
#define FW_TICK (1.0 / 800)           /* the F5 timer */
#define FW_LAG 2.5e-3                 /* from a target's host time to the middle of the hold it acts in */
#define FW_DRIVE_TICK 0.995e-3        /* hw/drive.py DRIVE_TICK: the drive's nominal command tick */
#define FW_FT0(n) ((double)(47 + 8 * (n)) / FW_CAN_RATE) /* hw/can.py min_frame_time: the frame unstuffed, the least it takes */
#define FW_REPLY_C (0.55e-3 - FW_FT0(2) - FW_FT0(8)) /* hw/drive.py REPLY_PROC (the least round trip less both wires at their least); boot calibration: g474-delivery §4.6 */
#define FW_QUEUE 2 /* drive ticks a request can wait: a request right behind an F5 is served the tick after it (one frame per tick, servo42d-model §1) */
#define FW_ACQUIRE (FW_ASK_TX + FW_QUEUE * FW_DRIVE_TICK * 1.01 + FW_REPLY_C + FW_F5_TX + 50e-6)
#define FW_REPLY_PENDING FW_ACQUIRE /* s after a request (or an F3, F7, 0x3D) during which its reply may still be on its way (fw_reply_hazard) */
#define FW_ZERO_REPLY 40e-3         /* s after a 0x92: the drive writes its flash first, 13.8-33.7 ms to its reply (26 bench measurements, 2026-11-25) */
#define FW_HOLD_TIMER (FW_TICK / 2)
#define FW_WIRES 12                   /* frames of a bus remembered (spans) */
#define FW_UNLOCKED_EVERY 3 /* a drive not locked to its tick gets a timer F5 every this many ticks (bench 2026-11-24: 800 Hz of F5 off the drive's tick hangs the drive until a 24 V cycle) */
#define FW_PATTERN 3                  /* drive ticks per pattern */
#define FW_F5N 1                      /* of them with an F5, the first ones: the rest are gaps (F5N) */
/* the locked slots (g474-delivery §4) */
#define FW_AIM 0.75
#define FW_REPLY_GUARD 0.11e-3
#define FW_LATE_GUARD 30e-6
#define FW_STAGGER 2.5
/* the playout (g474-delivery §2) */
#define FW_RISE 200e-6
#define FW_QUAD 2.5e-3
#define FW_HOLD 25e-3
/* the tick fit (fw_tick.c) */
#define FW_WINDOW 128
#define FW_SPAN 20
#define FW_LOCK_N 6
#define FW_LOCK_ERR 50e-6 /* s: samples within this of the fit count toward locking it (stamp day 2026-11-26) */
#define FW_LOST 0.2
#define FW_LOST_N 3 /* off-lock samples in a row before the fit starts again: one late reply (a 0.2-1 ms tail, 1.5 % of replies) is no slip */
#define FW_STALE 0.5
/* the host link and the power steps */
/* Host silence (#945: the host can stall for 300 ms and more on a loaded machine). A silent host is a hold, never a fault and never a release
 * (#953, the user 2026-12-14: a failure keeps the drives enabled and holding until it is fixed, so nothing lets go in an awkward pose):
 *   > FW_USB_QUIET    `host_quiet` (HEALTH): the machine stays ON and every drive holds where it measures now (fw_run.c host_silence: not at the last target, which may be the
 *                     cause), with the F5 stream and the drive heartbeat going on. It has no end of its own and the stream coming back does not end it (SC3, #1199:
 *                     its TARGETs are refused, the old motion never resumes): the host's MOTION naming it does (fw_admit.c fw_motion: the frames across the gap are
 *                     forgotten and the slew limiter walks the machine to the new motion's pose, the event counted); the host's Release or Stop are the others.
 * (FW_USB_QUIET is the old fault threshold, 250 ms: the host's own stall budgets, host/base/fwcfg.py const("USB_QUIET"), stay judged against it.) */
#define FW_USB_QUIET 0.25

#define FW_REST 0.02
#define FW_SETTLE 0.05
#define FW_ENABLE_TRIES 2 /* a drive that did not take F3 1 gets it again this many times (FW_SETTLE apart) before the Enable faults: a frame lost on a loaded bus (docs/hardware/controller-g474.md) */
#define FW_QUIET 2e-3
#define FW_MISSES 3
#define FW_QUIET_GIVE_UP 3e-3
#define FW_REENABLE 1.32              /* hw/drive.py REENABLE */
#define FW_CLEAR_WAIT (FW_REENABLE + 0.08)
/* the reads */
#define FW_NO_REPLY 0.15
/* the drive heartbeat (fw_ping.c, #412): in off or fault, a leg with no crank angle that has not been heard from for this long is asked its version (0x40);
 * a drive that answers is "back" (STATUS flags, fw_wire.h): the one place a drive coming back is detected. The host acts on that report and no longer asks by rebooting */
#define FW_PING_PERIOD 0.5
#define FW_BACK_WINDOW (FW_PING_PERIOD + FW_NO_REPLY + 0.05) /* s a heard drive stays back: a ping every FW_PING_PERIOD, its answer within FW_NO_REPLY (a drive that went away again is dropped within it) */
/* the cooling fan (fw_fan.c; the DRG ST-10's PC7 -> the LR7843 low-side MOSFET gate, gate high = fan on, 25 kHz PWM: board.h BOARD_FAN_*). Its measured run window
 * (operator, 2026-11-14, commit 2937c4f0a: "Mapped 11-18 %"): under 11 % duty it does nothing and it saturates near 18 %; below ~15 % it only holds a speed it was
 * first spun above. So the wire's level (0-FW_FAN_LEVEL_MAX, per mille of the window) is 0 = off and anything above it FW_FAN_PM_LO..FW_FAN_PM_HI per mille of
 * the period, and a start from off to a duty under FW_FAN_KICK_PM runs FW_FAN_KICK_PM for FW_FAN_KICK_S first. The fan is no safety device: nothing here looks at the machine's state */
#define FW_FAN_LEVEL_MAX 1000 /* the wire's level: 1000 = the top of the window */
#define FW_LIGHT_LEVEL_MAX 1000 /* the lamp's level: its duty per mille of the period (fw_wire.h LIGHT) */
#define FW_FAN_PM_LO 110      /* duty per mille at the smallest level above 0 */
#define FW_FAN_PM_HI 180      /* duty per mille at level FW_FAN_LEVEL_MAX */
#define FW_FAN_KICK_PM 160
#define FW_FAN_KICK_S 1.0
/* the motor supply's switch (fw_mpwr.c; the MOSFET on PE4, board.h BOARD_MPWR_*): the off-dwell before it may go on again. ASSUMED, not measured: the supply's
 * bulk capacitance must have discharged, and the drives must be off, before the next power-on (a host that cycles faster than this is refused, not served a
 * half-booted drive). Lower bound used: a drive's power-on to drivable is about one second (host/served/realpowerup.py, the bench); the dwell is three of
 * those. Bench item (docs/hardware/controller-g474.md, the motor supply): scope the 24 V rail's fall and the drives' first answer, then set this */
#define FW_MPWR_DWELL_S 3.0
/* the drives' power-up after the switch goes on (fw_run.c fw_supply, fw_boot.c). Measured on the bench 2026-12-11 (four power-ups of the six SERVO42Ds, the
 * 800 Hz STATUS and the console's U lines; docs/hardware/controller-g474.md, the motor supply): a drive acknowledges frames from 0.79-0.81 s after the
 * switch, answers 0x3A = 0 from then, says 0x3A = 1 from 1.03 s (first read so 1.032-1.037 s), and ends its power-up 2.475-2.493 s after the switch
 * (16 readings), 1.44-1.46 s after it first said enabled. Until that end its 0x31 is its raw single-turn angle and a 0x92 is not taken; at the end it
 * loads its power-up state, whatever was written to it before: its count 0 where the shaft stands, and enabled (an F3 0 it had taken and answered 0 for
 * is undone: asked later, it said 0x3A = 1). So a drive's saying enabled is not the end of its power-up, and nothing may be written to it before that end.
 * Each fresh drive is asked 0x3A every FW_UP_POLL and nothing else, and its wait is timed from its own answers, not from the switch (a drive whose
 * supply came later, its connector, powers up later: until 12-11 evening one that still said 0 at FW_MPWR_UP_S after the switch was written at once,
 * inside its power-up): the wait ends FW_UP_READY after it first said enabled (the measured 1.46 s and a margin: the end itself cannot be read on the
 * bus when the raw angle is near 0); for one that answers and does not say enabled, FW_UP_HEARD after its first answer (the measured first
 * acknowledge to the power-up's end is at most 2.493 - 0.79 = 1.70 s; the same margin), and it is then booted as it stands. One that has not answered
 * at all FW_MPWR_UP_S after the switch (or after its boot was restarted) is asked by its boot, whose misses are the no-reply fault; its first
 * answer, whenever it comes, starts its wait. A drive found enabled at the end of its wait is disabled (F3 0, judged by its 0x3A FW_SETTLE after,
 * FW_UP_OFF_TRIES times at most) before anything else is written to it. The console's U lines (fw_log.h) say each drive's times at every power-up */
#define FW_MPWR_UP_S 3.0
#define FW_UP_READY 2.0
#define FW_UP_HEARD 2.25
#define FW_UP_POLL 0.02
#define FW_UP_OFF_TRIES 3
/* the power commands */
#define FW_RELEASE_AFTER 0.01
#define FW_RECHECK 0.01
#define FW_CHECK_FOR 0.5
#define FW_CLEAR_QUIET 0.32
#define FW_READ_MAX 0.030 /* s: the oldest a position read of a drive that is ON may get before the timer's own slot asks (fw_slots.c) */
#define FW_STALL_READ 0.045 /* s: a position-read gap this long while ON is counted per leg and its worst split into the scheduler's wait and the bus's round trip (LOG!, controller-g474.md §5) */
#ifndef FW_FLAG_EVERY /* reads on a beat: 0 = the flags (0x3E, 0x3A) take every 3rd/6th of a drive's read slots (the position then arrives 12 / 24 ms in turn, measured 2026-11-25); n > 0 = every slot is a position read and one flag read (0x3E and 0x3A in turn) goes in a spare gap after every n position reads */
#define FW_FLAG_EVERY 5 /* stamp day 2026-11-27: the beat is the default. 0 = the old 12/24 ms rotation, for an A/B arm */
#endif
#ifndef FW_STAGGER_BEAT
#define FW_STAGGER_BEAT 0.9 /* ticks: two drives of a bus read this far apart at least, with the reads on a beat (FW_FLAG_EVERY; FW_STAGGER, 2.5, is for reads that wait their turn in gap counts): not in one tick, in adjacent ones (12-01: was 1.2; with reads only in the gap after an F5, 1.2 left one read slot a pattern while a bus's F5s share a tick, and its flags at half their rate) */
#endif
#ifndef FW_BEAT_PATTERNS
#define FW_BEAT_PATTERNS 0 /* FW_FLAG_EVERY: n > 0 = the position beat is n patterns long (a whole number of F5 patterns: every read the same tick of the pattern, no 9..12 ms spread; 3 = 111.6 Hz, 4 = 83.7 Hz), 0 = 1/read_hz */
#endif
#define FW_FOLLOW_WIN 0.3 /* s: a drive whose read has not moved (FW_FOLLOW_MOVE) for this long while the F5s sent to it moved FW_FOLLOW_SPAN is not following them: a fault (bench 2026-11-25: a drive silently stops following F5 once in ~100 Enables, reports on and untripped, and only F3 0 then F3 1 brings it back) */
#define FW_FOLLOW_MOVE 0.25 /* crank deg: the read moved less than this = not moving */
#define FW_FOLLOW_SPAN 0.5 /* crank deg (= 2 × FW_FOLLOW_MOVE; a plain number: host/base/fwcfg.py reads it) of F5 travel in the window that a drive must answer with a move: two read steps
 * unanswered. Was 2.0: a hang under a slow, small move went unseen (11-30: leg 1 held still 5.7 s under 2.1 deg, the plate pulled
 * 2 mm / 1.1 deg off). Bounds, measured on the real machine's link log (11-30, ~1700 still-read windows, 11 moves and holds): a healthy
 * drive left at most 0.215 deg unanswered (the floor: no false fault); 2.0 deg crank cost 2 mm of pose there, so the most a hang may
 * pull unseen stays under the certified operating error E 1.5 mm (space/error.py) for spans up to ~1.4 deg (the ceiling) */
/* the check stroke of an Enable (fw_prove.c, #341): 2.7 mm of height at home. The limit is over what a sound drive lags: at most 0.22 deg in 990 000 reads of the real machine's
 * link logs (12-13 to 12-25, target at 0.5 to 4.5 deg/s, legs loaded and not). The stroke is so long and so slow that the model of a drive with one phase only (hw/drive.py
 * phase_off, the law that fits the hangs seen; no current was measured) gets over the limit in all but 0.007 % of the cases tried (every place it can stand at, friction 0.03 to
 * 0.5 N·m and load to 0.6 N·m at the crank); of the strokes tried, 0.9 deg misses 8 times as many and 2 s gains little (1.0 deg / 2.0 s: none) */
#define FW_PROVE_DEG 1.0 /* crank deg, one way */
#define FW_PROVE_T 1.5   /* s, out and back */
#define FW_PROVE_LAG 0.3 /* crank deg behind the target at any read of it */
#define FW_PROVE_TRIES 3 /* legs enabled again in one Enable */
#define FW_PROVE_CAP (FW_PROVE_T + 1.0) /* s: one stroke may take this long with legs read late */
#define FW_READ_FRESH 0.1 /* s: a position read older than this is not where the leg is (nothing is zeroed, resumed or judged at rest on it) */
#define FW_DIAG_CAP 0.08 /* s: how long a follow fault leaves its leg's hold waiting for the diagnosis reads (#341). Six reads, one per read period 1/read_hz (10 ms at 100 Hz, as a position
 * read is), take 60 ms; two periods more cover one read lost to a bus retry. Under FW_READ_FRESH: the hold then still stands on the position read of the fault, which the
 * diagnosis reads displace, and a leg whose read is older than FW_READ_FRESH keeps its command instead of being held. A reply that has not come by then is given up on
 * only after FW_NO_REPLY (150 ms), so the cap, not the C2 give-up, ends the wait */
#define FW_JUMP_TOL 0.0087 /* crank rad (0.5 deg): a read's jump is no restart while within the physical bound plus this. A guess pending the bench's measured read noise. */
#define FW_JUMP_MARGIN 2.0 /* x FW_SLEW: the ceiling for a driven crank's overshoot (the drive's lag and its transients are not measured; a guess pending the bench) */
/* the boot's provisioning, in the drive's own register units (servo42d-model §6: 0x9D errors 36000 = 360 deg,
 * time 20.2 ms a unit; 129 deg = 12900, 0.202 s = 10; 0x98 in ms, the drive stops 302.6 ms after) */
#define FW_STALL_ERR 12900
#define FW_F5_RPM 3000 /* the F5 speed field (the bench hunt for the silent F5 hang tried 2500: no change) */
#define FW_STALL_ON 1 /* the drive's own stall guard (0x9D); off it hung as often (2/301 vs ~1/50, bench 2026-11-25: not the cause of the silent F5 hang) */
#define FW_STALL_TIME 10
#define FW_SILENCE_MS 300 /* 0x98 heartbeat ms (off too it hung as often: bench arm nosup 4/208) */
#define FW_F5_ACC 0 /* the F5 acc field: 0 = the reference jumps to each target */
#define FW_REWRITES 3
/* the boot's other settings (controller-g474 §6 step 2), the bench's values (servo42d-model) */
#define FW_CURRENT_MA_MIN 100  /* 0x83, the no-save form: each drive's working current comes from the host's CONFIG (host/base/currents.py CURRENT_*), within */
#define FW_CURRENT_MA_MAX 3000 /* the 42D's own range (servo42d/04: max 3000) */
#define FW_CURRENT_MA_DEFAULT 3000 /* what a drive's flash holds: the sim's, until a CONFIG says another (host/base/currents.py CURRENT_DEFAULT) */
#define FW_KP 1024         /* 0x96 vFOC [Kp, Ki, Kd, Kv] = [1024, 0, 0, 0] (lessons B) */
/* what a TARGET may ask (controller-g474 6, B6). The envelope is each crank's range of motion_space JSON (generated in web/assets/)
 * "crank" (certified poses and tree nodes, +-10 deg, mirrored by the legs' symmetry): a target outside it is a host bug, a fault.
 * Copied here by hand, rounded outward at 1e-5 rad, whenever `npm run space` changes that range (tests/test_g474c_admit.py
 * compares; 12-01: the space of the 108.6 mm crank). The slew is the host's own certified motor
 * ceiling (hw/servo.py RPM_MAX 2500) at the crank, not a limit of ours: a faster step is cut to it, counted. */
#define FW_Q_LO_EVEN (-2.36990)  /* legs 0 2 4: [-135.785, 115.138] deg */
#define FW_Q_HI_EVEN (2.00954)
/* the gearbox's ratio N and the motor-speed cap: the core's copies of rig JSON gearbox.ratio and hw/servo.py RPM_MAX (tests/test_fw_pins.py,
 * tests/test_rpm_cap.py pin them to their owners) */
#define FW_RATIO 16.0
#define FW_RPM_MAX 2500.0
#define FW_SLEW (FW_RPM_MAX * 2 * 3.14159265358979323846 / 60.0 / FW_RATIO) /* crank rad/s */
#define FW_SLEW_DT 0.01          /* the time one TARGET may be credited with (s): after a gap the step is no larger than this */
/* crank acceleration ceiling (host/safety/accel.py A_LIM, pinned by tests/test_fw_pins.py): the belt clamp slips from 6,000 deg/s^2,
 * 5,000 ran clean; a TARGET sequence whose second divided difference exceeds this is a fault (targets held at the measured pose, drives never released) */
#define FW_ACCEL_LIM 5000.0
#define FW_ACCEL_LIM_RAD (FW_ACCEL_LIM * 3.14159265358979323846 / 180.0) /* crank rad/s^2 */
#define FW_PLAY_REBASE 1.0      /* an arrival - tag this far above the held offset is a new host clock (its session began later, tags from 0), not latency: the offset takes it (the leaky minimum would keep the old epoch for hours) */
#define FW_PLAY_AGE FW_USB_QUIET /* a frame that arrives this much later than the least latency after the host made it is a backlog, not what the host says now (fw_admit.c): dropped (#1116) */
#define FW_PLAY_DT 0.25e-3       /* the least spacing of two playout frames an extrapolation divides by (the host's is 1.25 ms) */
/* the F5 frame: 16384 absAxis counts a motor turn (g474-delivery §4.3) */
#define FW_ABS_AXIS 16384
#define FW_NO_TURN INT16_MIN /* ORIGIN: this leg's turns are not changed */
/* |whole turns| a CONFIG or ORIGIN may name (the full space spans -6.2..+3.8 turns); the host reads it (host/base/linkvocab.py MAX_TURNS) and the refusals quote it */
#define FW_MAX_TURNS 40
/* stringize a macro's value, so a refusal's text is built from the constant it names */
#define FW_STR_(x) #x
#define FW_STR(x) FW_STR_(x)
#define FW_TWO_PI (2 * 3.14159265358979323846)

#endif
