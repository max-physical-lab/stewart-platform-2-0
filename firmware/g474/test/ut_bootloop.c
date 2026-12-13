/* The boot-loop breaker (firmware/g474/core/fw_bootloop.c): N watchdog resets in a row go to DFU, anything else clears the count, a register that holds no count
 * (power-up garbage, the DFU magic) is a count of zero, and a count never reaches N without N consecutive watchdog resets. */
#include "fw_bootloop.h"
#include "ut.h"

static uint32_t reset_n(uint32_t stored, int times, fw_reset cause, bool *dfu_any) {
    for (int i = 0; i < times; i++) {
        bool dfu;
        stored = fw_bootloop_next(stored, cause, &dfu);
        if (dfu) *dfu_any = true;
    }
    return stored;
}

void ut_bootloop(void) {
    bool dfu = false;
    uint32_t w = reset_n(0, FW_BOOTLOOP_N - 1, FW_RESET_WATCHDOG, &dfu);
    CHECK(!dfu && fw_bootloop_count(w) == FW_BOOTLOOP_N - 1);
    w = fw_bootloop_next(w, FW_RESET_WATCHDOG, &dfu);
    CHECK(dfu && w == 0); /* the N-th in a row: DFU, and the word is cleared (the chip comes back from the ROM with none) */

    for (fw_reset c = FW_RESET_POWER; c <= FW_RESET_LOWPOWER; c++) { /* any cause but the watchdog's clears it, the count is not carried across */
        if (c == FW_RESET_WATCHDOG) continue;
        dfu = false;
        w = reset_n(0, FW_BOOTLOOP_N - 1, FW_RESET_WATCHDOG, &dfu);
        w = fw_bootloop_next(w, c, &dfu);
        CHECK(!dfu && w == 0);
        w = reset_n(w, FW_BOOTLOOP_N - 1, FW_RESET_WATCHDOG, &dfu);
        CHECK(!dfu); /* a person's reset in the middle starts the count again: N-1 more is still not N */
    }

    dfu = false;
    uint32_t garbage[] = {0xDF0DF0A5U, 0xFFFFFFFFU, 0x12345678U, 0xB2000003U, 0x00B10003U}; /* the DFU magic, noise, a near-miss tag: all a count of zero */
    for (unsigned i = 0; i < sizeof garbage / sizeof garbage[0]; i++) {
        CHECK(fw_bootloop_count(garbage[i]) == 0);
        w = fw_bootloop_next(garbage[i], FW_RESET_WATCHDOG, &dfu);
        CHECK(!dfu && fw_bootloop_count(w) == 1);
    }

    dfu = false; /* a healthy run clears the word to 0 (firmware/g474/src/main.c): the next loop starts from nothing; N-1 more resets are again not DFU */
    w = reset_n(0, FW_BOOTLOOP_N - 1, FW_RESET_WATCHDOG, &dfu);
    w = 0;
    w = reset_n(w, FW_BOOTLOOP_N - 1, FW_RESET_WATCHDOG, &dfu);
    CHECK(!dfu);

    dfu = false; /* a count at the top of the byte (a corrupted register): no wrap, no DFU on the first reset except by the rule */
    w = fw_bootloop_next(FW_BOOTLOOP_TAG | 0xFFU, FW_RESET_WATCHDOG, &dfu);
    CHECK(dfu); /* (255 + 1 >= N) */
}
