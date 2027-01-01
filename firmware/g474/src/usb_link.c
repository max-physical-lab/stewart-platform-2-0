/* The host's commands on the USB link that are the chip's and not the core's: DFU! (into the ROM's bootloader), LOG! (the console's
 * history and the load statistics as text), and in the diagnosis envs TRC!, PRF!, HNG!, STV<n>!, MPO!; then the bytes on to the core. */
#include <math.h>
#include <stdio.h>

#include <string.h>

#include "app_priv.h"
#include "fw_bootloop.h"
#include "fw_diag.h"
#include "hal_port.h"

/* Into the ROM's USB DFU without the BOOT0 jumper (flash.sh): the host writes "DFU!\n" to the link while the machine is off or in
 * fault (nothing is being moved); the chip resets with a magic in a backup register and main() jumps to the ROM before anything
 * else starts (the watchdog included: it is not running yet, the ROM would not refresh it). */
#define DFU_MAGIC 0xDF0DF0A5U
static const char DFU_WORD[] = "DFU!\n";
#ifdef HAL_TRACE
static const char TRC_WORD[] = "TRC!\n";
#endif
#ifdef HAL_PROF
/* the watchdog's drills (bench: env drg_st10_prof only, with the drives off): HNG! spins in the interrupt (the dog must reset the chip in ~50 ms),
 * STV<n>! starves the main loop n * 100 ms with the interrupts running (under BOARD_STARVE_MS no reset, over it a reset);
 * MPO! opens the motor supply's switch (PE4) without telling the core: the 24 V goes away as a mains cut does, the core goes on streaming into a bus nobody ACKs (#632) */
static const char HNG_WORD[] = "HNG!\n";
static const char MPO_WORD[] = "MPO!\n";
volatile uint32_t starve_req_ms;
#endif
#ifdef HAL_PRF
static const char PRF_WORD[] = "PRF!\n";
#endif
static uint32_t usb_n, usb_max; /* a USB packet in (the OTG interrupt: the OUT endpoint NAKs the host's write until it returns): count, worst cycles; LOG! prints them */

/* The top of main (before anything else runs): into the ROM's DFU when the host asked (the magic in BKP0R), or when the chip has reset FW_BOOTLOOP_N times in a row by
 * the watchdog without a healthy run between (firmware/g474/core/fw_bootloop.c: a bad image flashed over with no person at the board). BKP0R holds the one or the other: the DFU
 * magic, else the boot-loop count; main.c clears the count once the main loop has run FW_BOOTLOOP_OK_S. */
void dfu_if_asked(fw_reset cause) {
    __HAL_RCC_RTCAPB_CLK_ENABLE();
    __HAL_RCC_PWR_CLK_ENABLE();
    HAL_PWR_EnableBkUpAccess();
    if (TAMP->BKP0R != DFU_MAGIC) {
        bool loop = false;
        uint32_t word = fw_bootloop_next(TAMP->BKP0R, cause, &loop);
        if (!loop) {
            if (TAMP->BKP0R != word) TAMP->BKP0R = word;
            return;
        }
    }
    TAMP->BKP0R = 0;
    __HAL_RCC_SYSCFG_CLK_ENABLE();
    __HAL_SYSCFG_REMAPMEMORY_SYSTEMFLASH();
    const uint32_t *rom = (const uint32_t *)0x1FFF0000U; /* AN2606 */
    __set_MSP(rom[0]);
    ((void (*)(void))rom[1])();
}

#ifdef HAL_TRACE
static void watch_trace(uint8_t c) {
    static size_t trc;
    trc = c == (uint8_t)TRC_WORD[trc] ? trc + 1 : (c == (uint8_t)TRC_WORD[0] ? 1 : 0);
    if (trc == sizeof TRC_WORD - 1) {
        trc = 0;
        hal_trace_dump_start();
    }
}
#endif

#ifdef HAL_PRF
static void watch_prf(uint8_t c) {
    static size_t prf;
    prf = c == (uint8_t)PRF_WORD[prf] ? prf + 1 : (c == (uint8_t)PRF_WORD[0] ? 1 : 0);
    if (prf == sizeof PRF_WORD - 1) {
        prf = 0;
        prof_dump();
    }
}
#endif

#ifdef HAL_PROF
// HNG! spins the interrupt, STV<n>! starves the main loop: the bytes of a drill are read ahead in p, from p[i]
static void hng_spin(const uint8_t *p, size_t i, size_t n) {
    if (p[i] == 'H' && i + 3 < n && p[i + 1] == 'N' && p[i + 2] == 'G' && p[i + 3] >= '1' && p[i + 3] <= '9') { /* HNG<n>: the interrupt is busy n * 10 ms, then goes on */
        uint32_t c0 = DWT->CYCCNT, ms = (uint32_t)(p[i + 3] - 0x30) * 10U;
        while ((DWT->CYCCNT - c0) < ms * (BOARD_SYSCLK_HZ / 1000U)) { }
    }
}

