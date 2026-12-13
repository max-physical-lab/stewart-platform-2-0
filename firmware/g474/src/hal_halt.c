/* A boot that cannot go on (the clock or a CAN controller refused to start, #651): the IWDG is started and the chip waits for it. The watchdog proper (hal_stall.c
 * watchdog_init) starts after those inits, so a halt before it was a chip that stayed dead until a power cycle; this one comes back by itself, as a reset every
 * ~0.5 s that tries the inits again (a transient fault, a slow crystal, is a retry; a broken part is a retry loop the console and the host's STATUS show as
 * resets). Drive-safe the whole time: hal_mpwr_init, the first thing main does, held the supply OFF before any init could fail. The IWDG's reset values
 * are the period: prescaler /4 over the 32 kHz LSI, reload 0xFFF = 512 ms, written here whatever an earlier owner of the dog left (hal_dog_arm); nothing here feeds it. */
#ifdef HAL_HALT_HOST_TEST
#include "mock_stm32.h"
#else
#include "hal_port.h"
#endif

/* The period is written, not assumed: a chip that comes from the ROM's DFU (a flash, `leave`) carries the IWDG the bootloader left (prescaler /256, a ~32.8 s dog: measured 2026-12-13,
 * the drill's boot loop took 35.5 s = 32.8 + 4 x 0.5, #892; watchdog_init met the same register at 6 on 2026-11-25). The first fix wrote PR and RLR back to back before the start
 * key and the drill still took 35.95 s (bench 2026-12-13): the dog the ROM left kept its prescaler. So the sequence is the one that held in watchdog_init, which the bench showed works:
 * start first (0xCCCC: the LSI runs, the update flags need it), then 0x5555 (unlock), the prescaler alone and a wait for its flag, the reload alone and a wait for its flag, 0xAAAA (reload
 * the counter with it), and the whole again until both read back, five tries. Every wait is a bounded count (no timer may be up this early). */
static void dog_wait(uint32_t flag) {
    for (uint32_t i = 0; i < 1000000U && (IWDG->SR & flag); i++) { }
}

static void dog_start(uint32_t pr) {
    IWDG->KR = 0xCCCCU;
    for (int tries = 0; tries < 5 && (IWDG->PR != pr || IWDG->RLR != 0xFFFU); tries++) {
        IWDG->KR = 0x5555U;
        IWDG->PR = pr;
        dog_wait(1U); /* PVU */
        IWDG->RLR = 0xFFFU; /* 4096 x prescaler / 32 kHz */
        dog_wait(2U); /* RVU */
        IWDG->KR = 0xAAAAU;
    }
}

void hal_dog_arm(void) { dog_start(0U); } /* /4: 512 ms */

/* The dog for the inits (#834): started right after dfu_if_asked (the ROM bootloader cannot run under a started IWDG, which cannot be stopped, so no earlier) and fed by nobody
 * until watchdog_init takes it over at 50 ms. /64 over 32 kHz = 8.2 s (7.1 s at the LSI's fastest, 37 kHz): a healthy init is tens of milliseconds and the longest HAL wait in it
 * is the 5 s clock-switch timeout, so a healthy boot never meets it; a hang before watchdog_init (a wait without a timeout, an interrupt left masked) is a reset the boot-loop
 * count (firmware/g474/core/fw_bootloop.c) sees: five of them and the board is in DFU. */
void hal_dog_boot(void) {
    dog_start(4U);
}

void hal_halt(void) {
    __disable_irq();
    hal_dog_arm();
    for (;;) {
    }
}
