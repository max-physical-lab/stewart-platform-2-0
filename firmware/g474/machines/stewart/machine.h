/* The Stewart machine's facts: six drives on two buses, the 16:1 belt drive, the certified crank
 * envelope and the fan, lamp, supply switch and ESP link this machine has. One header per machine,
 * chosen by the include path (platformio.ini, the Makefile); core/fw_cfg.h includes it as "machine.h"
 * and keeps what is a fact of the drive, the bus or the delivery. Values are the bench's and the rig's,
 * each one's owner named at its definition; Python reads them through host/base/fwcfg.py. */
#ifndef MACHINE_H
#define MACHINE_H

#define FW_N 6  /* drives (legs) */
#define FW_NB 2      /* CAN buses: legs {0,1,2} {3,4,5} (hwc/motor/emu/can.py BUSES) */
#define FW_PER_BUS 3 /* drives on a bus (drive ids 1-3 on bus 0, 4-6 on bus 1: fw_config.c) */
/* the LOG! text: six legs with ten-digit counters and the longest boot notes (about 3.9 KB), then the console history in what is left */
#define FW_DIAG_TEXT_N 4736

/* what the board carries beside the drives (0: its code is not in the image and its command is refused) */
#define FW_FAN 1
#define FW_LIGHT 1
#define FW_ESP 1 /* the ESP32-C3 link */

/* the cooling fan (fw_fan.c; the DRG ST-10's PC7 -> the LR7843 low-side MOSFET gate, gate high = fan on,
 * 25 kHz PWM: board.h BOARD_FAN_*). Its measured run window (operator, 2026-11-14, commit 2937c4f0a):
 * under 11 % duty it does nothing and it saturates near 18 %; below ~15 % it only holds a speed it was
 * first spun above. So the wire's level (0-FW_FAN_LEVEL_MAX, per mille of the window) is 0 = off and
 * anything above it FW_FAN_PM_LO..FW_FAN_PM_HI per mille of the period, and a start from off to a duty
 * under FW_FAN_KICK_PM runs FW_FAN_KICK_PM for FW_FAN_KICK_S first */
#define FW_FAN_PM_LO 110      /* duty per mille at the smallest level above 0 */
#define FW_FAN_PM_HI 180      /* duty per mille at level FW_FAN_LEVEL_MAX */
#define FW_FAN_KICK_PM 160
#define FW_FAN_KICK_S 1.0
/* the motor supply's switch (fw_mpwr.c; the MOSFET on PE4, board.h BOARD_MPWR_*): the off-dwell before it
 * may go on again. ASSUMED, not measured: the supply's bulk capacitance must have discharged, and the
 * drives must be off, before the next power-on (a host that cycles faster than this is refused, not
 * served a half-booted drive). Lower bound used: a drive's power-on to drivable is about one second
 * (host/served/realpowerup.py, the bench); the dwell is three of those. Bench item
 * (docs/hardware/controller-g474.md, the motor supply): scope the 24 V rail's fall and the drives'
 * first answer, then set this */
#define FW_MPWR_DWELL_S 3.0

/* the follow check's thresholds, crank deg for this machine's 16:1 belt (fw_reads.c: a drive whose
 * read has not moved FW_FOLLOW_MOVE for FW_FOLLOW_WIN while the F5s sent to it moved FW_FOLLOW_SPAN,
 * two read steps unanswered, is not following them). FW_FOLLOW_SPAN was 2.0: a hang under a slow,
 * small move went unseen (11-30: leg 1 held still 5.7 s under 2.1 deg, the plate pulled 2 mm / 1.1 deg
 * off). Bounds, measured on the real machine's link log (11-30, ~1700 still-read windows, 11 moves and
 * holds): a healthy drive left at most 0.215 deg unanswered (the floor: no false fault); 2.0 deg crank
 * cost 2 mm of pose there, so the most a hang may pull unseen stays under the certified operating
 * error E 1.5 mm (space/error.py) for spans up to ~1.4 deg (the ceiling) */
#define FW_FOLLOW_MOVE 0.25 /* crank deg: the read moved less than this = not moving */
#define FW_FOLLOW_SPAN 0.5 /* crank deg (= 2 x FW_FOLLOW_MOVE; a plain number: host/base/fwcfg.py reads it) */
/* the check stroke of an Enable (fw_prove.c, #341): 2.7 mm of height at home. The limit is over what a
 * sound drive lags: at most 0.22 deg in 990 000 reads of the real machine's link logs (12-13 to 12-25,
 * target at 0.5 to 4.5 deg/s, legs loaded and not). The stroke is so long and so slow that the model of
 * a drive with one phase only (hwc/motor/emu/drive.py phase_off, the law that fits the hangs seen; no current was
 * measured) gets over the limit in all but 0.007 % of the cases tried (every place it can stand at,
 * friction 0.03 to 0.5 N.m and load to 0.6 N.m at the crank); of the strokes tried, 0.9 deg misses 8
 * times as many and 2 s gains little (1.0 deg / 2.0 s: none) */
