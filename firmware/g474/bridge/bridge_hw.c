/* The bridge's hardware: TIM2 time, the USB byte stream, the three FDCANs (500 kbit/s from the HSE, every standard
 * id into RX FIFO0). A frame goes out on every bus not in bus-off: the drives' ids are unique, so a drive answers on
 * whichever bus it is wired to (a bench drive keeps the id it was given, e.g. 3 on FDCAN1). Pins and clocks are board.h's. */
#include <stdarg.h>
#include <stdio.h>

#include "bridge.h"
#include "fw_bittime.h"
#include "hal_port.h"

#define STUCK_US 20000 /* a frame still in a TX FIFO after this long is aborted (controller-g474 §4) */

static FDCAN_HandleTypeDef can[N_BUS];
static uint64_t tx_since[N_BUS];
static volatile uint32_t tx_fail[N_BUS];
static volatile bool tx_mark; /* the frame being queued asks for a TX event (its start-of-frame time): the stream's F5s */

/* ---- time ---- */
uint64_t now_us(void) {
    static uint32_t last;
    static uint64_t hi;
    uint32_t pm = __get_PRIMASK();
    __disable_irq(); /* the stream interrupt (transmit -> can_tx) calls this too: a torn update would add a bogus 2^32 us */
    uint32_t c = TIM2->CNT;
    if (c < last) hi += 1ULL << 32;
    last = c;
    uint64_t t = hi | c;
    __set_PRIMASK(pm);
    return t;
}

/* ---- USB: bytes in from the USB interrupt, lines out from the main loop ---- */
static volatile uint8_t in_buf[1024];
static volatile size_t in_head, in_tail;

void hal_core_usb_rx(const uint8_t *p, size_t n) {
    for (size_t i = 0; i < n; i++) {
        size_t next = (in_head + 1) % sizeof in_buf;
        if (next == in_tail) return; /* full: the rest is lost */
        in_buf[in_head] = p[i];
        in_head = next;
    }
}

int usb_getc(void) {
    if (in_tail == in_head) return -1;
    int c = in_buf[in_tail];
    in_tail = (in_tail + 1) % sizeof in_buf;
    return c;
}

void out(const char *fmt, ...) {
    char s[96];
    va_list a;
    va_start(a, fmt);
    int n = vsnprintf(s, sizeof s, fmt, a);
    va_end(a);
    if (n <= 0) return;
    uint32_t pm = __get_PRIMASK();
    __disable_irq(); /* usb_cdc.c's ring is also touched by the transfer-done interrupt */
    hal_usb_write(NULL, (const uint8_t *)s, (size_t)n < sizeof s ? (size_t)n : sizeof s - 1, false);
    __set_PRIMASK(pm);
}

void hex(char *s, const uint8_t *d, uint8_t n) {
    for (uint8_t i = 0; i < n; i++) sprintf(s + 2 * i, "%02X", d[i]);
    s[2 * n] = 0;
}

/* ---- CAN ---- */
#define X(inst, rxp, rxpin, txp, txpin, af) {inst, rxp, txp, rxpin, txpin, af},
static const struct {
    FDCAN_GlobalTypeDef *inst;
    GPIO_TypeDef *rx_port, *tx_port;
    uint16_t rx_pin, tx_pin;
    uint32_t af;
} PINS[N_BUS] = {BOARD_CAN_LIST};
#undef X

