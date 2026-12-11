/* The texts the core writes for a power-up and for a fault: the console's `U` line (fw_log_up: ms after the switch-on, a long's whole range) and
 * the fault text, which keeps its newest causes and an ambiguous leg when it is full (fw_say). Split from ut_powerup.c (#544). */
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
    /* the lane of #508 needs "leg N ambiguous: ..." in the text; six legs' "no reply" (and more) filled FW_FAULT_LEN first and the newest cause was lost */
    uw_init_cfg(&w, true);
    char m[FW_FAULT_LEN];
    snprintf(m, sizeof m, "leg 2 ambiguous: \xce\x94+9.7 deg from the last angle (over 25%% of a turn): no crank angle, CONFIG its q_ref, reboot it");
    fw_say(&w.f, "legs [0]: no reply 3\xc3\x97 150 ms (\xc2\xa7" "6)");
    fw_say(&w.f, m);
    for (int i = 1; i < FW_N; i++) {
        char t[64];
        snprintf(t, sizeof t, "legs [%d]: no reply 3\xc3\x97 150 ms (\xc2\xa7" "6)", i);
        fw_say(&w.f, t);
    }
    fw_say(&w.f, "leg 4: turn 1 by continuity, window 0");
    CHECK(strlen(w.f.fault) < FW_FAULT_LEN);
    CHECK(strstr(w.f.fault, m) != NULL); /* the ambiguous leg stays while older causes of another kind go */
    CHECK(strstr(w.f.fault, "leg 4: turn 1 by continuity, window 0") != NULL && strstr(w.f.fault, "legs [5]: no reply") != NULL); /* and the newest are there */
    CHECK(strstr(w.f.fault, "legs [0]: no reply") == NULL); /* the oldest went */
    size_t n = strlen(w.f.fault);
    fw_say(&w.f, "legs [5]: no reply 3\xc3\x97 150 ms (\xc2\xa7" "6)"); /* a cause already said is not added again */
    CHECK(strlen(w.f.fault) == n);
}

void ut_faulttext(void) {
    the_console_line_of_a_power_up_holds_a_time_past_a_long();
    a_full_fault_text_drops_its_oldest_causes_and_keeps_an_ambiguous_leg_and_the_newest();
}
