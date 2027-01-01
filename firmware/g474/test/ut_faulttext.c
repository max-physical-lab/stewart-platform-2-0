/* The texts the core writes for a power-up and for a fault: the console's `U` line (fw_log_up: ms after the switch-on, a long's whole range) and
 * the fault text, which keeps its newest causes and an ambiguous leg when it is full (fw_say). Split from ut_powerup.c (#544). */
#include "fw_cfg.h"
#include "ut.h"
#if FW_N == 6
#include <string.h>

#include "fw_log.h"
#include "ut.h"
#include "ut_world.h"

static uw w;

static void the_console_line_of_a_power_up_holds_a_time_past_a_long(void) { /* (a long is 32 bits on the G474: 2^31 ms is 24.8 days of uptime) */
    char line[64];
    fw_log_up(line, sizeof line, 2, 0.79, NAN, 3.0e6, 1);
    CHECK(strcmp(line, "U 2 790 -1 2147483647 1\n") == 0);
    fw_log_up(line, sizeof line, 5, -3.0e6, 1.03, 3.03, 0);
    CHECK(strcmp(line, "U 5 -2147483647 1030 3030 0\n") == 0);
}

static void a_full_fault_text_drops_its_oldest_causes_and_keeps_an_ambiguous_leg_and_the_newest(void) {
    /* the lane of #508 needs "leg N ambiguous: ..." in the text; older causes of other kinds filled FW_FAULT_LEN first and the newest cause was lost */
    uw_init(&w);
    char m[FW_FAULT_LEN];
    snprintf(m, sizeof m, "leg 2 ambiguous: \xce\x94+9.7 deg from the last angle (over 25%% of a turn): no crank angle, CONFIG its q_ref, reboot it");
    fw_say(&w.f, "enable: legs [0, 1, 2, 3, 4, 5] did not take F3 1");
    fw_say(&w.f, m);
    fw_say(&w.f, "release: legs [0, 1, 2, 3, 4, 5] refused F3 0 (still running)");
    fw_say(&w.f, "leg 4: turn 1 by continuity, window 0");
    CHECK(strlen(w.f.fault) < FW_FAULT_LEN);
    CHECK(strstr(w.f.fault, m) != NULL); /* the ambiguous leg stays while older causes of another kind go */
    CHECK(strstr(w.f.fault, "leg 4: turn 1 by continuity, window 0") != NULL);  /* and the newest is there */
    CHECK(strstr(w.f.fault, "did not take F3 1") == NULL);                      /* the oldest went */
    size_t n = strlen(w.f.fault);
    fw_say(&w.f, "leg 4: turn 1 by continuity, window 0"); /* a cause already said is not added again */
    CHECK(strlen(w.f.fault) == n);
}

static void legs_that_fail_for_one_reason_are_one_cause_that_names_all_of_them(void) { /* #679: six legs' "no reply", one by one, cut the last */
    static const int ORDER[FW_N] = {0, 2, 4, 3, 1, 5};
    uw_init(&w);
    for (int i = 0; i < FW_N; i++) {
        char t[64];
        snprintf(t, sizeof t, "legs [%d]: no reply 3\xc3\x97 150 ms (\xc2\xa7" "6)", ORDER[i]);
        fw_say(&w.f, t);
        if (i == 1) fw_say(&w.f, "host silent for 250 ms");
    }
    CHECK(strcmp(w.f.fault, "host silent for 250 ms; legs [0, 1, 2, 3, 4, 5]: no reply 3\xc3\x97 150 ms (\xc2\xa7" "6)") == 0);
    size_t n = strlen(w.f.fault);
    fw_say(&w.f, "legs [1, 5]: no reply 3\xc3\x97 150 ms (\xc2\xa7" "6)"); /* already among them */
    CHECK(strlen(w.f.fault) == n);
    fw_say(&w.f, "legs [1]: did not re-enable after 0x3D"); /* another reason stays its own cause */
    CHECK(strstr(w.f.fault, "; legs [1]: did not re-enable after 0x3D") != NULL && strstr(w.f.fault, "legs [0, 1, 2, 3, 4, 5]: no reply") != NULL);
}

void ut_faulttext(void) {
    the_console_line_of_a_power_up_holds_a_time_past_a_long();
    a_full_fault_text_drops_its_oldest_causes_and_keeps_an_ambiguous_leg_and_the_newest();
    legs_that_fail_for_one_reason_are_one_cause_that_names_all_of_them();
}
#else
UT_NOT_RUN(ut_faulttext, "six legs (the Stewart's numbers)")
#endif
