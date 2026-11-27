/* The bridge's CAN side: the three FDCANs (500 kbit/s from the HSE, every standard id into RX FIFO0). A frame goes out on every
 * bus not in bus-off: the drives' ids are unique, so a drive answers on whichever bus it is wired to (a bench drive keeps the id
 * it was given, e.g. 3 on FDCAN1). Pins and clocks are board.h's. */
#include <stdio.h>

#include "bridge.h"
#include "fw_bittime.h"
#include "hal_port.h"

#define STUCK_US 20000 /* a frame still in a TX FIFO after this long is aborted (controller-g474 §4) */

static FDCAN_HandleTypeDef can[N_BUS];
static uint64_t tx_since[N_BUS];
static volatile uint32_t tx_fail[N_BUS];
static volatile bool tx_mark; /* the frame being queued asks for a TX event (its start-of-frame time): the stream's F5s */

/* ---- CAN ---- */
#define X(inst, rxp, rxpin, txp, txpin, af) {inst, rxp, txp, rxpin, txpin, af},
static const struct {
    FDCAN_GlobalTypeDef *inst;
    GPIO_TypeDef *rx_port, *tx_port;
    uint16_t rx_pin, tx_pin;
    uint32_t af;
} PINS[N_BUS] = {BOARD_CAN_LIST};
#undef X

void can_init(void) {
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

