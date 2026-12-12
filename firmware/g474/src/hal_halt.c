/* A boot that cannot go on (the clock or a CAN controller refused to start, #651): the IWDG is started and the chip waits for it. The watchdog proper (hal_stall.c
 * watchdog_init) starts after those inits, so a halt before it was a chip that stayed dead until a power cycle; this one comes back by itself, as a reset every
 * ~0.5 s that tries the inits again (a transient fault, a slow crystal, is a retry; a broken part is a retry loop the console and the host's STATUS show as
 * resets). Drive-safe the whole time: hal_mpwr_init, the first thing main does, held the supply OFF before any init could fail. The IWDG's reset values
 * are the period: prescaler /4 over the 32 kHz LSI, reload 0xFFF = 512 ms; the key 0xCCCC starts it, and nothing here feeds it. */
#ifdef HAL_HALT_HOST_TEST
#include "mock_stm32.h"
#else
#include "hal_port.h"
#endif

void hal_dog_arm(void) { IWDG->KR = 0xCCCCU; }

void hal_halt(void) {
    __disable_irq();
    hal_dog_arm();
    for (;;) {
    }
}
