/* The scripted power-up of the six drives, shared by the power-up tests (ut_powerup.c: the boot after the switch; ut_powerup_legs.c: one leg's
 * failure and the wiring told during a power-up). Definitions: ut_powerup_fix.c. */
#ifndef UT_POWERUP_FIX_H
#define UT_POWERUP_FIX_H
#include "ut_drive.h"

#define UP_END 1.46          /* s from a drive's saying enabled to its power-up's end (the bench: 1.44-1.46; the longest) */
#define UP_END_0 1.70        /* s from the first answer of a drive that does not say enabled to its power-up's end (the bench: first acknowledge 0.79 s, end 2.4925 s) */
#define BOOTED (FW_UP_READY + 0.4) /* s after the last drive said enabled by which every leg has its origin (the wait, the F3 0 and its settle, the boot) */

extern uw pu_w;
extern ubus pu_b;
extern double pu_t_on;
extern double pu_ans[FW_N], pu_en[FW_N], pu_rdy[FW_N], pu_gone[FW_N];
extern int pu_hush_leg;
extern double pu_hush[2];
extern bool pu_said_en[FW_N], pu_up_done[FW_N], pu_powering[FW_N];
extern int pu_wrote_enabled, pu_wrote_early;

void pu_run(double until);                /* the core and the drives, 0.1 ms steps, from pu_w.now to until */
int pu_sent(int leg, int code);           /* frames of that first byte the drive of leg was sent */
void pu_unpowered(void);                  /* a G474 that reset: its switch is off, no drive answers; the core is run once */
void pu_switch_on(void);                  /* the switch goes on now: every drive starts its power-up at its own times */
double pu_last_en(void);                  /* s after the switch the last drive said enabled */
void pu_staggered(void);                  /* six drives, each at its own time */

#endif
