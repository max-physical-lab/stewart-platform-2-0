/* A command for a board this machine does not have is refused with the reason (fw_app.c). */
#include <string.h>

#include "ut.h"
#include "ut_app_fix.h"

#if !FW_SUPPLY_SWITCH && !FW_FAN && !FW_LIGHT
static void refused(uint8_t type, int level_bytes, const char *why) {
    uint8_t b[8] = {type, 7, 0, 1, 0};
    ua_start_link(FW_RESET_POWER, false, false);
    ua_send(10.0, b, (size_t)(3 + level_bytes), false);
    CHECK(ua_reply_is(0, 7, false, why));
}

void ut_boards(void) {
    refused(WT_MPWR, 1, "motor power: no supply switch on this machine");
    refused(WT_FAN, 2, "fan: no fan on this machine");
    refused(WT_LIGHT, 2, "light: no lamp on this machine");
}
#else
UT_NOT_RUN(ut_boards, "a board without supply switch, fan and lamp")
#endif