static void can_init(void) {
    fw_bittime bt;
    if (!fw_bittime_choose(HSE_VALUE, 500000U, 0.8, &bt)) for (;;) {}
    __HAL_RCC_FDCAN_CLK_ENABLE();
    __HAL_RCC_GPIOB_CLK_ENABLE();
    __HAL_RCC_GPIOD_CLK_ENABLE();
    for (int k = 0; k < N_BUS; k++) {
        GPIO_InitTypeDef g = {0};
        g.Mode = GPIO_MODE_AF_PP;
        g.Speed = GPIO_SPEED_FREQ_VERY_HIGH;
        g.Alternate = PINS[k].af;
        g.Pin = PINS[k].rx_pin;
        HAL_GPIO_Init(PINS[k].rx_port, &g);
        g.Pin = PINS[k].tx_pin;
        HAL_GPIO_Init(PINS[k].tx_port, &g);
        FDCAN_HandleTypeDef *h = &can[k];
        h->Instance = PINS[k].inst;
        h->Init.ClockDivider = FDCAN_CLOCK_DIV1;
        h->Init.FrameFormat = FDCAN_FRAME_CLASSIC;
        h->Init.Mode = FDCAN_MODE_NORMAL;
        h->Init.AutoRetransmission = ENABLE;
        h->Init.NominalPrescaler = bt.presc;
        h->Init.NominalSyncJumpWidth = bt.sjw;
        h->Init.NominalTimeSeg1 = bt.seg1;
        h->Init.NominalTimeSeg2 = bt.seg2;
        h->Init.DataPrescaler = 1;
        h->Init.DataSyncJumpWidth = 1;
        h->Init.DataTimeSeg1 = 1;
        h->Init.DataTimeSeg2 = 1;
        h->Init.TxFifoQueueMode = FDCAN_TX_FIFO_OPERATION;
        if (HAL_FDCAN_Init(h) != HAL_OK) for (;;) {}
        HAL_FDCAN_ConfigGlobalFilter(h, FDCAN_ACCEPT_IN_RX_FIFO0, FDCAN_REJECT, FDCAN_REJECT_REMOTE, FDCAN_REJECT_REMOTE);
        HAL_FDCAN_ConfigTimestampCounter(h, FDCAN_TIMESTAMP_PRESC_1); /* one tick per nominal bit time (2 us at 500 kbit/s) */
        HAL_FDCAN_EnableTimestampCounter(h, FDCAN_TIMESTAMP_INTERNAL);
        HAL_FDCAN_Start(h);
    }
}

void hw_init(void) {
    SCB->VTOR = FLASH_BASE; /* the ROM's DFU "leave" jumps here with the system memory still mapped at 0 */
    HAL_Init();
    hal_clock_init();
    __HAL_RCC_TIM2_CLK_ENABLE();
    TIM2->PSC = BOARD_SYSCLK_HZ / 1000000U - 1U;
    TIM2->ARR = 0xFFFFFFFFU;
    TIM2->EGR = TIM_EGR_UG;
    TIM2->CR1 = TIM_CR1_CEN;
    BOARD_LED_CLK_ENABLE();
    GPIO_InitTypeDef g = {0};
    g.Pin = BOARD_LED_PIN;
    g.Mode = GPIO_MODE_OUTPUT_PP;
    HAL_GPIO_Init(BOARD_LED_PORT, &g);
    can_init();
    hal_usb_init();
}

void led_toggle(void) { HAL_GPIO_TogglePin(BOARD_LED_PORT, BOARD_LED_PIN); }

static void can_tx(int k, const frame *f) {
    FDCAN_TxHeaderTypeDef hdr = {0};
    hdr.Identifier = f->id;
    hdr.IdType = FDCAN_STANDARD_ID;
    hdr.TxFrameType = FDCAN_DATA_FRAME;
    hdr.DataLength = f->n; /* FDCAN_DLC_BYTES_n is n on the G4 HAL (hal_can.c asserts it) */
    hdr.ErrorStateIndicator = FDCAN_ESI_ACTIVE;
    hdr.BitRateSwitch = FDCAN_BRS_OFF;
    hdr.FDFormat = FDCAN_CLASSIC_CAN;
    hdr.TxEventFifoControl = tx_mark ? FDCAN_STORE_TX_EVENTS : FDCAN_NO_TX_EVENTS;
    if (HAL_FDCAN_AddMessageToTxFifoQ(&can[k], &hdr, (uint8_t *)f->d) != HAL_OK) tx_fail[k]++; /* reported by can_watch: no I/O here (also runs in the stream interrupt) */
    else if (!tx_since[k]) tx_since[k] = now_us();
}

/* Drive ids 0-15 are routed: the bus a drive last answered on (learned in can_rx, 0 = not heard yet) is the only one its
 * frames go to, so two buses of three drives each carry half the traffic each. Unheard ids, and any id whose bus is in
 * bus-off, still go to every bus. */
static volatile uint8_t route[16];

bool transmit(const frame *f) { /* main loop and the stream interrupt both come here: the FIFO writes are one critical section */
    bool any = false;
    uint32_t pm = __get_PRIMASK();
    __disable_irq();
    int only = f->id < 16 ? route[f->id] : 0;
    if (only && (can[only - 1].Instance->CCCR & FDCAN_CCCR_INIT)) {
        route[f->id] = 0;
        only = 0;
    }
    for (int k = 0; k < N_BUS; k++) {
        if (only && k != only - 1) continue;
        if (can[k].Instance->CCCR & FDCAN_CCCR_INIT) continue; /* bus-off (nothing on it, or a fault): R brings it back */
        can_tx(k, f);
        any = true;
    }
    __set_PRIMASK(pm);
    if (!any && __get_IPSR() == 0) out("E all buses off\n"); /* not from the interrupt */
    return any;
}

