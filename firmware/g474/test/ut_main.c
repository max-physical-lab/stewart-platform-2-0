#include "ut.h"

int ut_failures, ut_checks, ut_not_run;

int main(void) {
    ut_boards();
    ut_codec();
    ut_wire();
    ut_config();
    ut_core();
    ut_buserr();
    ut_boot();
    ut_admit();
    ut_qok();
    ut_stop();
    ut_silent();
    ut_follow_diag();
    ut_diag_record();
    ut_read_age();
    ut_fuzz();
    ut_reboot();
    ut_bus();
    ut_canbits();
    ut_dcmp();
    ut_continuity();
    ut_turnpick();
    ut_enable_turn();
    ut_held();
    ut_playout();
    ut_diag();
    ut_app();
    ut_ctl();
    ut_ping();
    ut_fan();
    ut_pwm_hal();
    ut_dblops();
    ut_mpwr();
    ut_powerup();
    ut_powerup_legs();
    ut_faulttext();
    ut_mpwr_hal();
    ut_halt_hal();
    ut_bootloop();
    ut_bootdrill();
    ut_isr();
    ut_probe();
    ut_accel_spacing();
    ut_prove();
    ut_clear();
    printf("%d checks, %d failed, %d suites not for this machine\n", ut_checks, ut_failures, ut_not_run);
    return ut_failures ? 1 : 0;
}