static void stv_starve(const uint8_t *p, size_t i, size_t n) {
    if (p[i] == 'S' && i + 3 < n && p[i + 1] == 'T' && p[i + 2] == 'V' && p[i + 3] >= '1' && p[i + 3] <= '9') starve_req_ms = (uint32_t)(p[i + 3] - '0') * 100U;
}

static void watch_prof(const uint8_t *p, size_t i, size_t n) {
    static size_t hng, mpo;
    hng = p[i] == (uint8_t)HNG_WORD[hng] ? hng + 1 : (p[i] == (uint8_t)HNG_WORD[0] ? 1 : 0);
    if (hng == sizeof HNG_WORD - 1) for (;;) { }
    mpo = p[i] == (uint8_t)MPO_WORD[mpo] ? mpo + 1 : (p[i] == (uint8_t)MPO_WORD[0] ? 1 : 0);
    if (mpo == sizeof MPO_WORD - 1) {
        mpo = 0;
        hal_mpwr_set(NULL, false);
    }
    hng_spin(p, i, n);
    stv_starve(p, i, n);
}
#endif

// LOG!: the console's last lines (S, A, X: TEC, errors, given-up requests) as text on the link (firmware/g474/core/fw_diag.c). The text is built here, in the USB
// interrupt, and goes out from the main loop (log_step) a piece at a time: written whole into the USB ring it lost 128-byte pieces (#518)
static char log_text[FW_DIAG_TEXT_N];
static fw_pieces log_out;

static void log_dump(void) {
    fw_diag d = {.usb_n = usb_n, .usb_max = usb_max, .prof_irq = prof_irq, .prof_total = prof_total, .starve_n = starve_n,
                 .starve_max = starve_max, .iwdg_pr = (uint32_t)IWDG->PR, .iwdg_rlr = (uint32_t)IWDG->RLR, .boot_reset = (int)boot_reset,
                 .boot_note = boot_note, .boot_note2 = boot_note2, .hist = hal_console_ring()};
    for (int k = 0; k < ISR_N; k++) {
        d.isr_n[k] = isr_st[k].n;
        d.isr_max[k] = isr_st[k].max;
        d.isr_sum[k] = isr_st[k].sum;
    }
    memcpy(d.prof_n, prof_n, sizeof d.prof_n);
    memcpy(d.prof_sum, prof_sum, sizeof d.prof_sum);
    memcpy(d.prof_max, prof_max, sizeof d.prof_max);
    fw_pieces_start(&log_out, log_text, fw_diag_log(&d, g_app.core.leg, FW_N, log_text, sizeof log_text)); /* (a LOG! while one is going out starts over) */
}

/* the main loop's turn: a few pieces of the LOG! text, each only while the USB queue has room to spare; the interrupts are off from the take to the write (the
 * text and the queue are the interrupts' too) */
void log_step(void) {
    for (int turn = 0; turn < 4; turn++) {
        const char *p;
        __disable_irq();
        size_t k = fw_pieces_take(&log_out, hal_usb_space(), &p);
        if (k) hal_usb_write(NULL, (const uint8_t *)p, k, false);
        __enable_irq();
        if (!k) return;
    }
}

static void watch_log(uint8_t c) {
    static fw_word log_w = {"LOG!\n", sizeof "LOG!\n" - 1, 0};
    if (fw_word_feed(&log_w, c)) log_dump();
}

void dfu_enter(void) {
    __HAL_RCC_PWR_CLK_ENABLE();
    HAL_PWR_EnableBkUpAccess();
    TAMP->BKP0R = DFU_MAGIC;
    NVIC_SystemReset();
}

// DFU!: into the ROM's bootloader, only while the machine is off, faulted or booting (nothing is being moved)
static void watch_dfu(uint8_t c) {
    static size_t at;
    at = c == (uint8_t)DFU_WORD[at] ? at + 1 : (c == (uint8_t)DFU_WORD[0] ? 1 : 0);
    if (at == sizeof DFU_WORD - 1) {
        at = 0;
        if (g_app.core.state == FW_OFF || g_app.core.state == FW_FAULT || g_app.core.state == FW_BOOTING) {
            dfu_enter();
        }
    }
}

static void dfu_watch(const uint8_t *p, size_t n) {
    for (size_t i = 0; i < n; i++) {
#ifdef HAL_TRACE
        watch_trace(p[i]);
#endif
#ifdef HAL_PRF
        watch_prf(p[i]);
#endif
#ifdef HAL_PROF
        watch_prof(p, i, n);
#endif
        watch_log(p[i]);
        watch_dfu(p[i]);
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