bool transmit_marked(const frame *f) {
    tx_mark = true;
    bool ok = transmit(f);
    tx_mark = false;
    return ok;
}

uint32_t can_tx_failures(void) { /* frames the FDCAN FIFOs refused (full) so far, all buses */
    uint32_t n = 0;
    for (int k = 0; k < N_BUS; k++) n += tx_fail[k];
    return n;
}

void can_retransmit(bool on) { /* CCCR.DAR is only writable in init mode: the bus is left for ~22 us (11 recessive bits to rejoin) */
    for (int k = 0; k < N_BUS; k++) {
        FDCAN_GlobalTypeDef *c = can[k].Instance;
        if (c->CCCR & FDCAN_CCCR_INIT) continue; /* bus-off: leave it to R */
        SET_BIT(c->CCCR, FDCAN_CCCR_INIT);
        for (uint32_t i = 0; i < 100000U && !(c->CCCR & FDCAN_CCCR_INIT); i++) {}
        SET_BIT(c->CCCR, FDCAN_CCCR_CCE);
        if (on) CLEAR_BIT(c->CCCR, FDCAN_CCCR_DAR);
        else SET_BIT(c->CCCR, FDCAN_CCCR_DAR);
        CLEAR_BIT(c->CCCR, FDCAN_CCCR_INIT);
    }
}

uint32_t can_ecr(int k) { return can[k].Instance->ECR; } /* TEC in bits 0-7, REC in 8-14 */

void can_abort_all(void) { /* a frame nobody acknowledges: give every FIFO up */
    for (int k = 0; k < N_BUS; k++) HAL_FDCAN_AbortTxRequest(&can[k], FDCAN_TX_BUFFER0 | FDCAN_TX_BUFFER1 | FDCAN_TX_BUFFER2);
}

bool can_tx_event(int k, uint16_t *ts) { /* the oldest marked frame's start-of-frame timestamp on bus k, if one has left */
    FDCAN_TxEventFifoTypeDef ev;
    if (HAL_FDCAN_GetTxEvent(&can[k], &ev) != HAL_OK) return false;
    *ts = (uint16_t)ev.TxTimestamp;
    return true;
}

void u64s(char *s, uint64_t v) { /* newlib-nano's printf has no %llu */
    char t[21];
    int n = 0;
    do t[n++] = (char)('0' + v % 10); while (v /= 10);
    while (n) *s++ = t[--n];
    *s = 0;
}

bool can_rx(int k, frame *f, uint64_t *t_us) {
    FDCAN_RxHeaderTypeDef rh;
    if (HAL_FDCAN_GetRxFifoFillLevel(&can[k], FDCAN_RX_FIFO0) == 0 || HAL_FDCAN_GetRxMessage(&can[k], FDCAN_RX_FIFO0, &rh, f->d) != HAL_OK)
        return false;
    /* The frame's own arrival time: the FDCAN stamped it in hardware (16-bit, 2 us ticks, wraps in 131 ms) when it came in, whatever the
     * main loop was doing since. now minus the ticks since that stamp; anything older than one wrap would be ambiguous. */
    uint32_t ticks = (can[k].Instance->TSCV - rh.RxTimestamp) & 0xFFFFU;
    *t_us = now_us() - 2ULL * ticks;
    f->id = (uint16_t)rh.Identifier;
    f->n = (uint8_t)(rh.DataLength > 8 ? 8 : rh.DataLength);
    if (f->id < 16) route[f->id] = (uint8_t)(k + 1);
    return true;
}

void can_watch(void) {
    static uint32_t reported[N_BUS];
    for (int k = 0; k < N_BUS; k++) {
        if (stream_active()) { /* the stream's interrupt owns the TX FIFO (it counts what does not leave); this loop is too slow to judge it */
            tx_since[k] = 0;
            continue;
        }
        if (tx_fail[k] != reported[k]) {
            reported[k] = tx_fail[k];
            out("E tx b%d\n", k + 1);
        }
        if (HAL_FDCAN_GetTxFifoFreeLevel(&can[k]) == 3) tx_since[k] = 0;
        else if (tx_since[k] && now_us() - tx_since[k] > STUCK_US) { /* nobody acks it: give it up */
            HAL_FDCAN_AbortTxRequest(&can[k], FDCAN_TX_BUFFER0 | FDCAN_TX_BUFFER1 | FDCAN_TX_BUFFER2);
            tx_since[k] = 0;
            out("E tx stuck b%d\n", k + 1);
        }
    }
}

