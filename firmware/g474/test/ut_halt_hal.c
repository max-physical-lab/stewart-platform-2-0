/* firmware/g474/src/hal_halt.c on the host against a mock IWDG (#651, #892, #834): arming writes the 512 ms period (PR /4, RLR 0xFFF) whatever an earlier owner of the dog left (the ROM's DFU
 * leaves /256, a 32.8 s dog) and ends with the start key. hal_halt itself spins forever and is not called; tests/test_g474_halt.py checks that no other init-time halt remains in src/
 * and the order of the keys. */
#include "ut.h"

#define HAL_HALT_HOST_TEST
#include "../src/hal_halt.c"

IWDG_TypeDef mock_iwdg;

static void arming_sets_the_period_and_ends_with_the_start_key(void) {
    mock_iwdg.KR = 0;
    mock_iwdg.PR = 6U; /* what the ROM's bootloader left: /256 */
    mock_iwdg.RLR = 0xFFFU;
    mock_iwdg.SR = 0;
    hal_dog_arm();
    CHECK(mock_iwdg.KR == 0xAAAAU); /* the last key: the counter reloaded with the period just written */
    CHECK(mock_iwdg.PR == 0U && mock_iwdg.RLR == 0xFFFU);
    mock_iwdg.SR = 3U; /* a status that never clears: the waits are bounded, the writes are still made */
    mock_iwdg.KR = 0;
    mock_iwdg.PR = 6U;
    hal_dog_arm();
    CHECK(mock_iwdg.PR == 0U && mock_iwdg.RLR == 0xFFFU);
}

static void the_inits_dog_is_eight_seconds_and_started(void) { /* #834: /64 over 32 kHz, RLR 0xFFF = 8.2 s; the halt's /4 stays 512 ms */
    mock_iwdg.KR = 0;
    mock_iwdg.PR = 6U;
    mock_iwdg.RLR = 0U;
    mock_iwdg.SR = 0;
    hal_dog_boot();
    CHECK(mock_iwdg.KR == 0xAAAAU);
    CHECK(mock_iwdg.PR == 4U && mock_iwdg.RLR == 0xFFFU);
    hal_dog_arm();
    CHECK(mock_iwdg.PR == 0U && mock_iwdg.RLR == 0xFFFU);
}

void ut_halt_hal(void) {
    arming_sets_the_period_and_ends_with_the_start_key();
    the_inits_dog_is_eight_seconds_and_started();
}
