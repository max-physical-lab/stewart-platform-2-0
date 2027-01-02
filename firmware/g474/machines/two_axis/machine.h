/* Test fixture for the shared core on two axes (the machine itself: max-physical-lab/pan-tilt-gimbal): two SERVO42D on one bus (pan, CAN ID 1, leg 0; tilt, CAN ID 2, leg 1), a
 * CANable2 as the controller, no fan, lamp or ESP link. The drives' supply is switched by the host computer, which copies the
 * motor supply state this board reports (MPWRST, HEALTH) onto its relay pin: the core rules it as a switched supply. "Crank" in the core is the output
 * axis here. Where a number says "not measured", nothing on this machine has confirmed it. */
#ifndef MACHINE_H
#define MACHINE_H

#define FW_N 2
#define FW_NB 1
#define FW_PER_BUS 2
#define FW_DIAG_TEXT_N 2816 /* LOG!'s text: two legs, then the console history in what is left */

#define FW_FAN 0
#define FW_LIGHT 0
#define FW_ESP 0

/* the off-dwell before the supply may go on again: the Stewart's figure for the same drive; the two-axis machine's rail (a relay of the host's) is not
 * measured */
#define FW_MPWR_DWELL_S 3.0

/* gear: pan 6:1 (physically confirmed), tilt a 15:60 pair (measured); pan-tilt-gimbal 4f7028d motion/axis_calibration.py */
#define FW_RATIO_OF(i) ((i) ? 4.0 : 6.0)

/* FW_F5_RPM is the drive's speed field at SR_CLOSE's documented ceiling (docs/hardware/servo42d/02-specs-and-modes.md); the field is motor
 * rpm at 16/32/64 subdivisions and rpm x 16 / subdivision otherwise (same document); the boot provisions FW_SUBDIV. FW_RPM_MAX is what
 * anything may command, 10 % under it: the drive runs under its field by what the load takes, so a command at the field leaves a lag that
 * only grows until the stall guard trips (#2222). The emulated drive on pan's estimated load runs 71 rpm under, 146 at the top of the
 * estimate, at 19.6 V as at 24 V; no real drive is measured */
#define FW_RPM_MAX 1350.0
#define FW_F5_RPM 1500
/* Both axes turn endlessly: on the wire a position is wrapped to (-pi, pi] of the output, both ways; the board unwraps a TARGET to the
 * value nearest the one before (fw_admit.c) and keeps the whole angle itself */
#define FW_ENDLESS 1

/* deg/s^2 of each output, as followed on the real gimbal (pan-tilt-gimbal 46d0259^ docs/gimbal-motion-control-design.md, runs of
 * 2026-10-09): tilt 180 deg in T_ref 0.5 s on the 7th-order law, planned peak about 5408 (research_notes motion_profiles.md): the limit below allows that move in slightly more than
 * 0.5 s, and no higher one is measured; pan only
 * to 1202 in the same runs. What a plan and a brake use */
#define FW_ACCEL_OF(i) ((i) ? 5400.0 : 1200.0)
/* the guard's trip: the followable value plus what the wire's f32 adds to its second difference. A wrapped position is within
 * [-pi, pi], where an f32 step is 2^-22 rad: each sample is off by half a step, the second difference by four halves over the
 * shortest spacing FW_PLAY_DT squared (437 deg/s^2), whatever the turns */
#define FW_ACCEL_ROUNDING (2.0 * 2.384185791015625e-7 / (FW_PLAY_DT * FW_PLAY_DT) * 180.0 / 3.14159265358979323846)
#define FW_ACCEL_LIM_OF(i) (FW_ACCEL_OF(i) + FW_ACCEL_ROUNDING)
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
#define FW_AUTO35_OFF 1        /* 0x01: these drives were set to send 0x35 by themselves (the retired gimbal host did); the boot turns it off */
#define FW_SUBDIV 16           /* 0x84: the F5 speed field's unit depends on it; read on the real gimbal 2027-01-02: 16 on both */
#define FW_HOLD_CUR 4          /* 0x9B, the holding current's step (4 = 50 %); read on the real gimbal 2027-01-02: 4 on both */
#define FW_CURRENT_MA_DEFAULT 1600 /* the two-axis machine's working current (the migration brief); not measured as a torque need */

#define FW_CANBITS_CONST 1 /* the frame-length tables (fw_canbits.c): in flash, so that 4.6 KB of the 32 KB RAM stay free */
#endif
