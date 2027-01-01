/* The watchdog and the stall / crash notes: the IWDG, SysTick (1 kHz, above every handler: it feeds the dog and watches the main loop),
 * the hard fault's note in the backup registers and the next boot's report of both. */
#include <stdio.h>
#include <string.h>

#include "app_priv.h"
#include "hal_can.h"
#include "hal_port.h"

static IWDG_HandleTypeDef hiwdg;
uint32_t prof_total, prof_irq; /* CPU load while ON: SysTick (1 kHz, above every handler) finds an interrupt handler running (an IABR bit) or the main loop (idle: it only sleeps and feeds the watchdog); LOG! says the share */
isr_stat isr_st[ISR_N]; /* the interrupts that are not the core's tick event: LOG!'s I line and the stall note (hal_isr.h) */
uint32_t starve_n, starve_max; /* main-loop starvations of 30 ms or more (the load that the CPU could not give it) and the longest, ms: LOG! says them */

void watchdog_init(void) {
    hiwdg.Instance = IWDG;
    hiwdg.Init.Prescaler = IWDG_PRESCALER_32; /* LSI 32 kHz / 32 = 1 kHz */
    hiwdg.Init.Reload = BOARD_IWDG_MS;
    hiwdg.Init.Window = IWDG_WINDOW_DISABLE;
    __HAL_DBGMCU_FREEZE_IWDG(); /* a halted debugger does not reset the chip */
    HAL_IWDG_Init(&hiwdg);
    /* The HAL's write of the prescaler did not stick on this part: the register read back 6 (/256, a 400 ms dog) for the 3 (/32, 50 ms) it was given
     * (bench 2026-11-25: an interrupt held 300 ms was survived, 400 ms was not). Written again with the key, it holds: so it is checked and written
     * until it reads back (LOG! says pr and rlr: 3 and 50) */
    for (int tries = 0; tries < 5 && IWDG->PR != hiwdg.Init.Prescaler; tries++) {
        IWDG->KR = 0x5555U;
        IWDG->PR = hiwdg.Init.Prescaler;
        uint32_t t0 = DWT->CYCCNT;
        while ((IWDG->SR & 7U) && (DWT->CYCCNT - t0) < BOARD_SYSCLK_HZ / 20U) { } /* (the LSI domain takes a few of its 32 kHz cycles) */
        IWDG->KR = 0xAAAAU;
    }
}

/* A stall's place: the main loop counts its turns (SysTick wakes it every ms even when idle); SysTick, raised above everything, sees a
 * count that stood 30 ms and keeps where it interrupted (pc, lr, the active IRQ bits) in the backup registers. If the main loop comes back
 * the note is dropped and counted (LOG!); if it stays away BOARD_STARVE_MS the dog is no longer fed, the chip resets, and the next boot's
 * note says where the stall was. SysTick is also what feeds the dog (while the core's timer event runs: systick_c). */
void systick_c(const uint32_t *sp, uint32_t exc) {
    static uint32_t seen, still, beat;
    if (heartbeat != beat) { /* the core's timer event has run since the last ms: the dog is fed, unless the main loop has gone BOARD_STARVE_MS without a turn (else the chip
                              * resets in BOARD_IWDG_MS, and the drives' own 0x98 stops them: controller-g474 §6). A main loop that is only slow (the interrupts, at
                              * ~90 % load, left it 30 ms once in a hundred runs) is no reason to reset the machine mid-move: the load note is */
        beat = heartbeat;
        if (still < BOARD_STARVE_MS) __HAL_IWDG_RELOAD_COUNTER(&hiwdg);
    }
    if (g_app.core.state == FW_ON) {
        prof_total++;
        if ((NVIC->IABR[0] | NVIC->IABR[1] | NVIC->IABR[2]) != 0U) prof_irq++;
#ifdef HAL_PRF
        prof_sample(sp, exc);
#endif
    }
    if (!main_turns) return; /* the boot (flash waits, the watchdog start) is not a stall */
    if (main_turns != seen) {
        seen = main_turns;
        if (still >= 30U) { /* it came back: not a stall that the next boot should report */
            starve_n++;
            if (still > starve_max) starve_max = still;
            TAMP->BKP14R = 0;
        }
        still = 0;
    } else if (++still == 30U) {
        const fw_t *f = &g_app.core;
        TAMP->BKP9R = sp[6];
        TAMP->BKP10R = sp[5];
        TAMP->BKP11R = NVIC->IABR[0];
        TAMP->BKP12R = NVIC->IABR[1];
        TAMP->BKP13R = NVIC->IABR[2];
        TAMP->BKP15R = (uint32_t)(int32_t)((fw_next_wake(f) - f->now) * 1e6);
#if BOARD_BKP_REGS >= 32 /* the rest of the note needs registers 16-31 */
        TAMP->BKP16R = (uint32_t)(int32_t)((fw_send_wake(f) - f->now) * 1e6);
        TAMP->BKP17R = (uint32_t)f->nctl | (uint32_t)f->ndue << 8 | (uint32_t)f->state << 16 | (uint32_t)f->boot_sent << 24;
        TAMP->BKP18R = (g_can[0].tx_full & 0xFFFFU) | g_can[1].tx_full << 16;
        TAMP->BKP19R = (uint32_t)(int32_t)((f->tim_next - f->now) * 1e6);
        TAMP->BKP20R = (uint32_t)(prof_sum[0] / (prof_n[0] ? prof_n[0] : 1U));
        TAMP->BKP21R = prof_max[0];
        TAMP->BKP22R = prof_n[0];
        TAMP->BKP23R = (uint32_t)(prof_sum[1] / (prof_n[1] ? prof_n[1] : 1U));
        TAMP->BKP24R = prof_max[1];
        TAMP->BKP25R = prof_n[1];
        unsigned last = (last_rx_h + 2U) % 3U; /* the newest CAN frame taken: (bus << 28 | dlc << 16 | id, data 0..3) */
        TAMP->BKP26R = last_rx[last][0];
        TAMP->BKP27R = last_rx[last][1];
        TAMP->BKP28R = isr_sum256(&isr_st[ISR_CAN1]); /* what each interrupt cost until now, 256-cycle units (a handler that is running has not added its own yet: `act`) */
        TAMP->BKP29R = isr_sum256(&isr_st[ISR_CAN2]);
        TAMP->BKP30R = isr_sum256(&isr_st[ISR_USB]);
        TAMP->BKP31R = isr_pack_max(isr_st);
#endif
        TAMP->BKP14R = STALL_MARK;
        hal_trace_freeze(); /* (the recorder's ring then holds the run up to here) */
    }
}

