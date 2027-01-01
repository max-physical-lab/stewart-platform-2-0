/* The pan-tilt gimbal's facts: two SERVO42D on one bus (pan, CAN ID 1, leg 0; tilt, CAN ID 2, leg 1), a
 * CANable2 as the controller, no supply switch, fan, lamp or ESP link. "Crank" in the core is the output
 * axis here. Where a number says "not measured", nothing on this machine has confirmed it. */
#ifndef MACHINE_H
#define MACHINE_H

#define FW_N 2
#define FW_NB 1
#define FW_PER_BUS 2
#define FW_DIAG_TEXT_N 2816 /* LOG!'s text: two legs, then the console history in what is left */

#define FW_SUPPLY_SWITCH 0 /* the motor supply is switched by the host computer, not by this board */
#define FW_FAN 0
#define FW_LIGHT 0
#define FW_ESP 0

/* No supply switch: the core cannot know when a drive got its supply, so the boot waits FW_MPWR_UP_S (3.0 s) from each drive's first
 * answer before it writes. Measured on the gimbal 2027-01-02: silent until 0.90 s after its supply, 0x3A first 1 at 1.07 s, the
 * power-up ends at 2.75-2.76 s, so 1.86 s are needed from the first answer (margin 1.1 s). A drive unanswered for FW_BOOT_UP_S from
 * the boot's start is asked by its boot, whose misses fault: longer than the adapter's transceiver takes to come up (3-4 s) */
#define FW_BOOT_UP_S 5.0

/* gear: pan 6:1 (physically confirmed), tilt a 15:60 pair (measured); pan-tilt-gimbal 4f7028d motion/axis_calibration.py */
#define FW_RATIO_OF(i) ((i) ? 4.0 : 6.0)

/* SR_CLOSE's documented ceiling (docs/hardware/servo42d/02-specs-and-modes.md), the gimbal's command cap too (pan-tilt-gimbal
 * 4f7028d tools/control_runtime config); the load has not been measured at it. The F5 field is motor rpm at 16/32/64
 * subdivisions and rpm x 16 / subdivision otherwise (same document); the boot provisions FW_SUBDIV */
#define FW_RPM_MAX 1500.0
#define FW_F5_RPM 1500
/* deg/s^2 of the output. Measured as followed on the real gimbal: tilt 180 deg in T_ref 0.5 s on the 7th-order law, planned peak
 * 5409 (pan-tilt-gimbal 46d0259^ docs/gimbal-motion-control-design.md, real runs of 2026-10-09; the peak is from research_notes
 * motion_profiles.md). Pan was followed only to 1202 in the same runs */
#define FW_ACCEL_LIM 5400.0
#define FW_ACCEL_SEED 1 /* checked from the first TARGET after an Enable, against the held position at rest */

/* no end stop and no software range: the only bound is the F5 coordinate's signed 24 bits (+-511.99 motor turns of 16384 counts
 * around the drive's zero, c). 511 keeps the rounding inside it */
#define FW_F5_TURNS 511.0
#define FW_MAX_TURNS 32000 /* whole motor turns a CONFIG, ORIGIN or q_ref may name: both axes turn endlessly, and the count is an int16 */
#define FW_Q_LO_OF(i, c) ((c) - FW_F5_TURNS * FW_TWO_PI / FW_RATIO_OF(i))
#define FW_Q_HI_OF(i, c) ((c) + FW_F5_TURNS * FW_TWO_PI / FW_RATIO_OF(i))

/* The thresholds below are about the drive and its motor, so they are stated in motor units and divided by each axis' gear.
 * The values are those bench-derived on the Stewart's SERVO42D in SR_vFOC; none is measured on this machine or in SR_CLOSE. */
#define FW_FOLLOW_MOVE_OF(i) (4.0 / FW_RATIO_OF(i))  /* motor deg the read must move to count as moving (a sound drive left at most 3.4) */
#define FW_FOLLOW_SPAN_OF(i) (8.0 / FW_RATIO_OF(i))  /* motor deg the F5s travel before an unmoved read is a fault */
/* the check stroke of an Enable applies: it looks for a drive that came up on one phase, a fault of the drive itself, seen as a
 * slow move that stays behind by up to half an electrical turn (3.6 motor deg) */
#define FW_PROVE_DEG_OF(i) (16.0 / FW_RATIO_OF(i))   /* motor deg, one way */
#define FW_PROVE_LAG_OF(i) (4.8 / FW_RATIO_OF(i))    /* motor deg behind the target at any read */
#define FW_PROVE_T 1.5
/* the range is centred on c, so "toward the middle" would be rounding noise: a constant direction per axis (not measured as the better one) */
#define FW_PROVE_WAY_OF(i, home, lo, hi) ((void)(home), (void)(lo), (void)(hi), 1.0)
#define FW_JUMP_TOL_OF(i) (0.1392 / FW_RATIO_OF(i))  /* motor rad of a read's jump that is still noise; a guess, the read noise is not measured */
#define FW_JUMP_MARGIN 2.0                           /* not measured */

/* the boot's provisioning, in the drive's register units */
#define FW_STALL_ERR 12900 /* 129 motor deg: over 3x the steady lag estimated at 1500 rpm from the vFOC fit; SR_CLOSE's lag is not measured */
#define FW_STALL_ON 1
#define FW_STALL_TIME 10
#define FW_SILENCE_MS 300
#define FW_WORKMODE 4 /* 0x82: SR_CLOSE, steadier than SR_vFOC on pan at low speed (pan-tilt-gimbal 4f7028d docs/gimbal-can.md; tilt not compared) */
#define FW_PID_WRITE 0 /* 0x96 is not written: the factory's values stay */
#define FW_CURRENT_MA_CAP 1600 /* what a CONFIG may name */
#define FW_SUBDIV 16           /* 0x84: the F5 speed field's unit depends on it; read on the real gimbal 2027-01-02: 16 on both */
#define FW_HOLD_CUR 4          /* 0x9B, the holding current's step (4 = 50 %); read on the real gimbal 2027-01-02: 4 on both */
#define FW_CURRENT_MA_DEFAULT 1600 /* the gimbal's working current (the migration brief); not measured as a torque need */

#define FW_CANBITS_CONST 1 /* the frame-length tables (fw_canbits.c): in flash, so that 4.6 KB of the 32 KB RAM stay free */
#endif
