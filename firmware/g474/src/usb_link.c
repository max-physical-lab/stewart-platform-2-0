/* The host's commands on the USB link that are the chip's and not the core's: DFU! (into the ROM's bootloader), LOG! (the console's
 * history and the load statistics as text), and in the diagnosis envs TRC!, PRF!, HNG!, STV<n>!; then the bytes on to the core. */
#include <math.h>
#include <stdio.h>

#include "app_priv.h"
#include "hal_port.h"

/* Into the ROM's USB DFU without the BOOT0 jumper (flash.sh): the host writes "DFU!\n" to the link while the machine is off or in
 * fault (nothing is being moved); the chip resets with a magic in a backup register and main() jumps to the ROM before anything
 * else starts (the watchdog included: it is not running yet, the ROM would not refresh it). */
#define DFU_MAGIC 0xDF0DF0A5U
static const char DFU_WORD[] = "DFU!\n";
static const char LOG_WORD[] = "LOG!\n";
#ifdef HAL_TRACE
static const char TRC_WORD[] = "TRC!\n";
#endif
#ifdef HAL_PROF
/* the watchdog's drills (bench: env drg_st10_prof only, with the drives off): HNG! spins in the interrupt (the dog must reset the chip in ~50 ms),
 * STV<n>! starves the main loop n * 100 ms with the interrupts running (under BOARD_STARVE_MS no reset, over it a reset) */
static const char HNG_WORD[] = "HNG!\n";
volatile uint32_t starve_req_ms;
#endif
#ifdef HAL_PRF
static const char PRF_WORD[] = "PRF!\n";
#endif
size_t hal_console_history(char *out, size_t max);
static uint32_t usb_n, usb_max; /* a USB packet in (the OTG interrupt: the OUT endpoint NAKs the host's write until it returns): count, worst cycles; LOG! prints them */

void dfu_if_asked(void) {
    __HAL_RCC_RTCAPB_CLK_ENABLE();
    if (TAMP->BKP0R != DFU_MAGIC) return;
    __HAL_RCC_PWR_CLK_ENABLE();
    HAL_PWR_EnableBkUpAccess();
    TAMP->BKP0R = 0;
    __HAL_RCC_SYSCFG_CLK_ENABLE();
    __HAL_SYSCFG_REMAPMEMORY_SYSTEMFLASH();
    const uint32_t *rom = (const uint32_t *)0x1FFF0000U; /* AN2606 */
    __set_MSP(rom[0]);
    ((void (*)(void))rom[1])();
}