void can_status(void) {
    for (int k = 0; k < N_BUS; k++) {
        uint32_t psr = can[k].Instance->PSR, ecr = can[k].Instance->ECR;
        const char *st = (psr & FDCAN_PSR_BO) ? "BUS_OFF" : (can[k].Instance->CCCR & FDCAN_CCCR_INIT) ? "STOPPED" : "RUNNING";
        uint32_t mask = 0; /* bit i: drive id i answered on this bus (the route table) */
        for (int i = 0; i < 16; i++) mask |= (route[i] == k + 1) ? 1U << i : 0;
        out("S %s %lu %lu %d %lu 0 0 b%d\n", st, (unsigned long)(ecr & FDCAN_ECR_TEC), (unsigned long)((ecr & FDCAN_ECR_REC) >> FDCAN_ECR_REC_Pos),
            !!(can[k].Instance->CCCR & FDCAN_CCCR_DAR), (unsigned long)mask, k + 1); /* 4th field: 1 = auto-retransmission off (a stream is running); 5th: route mask */
    }
}

void can_recover(void) { /* the FDCAN rejoins after 129 x 11 recessive bits */
    for (int k = 0; k < N_BUS; k++) CLEAR_BIT(can[k].Instance->CCCR, FDCAN_CCCR_INIT);
}

void enter_dfu(void) { /* AN2606: the ROM bootloader at 0x1FFF0000, entered with the clocks and interrupts as at reset */
    USB->BCDR &= ~USB_BCDR_DPPU; /* drop the D+ pull-up: the PC sees the bridge leave */
    USB->CNTR = USB_CNTR_FRES | USB_CNTR_PDWN;
    HAL_Delay(100);
    __disable_irq();
    SysTick->CTRL = 0;
    for (int i = 0; i < 8; i++) {
        NVIC->ICER[i] = 0xFFFFFFFFU;
        NVIC->ICPR[i] = 0xFFFFFFFFU;
    }
    HAL_RCC_DeInit();
    __HAL_RCC_SYSCFG_CLK_ENABLE();
    __HAL_SYSCFG_REMAPMEMORY_SYSTEMFLASH();
    const uint32_t *rom = (const uint32_t *)0x1FFF0000U;
    __set_MSP(rom[0]);
    __enable_irq();
    ((void (*)(void))rom[1])();
}

void SysTick_Handler(void) { HAL_IncTick(); }

/* ---- the pin scan ('g'): every GPIO pin the bridge does not use is an input with a pull-up for 300 ms. A pin whose level
 * changes is reported with its count (a tach line pulsing, a PWM line driven by something); a pin held low is reported too.
 * Pins in use (console, USB, SWD, CAN, LED, IMU) are skipped. Unconnected pins read high and stay silent. */
#define SCAN_MS 300
static GPIO_TypeDef *const SCAN_PORT[6] = {GPIOA, GPIOB, GPIOC, GPIOD, GPIOE, GPIOF};

static bool scan_skip(int p, int n) {
    switch (p) {
    case 0: return n == 2 || n == 3 || n == 11 || n == 12 || n == 13 || n == 14; /* console, USB, SWD */
    case 1: return n >= 3 && n <= 6;                                              /* CAN2, CAN3 */
    case 2: return n == 0 || n == 8 || n == 9;                                    /* LED, IMU */
    case 3: return n == 0 || n == 1;                                              /* CAN1 */
    default: return false;
    }
}

