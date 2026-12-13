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
 * the drill's boot loop took 35.5 s = 32.8 + 4 x 0.5, #892; watchdog_init met the same register at 6 on 2026-11-25). Key 0x5555 opens the PR and RLR for writing, 0xAAAA reloads the counter
 * with the period just written, 0xCCCC starts a dog that was not running. The wait for the LSI domain to take the values is a bounded count (no timer may be up this early). */
void hal_dog_arm(void) {
    IWDG->KR = 0x5555U;
    IWDG->PR = 0U;      /* /4 over the 32 kHz LSI */
    IWDG->RLR = 0xFFFU; /* 4096 x 4 / 32 kHz = 512 ms */
    for (uint32_t i = 0; i < 1000000U && (IWDG->SR & 3U); i++) { }
    IWDG->KR = 0xAAAAU;
    IWDG->KR = 0xCCCCU;
}

void hal_halt(void) {
    __disable_irq();
    hal_dog_arm();
    for (;;) {
    }
}
