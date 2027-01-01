/* The boot-loop breaker (firmware/g474/core/fw_bootloop.c): N watchdog resets in a row go to DFU, anything else clears the count, a register that holds no count
 * (power-up garbage, the DFU magic) is a count of zero, and a count never reaches N without N consecutive watchdog resets. */
#include "fw_bootdrill.h"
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
    CHECK(!fw_usb_deadman(true, false, false));                                         /* a power-on: the host may still be starting */
    CHECK(fw_usb_deadman(false, true, false) && fw_usb_deadman(false, false, false));   /* a reset */
    CHECK(fw_usb_deadman(true, false, true) && fw_usb_deadman(true, true, false));      /* a flash over BOOT: the ROM's leave after a power-on */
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

/* The drill's own escape (firmware/g474/core/fw_bootdrill.h): FW_BOOTDRILL_MAX faulting boots in a row of watchdog resets, then a normal one; any other cause starts it again; garbage is a fresh start. */
void ut_bootdrill(void) {
    bool trap;
    uint32_t w = fw_bootdrill_next(0x12345678U, false, &trap); /* a fresh flash: power-up garbage, a non-watchdog boot */
    CHECK(trap && w == (FW_BOOTDRILL_TAG | 1U));
    for (unsigned i = 2; i <= FW_BOOTDRILL_MAX; i++) {
        w = fw_bootdrill_next(w, true, &trap);
        CHECK(trap && w == (FW_BOOTDRILL_TAG | i));
    }
    w = fw_bootdrill_next(w, true, &trap);
    CHECK(!trap); /* the (MAX+1)-th boot in a row boots normally */
    for (int i = 0; i < 3; i++) {
        w = fw_bootdrill_next(w, true, &trap);
        CHECK(!trap); /* and keeps doing so on later watchdog resets */
    }
    w = fw_bootdrill_next(w, false, &trap);
    CHECK(trap && w == (FW_BOOTDRILL_TAG | 1U)); /* a power-on, the pin or the ROM's leave starts the run again */
    CHECK(FW_BOOTDRILL_MAX > FW_BOOTLOOP_N + 2); /* clearly above the breaker's N: only a failed breaker reaches the drill's own limit */
    w = fw_bootdrill_next(FW_BOOTDRILL_TAG | 0x00FFFFFFU, true, &trap);
    CHECK(!trap && w == (FW_BOOTDRILL_TAG | 0x00FFFFFFU)); /* saturates, never wraps into the faulting range */
    w = fw_bootdrill_next(0xDF0DF0A5U, true, &trap); /* the DFU magic or another tag with a watchdog flag: a fresh count */
    CHECK(trap && w == (FW_BOOTDRILL_TAG | 1U));
}
