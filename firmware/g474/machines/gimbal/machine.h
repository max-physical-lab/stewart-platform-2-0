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

/* gear: pan 6:1 (physically confirmed), tilt a 15:60 pair (measured); pan-tilt-gimbal 4f7028d motion/axis_calibration.py */
#define FW_RATIO_OF(i) ((i) ? 4.0 : 6.0)

/* SR_CLOSE's documented ceiling (docs/hardware/servo42d/02-specs-and-modes.md), the gimbal's command cap too (pan-tilt-gimbal
 * 4f7028d tools/control_runtime config); the load has not been measured at it. The F5 field is motor rpm at 16/32/64
 * subdivisions and rpm x 16 / subdivision otherwise (same document); these drives' subdivision is not provisioned */
#define FW_RPM_MAX 1500.0
#define FW_F5_RPM 1500
/* deg/s^2 of the output: pan-tilt-gimbal 4f7028d motion/axis_profiles.py DEFAULT_MAX_ACCELERATION_DPS2, "simply very large"
 * there; not measured */
#define FW_ACCEL_LIM 100000.0

/* no end stop and no software range: the only bound is the F5 coordinate's signed 24 bits (+-511.99 motor turns of 16384 counts
 * around the drive's zero, c). 511 keeps the rounding inside it. A CONFIG's turns are motor turns */
#define FW_F5_TURNS 511.0
#define FW_MAX_TURNS 511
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
#define FW_JUMP_TOL_OF(i) (0.1392 / FW_RATIO_OF(i))  /* motor rad of a read's jump that is still noise; a guess, the read noise is not measured */
#define FW_JUMP_MARGIN 2.0                           /* not measured */

/* the boot's provisioning, in the drive's register units */
#define FW_STALL_ERR 12900 /* 129 motor deg: over 3x the steady lag estimated at 1500 rpm from the vFOC fit; SR_CLOSE's lag is not measured */
#define FW_STALL_ON 1
#define FW_STALL_TIME 10
#define FW_SILENCE_MS 300
#define FW_WORKMODE 4 /* 0x82: SR_CLOSE, steadier than SR_vFOC on pan at low speed (pan-tilt-gimbal 4f7028d docs/gimbal-can.md; tilt not compared) */
#define FW_PID_WRITE 0 /* 0x96 is not written: the factory's values stay */
#define FW_CURRENT_MA_DEFAULT 1600 /* the gimbal's working current (the migration brief); not measured as a torque need */

#endif
