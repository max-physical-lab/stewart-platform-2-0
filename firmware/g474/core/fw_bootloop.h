/* The boot-loop breaker (#808 follow-up): a chip that resets again and again before it is healthy (a fault in the init, a watchdog reset the image brings on
 * itself) is sent into the ROM's USB DFU by itself after FW_BOOTLOOP_N resets in a row, so a bad image is flashed over with no person at the board (the J3 jumper
 * stays the last resort, not the way). Plain C: the counter lives in a backup register the port owns (firmware/g474/src/usb_link.c dfu_if_asked reads it at the top of main and
 * firmware/g474/src/main.c clears it once the main loop has run FW_BOOTLOOP_OK_S); this is the one place the rule is written.
 *
 * What counts: a reset by the watchdog (a hard fault ends in hal_halt, which starts the IWDG; a stalled main loop and a refused clock/CAN init end there too).
 * What clears the count: any other reset cause (power-on, the pin, a requested software reset: a person or the host did it), a DFU request (it is its own register
 * value), and a healthy run. The stored word is a tag (0xB1) in the top byte and the count below it, so a register at power-up (random without VBAT) or holding the DFU
 * magic (0xDF0DF0A5) is a count of zero. */
#ifndef FW_BOOTLOOP_H
#define FW_BOOTLOOP_H
#include <stdbool.h>
#include <stdint.h>

#include "fw_app.h"

#define FW_BOOTLOOP_N 5      /* watchdog resets in a row before the chip goes to the ROM's DFU (the first reset after the IWDG's reset period of ~0.5 s: ~3 s to DFU) */
#define FW_BOOTLOOP_OK_S 3.0 /* seconds the main loop must run for the boot to count as healthy (the count is cleared then) */
#define FW_BOOTLOOP_TAG 0xB1000000U

/* The stored word for this boot, from the last one and why the chip reset; `*dfu` is true when this is the FW_BOOTLOOP_N-th reset in a row (the word is then 0). */
uint32_t fw_bootloop_next(uint32_t stored, fw_reset cause, bool *dfu);
/* Whether a board with a USB deadman (board.h BOARD_USB_DEADMAN_S) arms it on this boot: not after a real power-on, where the host computer may still be starting and a
 * board gone to DFU stays there. After a flash it is armed whatever the flags still say: the ROM's "leave" resets by software, or jumps with its own memory mapped at 0. */
bool fw_usb_deadman(bool power_on, bool software_reset, bool from_rom);
/* The resets in a row the stored word says (0 when it holds none). */
unsigned fw_bootloop_count(uint32_t stored);
#endif
