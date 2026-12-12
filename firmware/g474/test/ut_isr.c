/* firmware/g474/include/hal_isr.h: the interrupt cost arithmetic (the handlers' DWT bracket is the board's; this is what is done with the cycles). */
#include "ut.h"

#include "hal_isr.h"

void ut_isr(void) {
    isr_stat st[ISR_N] = {{0, 0, 0}, {0, 0, 0}, {0, 0, 0}};
    isr_add(&st[0], 1000u);
    isr_add(&st[0], 3000u);
    isr_add(&st[1], 300000u); /* 1171 units of 256: past the 10 bits */
    isr_add(&st[2], 512u);
    CHECK(st[0].n == 2 && st[0].sum == 4000u && st[0].max == 3000u);
    CHECK(isr_sum256(&st[0]) == 15u); /* 4000 / 256 */
    st[0].sum = 5ull << 32; /* a sum past 32 bits: kept whole, the register holds the wrap */
    isr_add(&st[0], 0u);
    CHECK(st[0].sum == 5ull << 32 && isr_sum256(&st[0]) == (uint32_t)((5ull << 32) >> 8));
    CHECK(isr_pack_max(st) == (11u | 1023u << 10 | 2u << 20)); /* 3000>>8 = 11, saturated, 512>>8 = 2 */
    isr_stat z[ISR_N] = {{0, 0, 0}, {0, 0, 0}, {0, 0, 0}};
    CHECK(isr_pack_max(z) == 0u);
}