void pin_scan(void) {
    __HAL_RCC_GPIOA_CLK_ENABLE();
    __HAL_RCC_GPIOB_CLK_ENABLE();
    __HAL_RCC_GPIOC_CLK_ENABLE();
    __HAL_RCC_GPIOD_CLK_ENABLE();
    __HAL_RCC_GPIOE_CLK_ENABLE();
    __HAL_RCC_GPIOF_CLK_ENABLE();
    uint32_t mask[6], prev[6], trans[6][16] = {{0}};
    for (int p = 0; p < 6; p++) {
        mask[p] = 0;
        for (int n = 0; n < 16; n++) {
            if (scan_skip(p, n)) continue;
            GPIO_InitTypeDef g = {0};
            g.Pin = 1U << n;
            g.Mode = GPIO_MODE_INPUT;
            g.Pull = GPIO_PULLUP;
            HAL_GPIO_Init(SCAN_PORT[p], &g);
            mask[p] |= 1U << n;
        }
        prev[p] = SCAN_PORT[p]->IDR;
    }
    uint64_t end = now_us() + SCAN_MS * 1000ULL;
    while (now_us() < end) {
        for (int p = 0; p < 6; p++) {
            uint32_t v = SCAN_PORT[p]->IDR;
            uint32_t d = (v ^ prev[p]) & mask[p];
            prev[p] = v;
            for (int n = 0; d; n++, d >>= 1)
                if (d & 1U) trans[p][n]++;
        }
    }
    int active = 0;
    for (int p = 0; p < 6; p++)
        for (int n = 0; n < 16; n++) {
            if (!(mask[p] & (1U << n))) continue;
            int level = !!(prev[p] & (1U << n));
            if (trans[p][n] > 0) {
                out("G %c%d activity trans=%lu level=%d\n", 'A' + p, n, (unsigned long)trans[p][n], level);
                active++;
            } else if (!level) {
                out("G %c%d low\n", 'A' + p, n);
            }
        }
    out("G done active=%d window=%dms\n", active, SCAN_MS);
}

/* ---- fan: PC7 (TIM3_CH2, AF2) is a 25 kHz hardware PWM into the LR7843 gate; the MOSFET switches the fan's 12 V
 * return. Only the fan's power wires are connected (yellow and blue float), so the duty (per-mille) = the share of each period the
 * fan is powered: 0 = off, 100 = fully on. No inversion, no tach, no feedback. */
#define FAN_ARR 6799 /* 170 MHz / 6800 = 25 kHz */

void fan_pwm(int pm) { /* per-mille of the period powered, 0-1000 */
    if (pm < 0) pm = 0;
    if (pm > 1000) pm = 1000;
    __HAL_RCC_GPIOC_CLK_ENABLE();
    __HAL_RCC_TIM3_CLK_ENABLE();
    GPIO_InitTypeDef g = {0};
    g.Pin = GPIO_PIN_7;
    g.Mode = GPIO_MODE_AF_PP;
    g.Pull = GPIO_NOPULL;
    g.Speed = GPIO_SPEED_FREQ_LOW;
    g.Alternate = GPIO_AF2_TIM3;
    HAL_GPIO_Init(GPIOC, &g);
    TIM3->PSC = 0;
    TIM3->ARR = FAN_ARR;
    TIM3->CCMR1 = (TIM3->CCMR1 & ~(TIM_CCMR1_OC2M | TIM_CCMR1_CC2S)) | (6U << 12) | TIM_CCMR1_OC2PE; /* PWM mode 1 */
    TIM3->CCER |= TIM_CCER_CC2E;
    TIM3->CR1 |= TIM_CR1_ARPE | TIM_CR1_CEN;
    TIM3->EGR = TIM_EGR_UG;
    TIM3->CCR2 = (uint32_t)((FAN_ARR + 1) * pm / 1000);
}

/* the 'p' command: every unused pin with OUR pull-down. A pin that reads high has a pull-up on the far side of its wire
 * (a PWM input has one inside the fan). Lines: P <pin> high; P done. */
void pin_pullup_search(void) {
    GPIO_TypeDef *ports[6] = {GPIOA, GPIOB, GPIOC, GPIOD, GPIOE, GPIOF};
    __HAL_RCC_GPIOA_CLK_ENABLE();
    __HAL_RCC_GPIOB_CLK_ENABLE();
    __HAL_RCC_GPIOC_CLK_ENABLE();
    __HAL_RCC_GPIOD_CLK_ENABLE();
    __HAL_RCC_GPIOE_CLK_ENABLE();
    __HAL_RCC_GPIOF_CLK_ENABLE();
    for (int p = 0; p < 6; p++)
        for (int n = 0; n < 16; n++) {
            if (scan_skip(p, n)) continue;
            GPIO_InitTypeDef g = {0};
            g.Pin = 1U << n;
            g.Mode = GPIO_MODE_INPUT;
            g.Pull = GPIO_PULLDOWN;
            HAL_GPIO_Init(ports[p], &g);
        }
    HAL_Delay(2);
    for (int p = 0; p < 6; p++)
        for (int n = 0; n < 16; n++) {
            if (scan_skip(p, n)) continue;
            if (ports[p]->IDR & (1U << n)) out("P %c%d high\n", 'A' + p, n);
        }
    out("P done\n");
}
