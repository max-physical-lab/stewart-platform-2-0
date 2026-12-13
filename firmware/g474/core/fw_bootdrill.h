/* The boot-loop drill's own escape (env drg_st10_bootdrill only; firmware/g474/src/main.c, firmware/g474/bootdrill.sh): the drill image faults before the USB is up on every
 * boot, so the breaker (firmware/g474/core/fw_bootloop.c) must send the chip into the ROM's DFU after FW_BOOTLOOP_N watchdog resets. If it does not (its counting, the reset flags, the jump),
 * the board must not be left in a loop that only the J3 jumper ends: the drill keeps a count of its own in another backup register and stops faulting after
 * FW_BOOTDRILL_MAX boots, booting normally with the USB up, so the host can read the verdict (the serial port came back first = the breaker failed) and flash a good image.
 * It counts from the raw RCC->CSR flags (not hal_reset_cause: that is part of what the drill tests) and starts again at 1 on any boot that is not a watchdog reset, so a
 * fresh flash always gets the full run. Header only, static inline: no production image contains it. What it does not cover: a backup register that does not survive a
 * watchdog reset (the backup domain keeps its content through every system reset, by the reference manual) and a watchdog reset that sets no flag (the hardware sets one). */
#ifndef FW_BOOTDRILL_H
#define FW_BOOTDRILL_H
#include <stdbool.h>
#include <stdint.h>

#define FW_BOOTDRILL_MAX 8 /* boots that fault before the drill gives up: clearly above FW_BOOTLOOP_N (5), under the host's 15 s (8 x ~0.6 s) */
#define FW_BOOTDRILL_TAG 0xD1000000U

/* The stored word for this boot and whether it faults: `watchdog` is the raw IWDG/WWDG reset flag of this boot, `stored` the register of the last one. */
static inline uint32_t fw_bootdrill_next(uint32_t stored, bool watchdog, bool *trap) {
    uint32_t n = 1;
    if (watchdog && (stored & 0xFF000000U) == FW_BOOTDRILL_TAG && (stored & 0x00FFFFFFU) < 0x00FFFFFFU) n = (stored & 0x00FFFFFFU) + 1U;
    else if (watchdog && (stored & 0xFF000000U) == FW_BOOTDRILL_TAG) n = 0x00FFFFFFU; /* saturate: never wraps back into the faulting range */
    *trap = n <= FW_BOOTDRILL_MAX;
    return FW_BOOTDRILL_TAG | n;
}
#endif
