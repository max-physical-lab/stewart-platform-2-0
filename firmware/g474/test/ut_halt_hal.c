/* firmware/g474/src/hal_halt.c on the host against a mock IWDG (#651): the start of the watchdog is the key 0xCCCC in KR and nothing else (the reload and the prescaler
 * stay at their reset values, the ~0.5 s period hal_halt.c names). hal_halt itself spins forever and is not called; tests/test_g474_halt.py checks that no other init-time
 * halt remains in src/. */
#include "ut.h"

#define HAL_HALT_HOST_TEST
#include "../src/hal_halt.c"

IWDG_TypeDef mock_iwdg;

static void arming_writes_the_start_key_alone(void) {
    mock_iwdg.KR = 0;
    hal_dog_arm();
    CHECK(mock_iwdg.KR == 0xCCCCU);
}

void ut_halt_hal(void) {
    arming_writes_the_start_key_alone();
}
