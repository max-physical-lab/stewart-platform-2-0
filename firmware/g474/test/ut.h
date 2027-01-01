/* A few lines of unit-test framework: CHECK counts a failure and says where; each ut_*.c with checks has one function that
 * runs them (ut_powerup_fix.c is the power-up fixture: its check runs inside the tests that call it); ut_main.c calls them all and exits non-zero on any failure. */
#ifndef UT_H
#define UT_H
#include <stdio.h>

extern int ut_failures, ut_checks, ut_not_run;

/* a suite whose condition on the machine does not hold: counted and said, never silently absent */
#define UT_NOT_RUN(fn, needs) \
    void fn(void) { \
        ut_not_run++; \
        printf("%s: not run on this machine: needs " needs "\n", #fn); \
    }

#define CHECK(cond) \
    do { \
        ut_checks++; \
        if (!(cond)) { \
            ut_failures++; \
            printf("%s:%d: CHECK(%s) failed\n", __FILE__, __LINE__, #cond); \
        } \
    } while (0)

#define CHECK_BYTES(a, b, n) CHECK(memcmp((a), (b), (n)) == 0)

void ut_boards(void);
void ut_codec(void);
void ut_wire(void);
void ut_config(void);
void ut_core(void);
void ut_buserr(void);
void ut_boot(void);
void ut_admit(void);
void ut_qok(void);
void ut_stop(void);
void ut_silent(void);
void ut_follow_diag(void);
void ut_diag_record(void);
void ut_read_age(void);
void ut_fuzz(void);
void ut_reboot(void);
void ut_powerup(void);
void ut_powerup_legs(void);
void ut_faulttext(void);
void ut_bus(void);
void ut_canbits(void);
void ut_dcmp(void);
void ut_continuity(void);
void ut_turnpick(void);
void ut_enable_turn(void);
void ut_held(void);
void ut_playout(void);
void ut_diag(void);
void ut_app(void);
void ut_ctl(void);
void ut_ping(void);
void ut_fan(void);
void ut_pwm_hal(void);
void ut_dblops(void);
void ut_mpwr(void);
void ut_mpwr_hal(void);
void ut_halt_hal(void);
void ut_bootloop(void);
void ut_bootdrill(void);
void ut_isr(void);
void ut_probe(void);
void ut_accel_spacing(void);
void ut_prove(void);
void ut_clear(void);
#endif
