#include "fw_bootloop.h"

bool fw_usb_deadman(bool power_on, bool software_reset, bool from_rom) { return from_rom || software_reset || !power_on; }

unsigned fw_bootloop_count(uint32_t stored) {
    return (stored & 0xFF000000U) == FW_BOOTLOOP_TAG ? stored & 0xFFU : 0U;
}

uint32_t fw_bootloop_next(uint32_t stored, fw_reset cause, bool *dfu) {
    *dfu = false;
    if (cause != FW_RESET_WATCHDOG) return 0;
    unsigned n = fw_bootloop_count(stored) + 1U;
    if (n >= FW_BOOTLOOP_N) {
        *dfu = true;
        return 0;
    }
    return FW_BOOTLOOP_TAG | n;
}