static void dfu_watch(const uint8_t *p, size_t n) {
    static size_t at, lat;
#ifdef HAL_TRACE
    static size_t trc;
#endif
#ifdef HAL_PRF
    static size_t prf;
#endif
#ifdef HAL_PROF
    static size_t hng;
#endif
    for (size_t i = 0; i < n; i++) {
#ifdef HAL_TRACE
        trc = p[i] == (uint8_t)TRC_WORD[trc] ? trc + 1 : (p[i] == (uint8_t)TRC_WORD[0] ? 1 : 0);
        if (trc == sizeof TRC_WORD - 1) {
            trc = 0;
            hal_trace_dump_start();
        }
#endif
#ifdef HAL_PRF
        prf = p[i] == (uint8_t)PRF_WORD[prf] ? prf + 1 : (p[i] == (uint8_t)PRF_WORD[0] ? 1 : 0);
        if (prf == sizeof PRF_WORD - 1) {
            prf = 0;
            prof_dump();
        }
#endif
#ifdef HAL_PROF
        hng = p[i] == (uint8_t)HNG_WORD[hng] ? hng + 1 : (p[i] == (uint8_t)HNG_WORD[0] ? 1 : 0);
        if (hng == sizeof HNG_WORD - 1) for (;;) { }
        if (p[i] == 'H' && i + 3 < n && p[i + 1] == 'N' && p[i + 2] == 'G' && p[i + 3] >= '1' && p[i + 3] <= '9') { /* HNG<n>: the interrupt is busy n * 10 ms, then goes on */
            uint32_t c0 = DWT->CYCCNT, ms = (uint32_t)(p[i + 3] - 0x30) * 10U;
            while ((DWT->CYCCNT - c0) < ms * (BOARD_SYSCLK_HZ / 1000U)) { }
        }
        if (p[i] == 'S' && i + 3 < n && p[i + 1] == 'T' && p[i + 2] == 'V' && p[i + 3] >= '1' && p[i + 3] <= '9') starve_req_ms = (uint32_t)(p[i + 3] - '0') * 100U;
#endif
        lat = p[i] == (uint8_t)LOG_WORD[lat] ? lat + 1 : (p[i] == (uint8_t)LOG_WORD[0] ? 1 : 0);
        if (lat == sizeof LOG_WORD - 1) { /* the console's last lines (S, A, X: TEC, errors, given-up requests) as text on the link */
            static char text[2816];
            lat = 0;
            size_t m = (size_t)snprintf(text, sizeof text, "N %s|reset=%d\nM %s\nP tick n=%lu avg=%lu max=%lu rx n=%lu avg=%lu max=%lu usb n=%lu max=%lu (cycles; 170 MHz) cpu: %lu of %lu ON samples (1 kHz) in an interrupt handler, main loop starved 30 ms or more: %lu times, longest %lu ms, iwdg pr=%lu rlr=%lu\n", boot_note, (int)boot_reset, boot_note2,
                                    (unsigned long)prof_n[0], (unsigned long)(prof_sum[0] / (prof_n[0] ? prof_n[0] : 1)), (unsigned long)prof_max[0],
                                    (unsigned long)prof_n[1], (unsigned long)(prof_sum[1] / (prof_n[1] ? prof_n[1] : 1)), (unsigned long)prof_max[1], (unsigned long)usb_n, (unsigned long)usb_max, (unsigned long)prof_irq, (unsigned long)prof_total, (unsigned long)starve_n, (unsigned long)starve_max, (unsigned long)IWDG->PR, (unsigned long)IWDG->RLR);
            for (int q = 0; q < FW_N && m + 80 < sizeof text; q++) { /* the delivery's health per leg: slots skipped / read slips since boot, the tick fit's restarts, locked now (a drive that is not has its reads carried by its partners' gaps) */
                const fw_leg *lg = &g_app.core.leg[q];
                m += (size_t)snprintf(text + m, sizeof text - m, "L %d skips=%ld slips=%ld epoch=%lu locked=%d stalls=%ld worst=%.1f wait=%.1f rt=%.1f asks=%ld ms restart=%ld unlocked=%ld unl_ticks=%ld/%ld old=%ld,%ld,%ld,%ld,%ld,%ld,%ld,%ld ref=%ld,%ld,%ld,%ld tick n=%lu err_us<10,20,50,100,200,more=%lu,%lu,%lu,%lu,%lu,%lu\n", q, (long)lg->skips, (long)lg->slips, (unsigned long)lg->tick.epoch, isfinite(lg->slot_t), (long)lg->st_n, lg->st_gap * 1e3, lg->st_wait * 1e3, lg->st_rt * 1e3, (long)lg->st_asks, (long)lg->st_ep, (long)lg->st_unl, (long)lg->unl_ticks, (long)lg->on_ticks, (long)lg->old_n[0], (long)lg->old_n[1], (long)lg->old_n[2], (long)lg->old_n[3], (long)lg->old_n[4], (long)lg->old_n[5], (long)lg->old_n[6], (long)lg->old_n[7], (long)lg->old_n[8], (long)lg->old_n[9], (long)lg->old_n[10], (long)lg->old_n[11], (unsigned long)lg->tick.st_n, (unsigned long)lg->tick.st_h[0], (unsigned long)lg->tick.st_h[1], (unsigned long)lg->tick.st_h[2], (unsigned long)lg->tick.st_h[3], (unsigned long)lg->tick.st_h[4], (unsigned long)lg->tick.st_h[5]);
            }
            m += hal_console_history(text + m, sizeof text - m);
            for (size_t o = 0; o < m; o += 128) hal_usb_write(NULL, (const uint8_t *)text + o, m - o < 128 ? m - o : 128, false);
        }
        at = p[i] == (uint8_t)DFU_WORD[at] ? at + 1 : (p[i] == (uint8_t)DFU_WORD[0] ? 1 : 0);
        if (at == sizeof DFU_WORD - 1) {
            at = 0;
            if (g_app.core.state == FW_OFF || g_app.core.state == FW_FAULT || g_app.core.state == FW_BOOTING) {
                __HAL_RCC_PWR_CLK_ENABLE();
                HAL_PWR_EnableBkUpAccess();
                TAMP->BKP0R = DFU_MAGIC;
                NVIC_SystemReset();
            }
        }
    }
}

void hal_core_usb_rx(const uint8_t *p, size_t n) {
#ifdef HAL_TRACE
    uint32_t c0 = DWT->CYCCNT;
    uint8_t e[3] = {0, 0, 1}; /* a USB packet in: 'E' on bus 2, id = its bytes, d2 1 at its start, 2 at its end with d0..1 = the cycles / 64 */
    hal_trace(2, 'E', (uint32_t)n, 3, e, (uint32_t)(uint64_t)(hal_now() * (double)BOARD_TICK_HZ));
#endif
    uint32_t u0 = DWT->CYCCNT;
    dfu_watch(p, n);
    fw_app_rx(&g_app, hal_now(), p, n);
    hal_pump();
    usb_n++;
    if (DWT->CYCCNT - u0 > usb_max) usb_max = DWT->CYCCNT - u0;
#ifdef HAL_TRACE
    uint32_t cy = (DWT->CYCCNT - c0) >> 6;
    e[0] = (uint8_t)(cy >> 8);
    e[1] = (uint8_t)cy;
    e[2] = 2;
    hal_trace(2, 'E', (uint32_t)n, 3, e, (uint32_t)(uint64_t)(hal_now() * (double)BOARD_TICK_HZ));
#endif
}