__attribute__((naked)) void SysTick_Handler(void) {
    __asm volatile("tst lr, #4\n ite eq\n mrseq r0, msp\n mrsne r0, psp\n push {r0, lr}\n bl HAL_IncTick\n pop {r0, lr}\n"
                   "mov r1, lr\n push {r4, lr}\n bl systick_c\n pop {r4, pc}\n");
}

/* A crash leaves its place in the backup registers (BKP1R marker, 2 pc, 3 lr, 4 CFSR, 5 BFAR) for the next boot's console
 * ("E hardfault ..."), then ends in hal_halt (hal_halt.c): it starts the IWDG (a no-op when watchdog_init already did) and waits for it, so a fault before
 * watchdog_init (the clock, CAN, USB and AUX inits) resets the chip in ~0.5 s as well and is not a hang until a power cycle (#808); a reset with no such line is a hang, not a fault. */
char boot_note[256], boot_note2[400]; /* this boot's reason (a crash's place, else the reset cause): LOG! says it first, the console history may have rolled past it */
void hard_fault_c(const uint32_t *sp) {
    __HAL_RCC_RTCAPB_CLK_ENABLE();
    __HAL_RCC_PWR_CLK_ENABLE();
    HAL_PWR_EnableBkUpAccess();
    TAMP->BKP2R = sp[6];
    TAMP->BKP3R = sp[5];
    TAMP->BKP4R = SCB->CFSR;
    TAMP->BKP5R = SCB->BFAR;
    TAMP->BKP1R = CRASH_MARK;
    hal_halt();
}

__attribute__((naked)) void HardFault_Handler(void) {
    __asm volatile("tst lr, #4\n ite eq\n mrseq r0, msp\n mrsne r0, psp\n b hard_fault_c\n");
}

void crash_report(void) { /* the boot's: where the last run crashed (once), and its last CPU-load reading */
    __HAL_RCC_RTCAPB_CLK_ENABLE();
    char line[256];
    int n = 0;
    if (TAMP->BKP1R == CRASH_MARK) {
        n = snprintf(line, sizeof line, "E hardfault pc=%08lx lr=%08lx cfsr=%08lx bfar=%08lx ", (unsigned long)TAMP->BKP2R,
                     (unsigned long)TAMP->BKP3R, (unsigned long)TAMP->BKP4R, (unsigned long)TAMP->BKP5R);
        TAMP->BKP1R = 0;
    }
    if (TAMP->BKP14R == STALL_MARK) {
        n += snprintf(line + n, sizeof line - (size_t)n, "STALL pc=%08lx lr=%08lx act=%lx w=%ld ", (unsigned long)TAMP->BKP9R, (unsigned long)TAMP->BKP10R,
                      (unsigned long)TAMP->BKP11R, (long)(int32_t)TAMP->BKP15R);
#if BOARD_BKP_REGS >= 32
        n += snprintf(line + n, sizeof line - (size_t)n, "sw=%ld tim=%ld c/d/s/b=%08lx txfull=%08lx ", (long)(int32_t)TAMP->BKP16R,
                      (long)(int32_t)TAMP->BKP19R, (unsigned long)TAMP->BKP17R, (unsigned long)TAMP->BKP18R);
        char *e = boot_note2;
        e += snprintf(e, sizeof boot_note2 - (size_t)(e - boot_note2), "tick avg %lu max %lu n %lu, rx avg %lu max %lu n %lu cycles;", (unsigned long)TAMP->BKP20R,
                      (unsigned long)TAMP->BKP21R, (unsigned long)TAMP->BKP22R, (unsigned long)TAMP->BKP23R, (unsigned long)TAMP->BKP24R,
                      (unsigned long)TAMP->BKP25R);
        e += snprintf(e, sizeof boot_note2 - (size_t)(e - boot_note2), " last rx (bus<<28|dlc<<16|id, d0..3): %08lx %08lx; interrupt cycles/256 can1 %lu can2 %lu usb %lu, worst/256 can1 %lu can2 %lu usb %lu",
                      (unsigned long)TAMP->BKP26R, (unsigned long)TAMP->BKP27R, (unsigned long)TAMP->BKP28R, (unsigned long)TAMP->BKP29R, (unsigned long)TAMP->BKP30R,
                      (unsigned long)(TAMP->BKP31R & 1023U), (unsigned long)(TAMP->BKP31R >> 10 & 1023U), (unsigned long)(TAMP->BKP31R >> 20 & 1023U));
#endif
        TAMP->BKP14R = 0;
    }
    snprintf(line + n, sizeof line - (size_t)n, "load: max %lu cyc, busy %lu permille of %lu events", (unsigned long)TAMP->BKP6R,
             (unsigned long)TAMP->BKP7R, (unsigned long)TAMP->BKP8R);
    strncpy(boot_note, line, sizeof boot_note - 1);
}