#define FW_PROVE_DEG 1.0 /* crank deg, one way */
#define FW_PROVE_T 1.5   /* s, out and back */
#define FW_PROVE_LAG 0.3 /* crank deg behind the target at any read of it */
#define FW_JUMP_TOL 0.0087 /* crank rad (0.5 deg): a read's jump is no restart while within the physical bound plus this. A guess pending the bench's measured read noise. */
#define FW_JUMP_MARGIN 2.0 /* x FW_SLEW: the ceiling for a driven crank's overshoot (not measured; a guess pending the bench) */

/* the boot's provisioning, in the drive's own register units (servo42d-model §6: 0x9D errors 36000 =
 * 360 deg, time 20.2 ms a unit; 129 deg = 12900, 0.202 s = 10; 0x98 in ms, the drive stops 302.6 ms after) */
#define FW_STALL_ERR 12900
#define FW_F5_RPM 3000 /* the F5 speed field (the bench hunt for the silent F5 hang tried 2500: no change) */
#define FW_STALL_ON 1 /* the drive's own stall guard (0x9D); off it hung as often (2/301 vs ~1/50, bench 2026-11-25: not the cause of the silent F5 hang) */
#define FW_STALL_TIME 10
#define FW_SILENCE_MS 300 /* 0x98 heartbeat ms (off too it hung as often: bench arm nosup 4/208) */
#define FW_WORKMODE 5   /* 0x82: SR_vFOC (servo42d/04, 08) */
#define FW_PID_WRITE 1
#define FW_AUTO35_OFF 0                          /* no host ever had a drive send 0x35 by itself */
#define FW_SUBDIV 0                              /* 0x84 and 0x9B are not written */
#define FW_CURRENT_MA_CAP FW_CURRENT_MA_MAX      /* what a CONFIG may name */
#define FW_ENDLESS 0 /* a crank has an end: the wire carries the angle as it is */
#define FW_ACCEL_SEED 0                          /* the first two TARGETs after an Enable walk in by the slew limit: not checked for acceleration */
/* the check stroke goes toward the middle of the crank's range */
#define FW_PROVE_WAY_OF(i, home, lo, hi) ((home) > ((lo) + (hi)) / 2 ? -1.0 : 1.0)  /* the boot writes 0x96 (FW_KP) */
#define FW_CURRENT_MA_DEFAULT 3000 /* what a drive's flash holds: the sim's, until a CONFIG says another (host/base/currents.py CURRENT_DEFAULT) */
#define FW_KP 1024         /* 0x96 vFOC [Kp, Ki, Kd, Kv] = [1024, 0, 0, 0] (lessons B) */

/* what a TARGET may ask: each crank's range of the motion_space JSON (certified poses, +-10 deg,
 * mirrored by the legs' symmetry), copied here by hand whenever `npm run space` changes that range
 * (tests/test_g474c_admit.py compares) */
#define FW_Q_LO_EVEN (-2.36990)  /* legs 0 2 4: [-135.785, 115.138] deg */
#define FW_Q_HI_EVEN (2.00954)
/* the gearbox's ratio N and the motor-speed cap: the core's copies of rig JSON gearbox.ratio and
 * hwc/motor/emu/servo.py RPM_MAX (tests/test_fw_pins.py, tests/test_rpm_cap.py pin them) */
#define FW_RATIO 16.0
#define FW_RPM_MAX 2500.0
/* crank acceleration ceiling (host/safety/accel.py A_LIM, pinned by tests/test_fw_pins.py): the
 * belt clamp slips from 6,000 deg/s^2, 5,000 ran clean */
#define FW_ACCEL_LIM 5000.0
#define FW_ACCEL_LIM_OF(i) FW_ACCEL_LIM /* one limit: every leg is the same drive train */
/* |whole turns| a CONFIG or ORIGIN may name (the full space spans -6.2..+3.8 turns) */
#define FW_MAX_TURNS 40

/* what the core asks per drive: here every leg has the same gear and thresholds, the odd ones mirrored.
 * (c: where the leg's F5 coordinate is 0, crank rad; this machine's range does not depend on it) */
#define FW_RATIO_OF(i) FW_RATIO
#define FW_Q_LO_OF(i, c) ((i) % 2 ? -FW_Q_HI_EVEN : FW_Q_LO_EVEN)
#define FW_Q_HI_OF(i, c) ((i) % 2 ? -FW_Q_LO_EVEN : FW_Q_HI_EVEN)
#define FW_FOLLOW_MOVE_OF(i) FW_FOLLOW_MOVE
#define FW_FOLLOW_SPAN_OF(i) FW_FOLLOW_SPAN
#define FW_PROVE_DEG_OF(i) FW_PROVE_DEG
#define FW_PROVE_LAG_OF(i) FW_PROVE_LAG
#define FW_JUMP_TOL_OF(i) FW_JUMP_TOL

#define FW_CANBITS_CONST 0 /* the frame-length tables (fw_canbits.c): in RAM, built at start */
#endif
