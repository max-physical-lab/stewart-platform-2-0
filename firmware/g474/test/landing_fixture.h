/* The landing the turn-pick and continuity tests start from: one value per leg, crank degrees. One definition for every test that uses it (#697).
 * A fixture, not a measurement: the repo holds no record of where these came from, and the live calibration on felix has no homing landing to
 * compare them with (#693). Include after ut_drive.h (FW_N). */
#ifndef LANDING_FIXTURE_H
#define LANDING_FIXTURE_H

static const double LANDING[FW_N] = {9.13, -5.11, -0.98, -3.34, 1.57, -5.12}; /* crank deg */

#endif
