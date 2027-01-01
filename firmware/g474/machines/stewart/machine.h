/* The Stewart machine's facts: six drives on two buses, the 16:1 belt drive, the certified crank
 * envelope and the fan, lamp, supply switch and ESP link this machine has. One header per machine,
 * chosen by the include path (platformio.ini, the Makefile); core/fw_cfg.h includes it as "machine.h"
 * and keeps what is a fact of the drive, the bus or the delivery. Values are the bench's and the rig's,
 * each one's owner named at its definition; Python reads them through host/base/fwcfg.py. */
#ifndef MACHINE_H
#define MACHINE_H

#define FW_N 6  /* drives (legs) */
#define FW_NB 2      /* CAN buses: legs {0,1,2} {3,4,5} (hw/can.py BUSES) */
#define FW_PER_BUS 3 /* drives on a bus (drive ids 1-3 on bus 0, 4-6 on bus 1: fw_config.c) */

/* the cooling fan's measured run window (operator 2026-11-14: under 11 % duty it does nothing and it
 * saturates near 18 %; fw_cfg.h's old fan block): the wire's level (0-FW_FAN_LEVEL_MAX, per mille of
 * the window) is 0 = off and anything above it FW_FAN_PM_LO..FW_FAN_PM_HI per mille of the period,
 * and a start from off to a duty under FW_FAN_KICK_PM runs FW_FAN_KICK_PM for FW_FAN_KICK_S first */
#define FW_FAN_LEVEL_MAX 1000 /* the wire's level: 1000 = the top of the window */
#define FW_LIGHT_LEVEL_MAX 1000 /* the lamp's level: its duty per mille of the period (fw_wire.h LIGHT) */
#define FW_FAN_PM_LO 110      /* duty per mille at the smallest level above 0 */
#define FW_FAN_PM_HI 180      /* duty per mille at level FW_FAN_LEVEL_MAX */
#define FW_FAN_KICK_PM 160
#define FW_FAN_KICK_S 1.0
/* the motor supply's switch off-dwell: ASSUMED, not measured (the supply's bulk capacitance must have
 * discharged, and the drives must be off, before the next power-on; bench item: scope the 24 V rail) */
#define FW_MPWR_DWELL_S 3.0

/* the follow check's thresholds, crank deg for this machine's 16:1 belt (fw_reads.c: a drive whose
 * read has not moved FW_FOLLOW_MOVE for FW_FOLLOW_WIN while the F5s sent to it moved FW_FOLLOW_SPAN
 * is not following them; bench bounds in the old fw_cfg.h block: a healthy drive left at most
 * 0.215 deg unanswered, 2.0 deg of crank cost 2 mm of pose) */
#define FW_FOLLOW_MOVE 0.25 /* crank deg: the read moved less than this = not moving */
#define FW_FOLLOW_SPAN 0.5 /* crank deg (= 2 x FW_FOLLOW_MOVE; a plain number: host/base/fwcfg.py reads it) */
/* the check stroke of an Enable (fw_prove.c, #341): 2.7 mm of height at home, over what a sound
 * drive lags (at most 0.22 deg in 990 000 reads); the stroke is long and slow enough that the
 * one-phase model (hw/drive.py phase_off) gets over the limit in all but 0.007 % of cases tried */
#define FW_PROVE_DEG 1.0 /* crank deg, one way */
#define FW_PROVE_T 1.5   /* s, out and back */
#define FW_PROVE_LAG 0.3 /* crank deg behind the target at any read of it */
#define FW_PROVE_TRIES 3 /* legs enabled again in one Enable */
#define FW_JUMP_TOL 0.0087 /* crank rad (0.5 deg): a read's jump is no restart while within the physical bound plus this. A guess pending the bench's measured read noise. */
#define FW_JUMP_MARGIN 2.0 /* x FW_SLEW: the ceiling for a driven crank's overshoot (not measured; a guess pending the bench) */

/* the boot's provisioning, in the drive's own register units (servo42d-model §6) */
#define FW_STALL_ERR 12900
#define FW_F5_RPM 3000 /* the F5 speed field (the bench hunt for the silent F5 hang tried 2500: no change) */
#define FW_STALL_ON 1 /* the drive's own stall guard (0x9D) */
#define FW_STALL_TIME 10
#define FW_SILENCE_MS 300 /* 0x98 heartbeat ms */
#define FW_F5_ACC 0 /* the F5 acc field: 0 = the reference jumps to each target */
#define FW_WORKMODE 5   /* 0x82: SR_vFOC (servo42d/04, 08) */
#define FW_CURRENT_MA_MIN 100  /* 0x83, the no-save form: each drive's working current comes from the host's CONFIG (host/base/currents.py), within */
#define FW_CURRENT_MA_MAX 3000 /* the 42D's own range (servo42d/04: max 3000) */
#define FW_CURRENT_MA_DEFAULT 3000 /* what a drive's flash holds: the sim's, until a CONFIG says another (host/base/currents.py CURRENT_DEFAULT) */
#define FW_KP 1024         /* 0x96 vFOC [Kp, Ki, Kd, Kv] = [1024, 0, 0, 0] (lessons B) */

/* what a TARGET may ask: each crank's range of the motion_space JSON (certified poses, +-10 deg,
 * mirrored by the legs' symmetry), copied here by hand whenever `npm run space` changes that range
 * (tests/test_g474c_admit.py compares) */
#define FW_Q_LO_EVEN (-2.36990)  /* legs 0 2 4: [-135.785, 115.138] deg */
#define FW_Q_HI_EVEN (2.00954)
/* the gearbox's ratio N and the motor-speed cap: the core's copies of rig JSON gearbox.ratio and
 * hw/servo.py RPM_MAX (tests/test_fw_pins.py, tests/test_rpm_cap.py pin them) */
#define FW_RATIO 16.0
#define FW_RPM_MAX 2500.0
/* crank acceleration ceiling (host/safety/accel.py A_LIM, pinned by tests/test_fw_pins.py): the
 * belt clamp slips from 6,000 deg/s^2, 5,000 ran clean */
#define FW_ACCEL_LIM 5000.0
/* |whole turns| a CONFIG or ORIGIN may name (the full space spans -6.2..+3.8 turns) */
#define FW_MAX_TURNS 40

#endif
