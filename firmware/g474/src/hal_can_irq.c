/* The FDCANs' events and supervision: an RX frame into the core, a TX event (the frame's SOF time) into the core,
 * bus-off recovery (M_CAN does not come back by itself: clear CCCR.INIT and it waits 129 x 11 recessive bits), the
 * error flags as the bridge's "A" lines, the counters as its "S" lines once a second, and the TX watchdog: a frame
 * stuck in the FIFO for BOARD_TX_STUCK_S is cancelled (TXBCR). All at the core's interrupt priority. */
#include <stdio.h>

#include "fw_log.h"
#include "hal_can.h"

static int bus_of(const FDCAN_HandleTypeDef *h) {
    for (int k = 0; k < CAN_N; k++)
        if (h == &g_can[k].h) return k;
    return 0;
}

static void say(const char *line) { hal_console(NULL, line); }

void FDCAN1_IT0_IRQHandler(void) {
    ISR_ENTER();
    HAL_FDCAN_IRQHandler(&g_can[BOARD_BUS_FDCAN1].h);
    ISR_LEAVE(ISR_CAN1);
}

#ifdef BOARD_BUS_FDCAN2
void FDCAN2_IT0_IRQHandler(void) {
    ISR_ENTER();
    HAL_FDCAN_IRQHandler(&g_can[BOARD_BUS_FDCAN2].h);
    ISR_LEAVE(ISR_CAN2);
}
#endif

void HAL_FDCAN_RxFifo0Callback(FDCAN_HandleTypeDef *h, uint32_t its) {
    int k = bus_of(h);
    hbus *b = &g_can[k];
    if (its & FDCAN_IT_RX_FIFO0_MESSAGE_LOST) b->rx_lost++;
    if (!(its & FDCAN_IT_RX_FIFO0_NEW_MESSAGE)) return;
    FDCAN_RxHeaderTypeDef hdr;
    uint8_t d[64]; /* the HAL copies the DLC table's length (up to 64) whatever the frame: a classic frame with DLC 9-15 is 8 bytes */
    while (HAL_FDCAN_GetRxFifoFillLevel(h, FDCAN_RX_FIFO0) > 0) {
        if (HAL_FDCAN_GetRxMessage(h, FDCAN_RX_FIFO0, &hdr, d) != HAL_OK) break;
        b->last_rx = hal_ticks();
        hal_core_can_rx(k, hdr.Identifier, d, hdr.DataLength > 8U ? 8U : (uint8_t)hdr.DataLength, (uint16_t)hdr.RxTimestamp); /* (DataLength: the DLC code) */
    }
}

/* every TX event waiting: the frame it belongs to (the events come in the order the frames were queued) has left. An event with
 * nothing queued (a frame that completed as it was being aborted) is discarded, not left to pair with the next frame */
static void drain_events(int k) {
    hbus *b = &g_can[k];
    FDCAN_TxEventFifoTypeDef ev;
    while (HAL_FDCAN_GetTxEvent(&b->h, &ev) == HAL_OK) {
        if (b->txq_n == 0) continue;
        fw_frame sent = b->txq[0];
        for (int i = 1; i < b->txq_n; i++) b->txq[i - 1] = b->txq[i];
        b->txq_n--;
        b->last_tx = hal_ticks();
        b->since = b->last_tx;
        hal_core_tx_done(k, (uint16_t)ev.TxTimestamp, &sent);
    }
}

/* the frames still queued are gone (the controller was reset, or they were cancelled): each is told to the core, which sends an
 * F7 again and faults on a lost 0x92 (fw_tx_lost). Returns how many */
static int lose_queued(int k) {
    hbus *b = &g_can[k];
    drain_events(k); /* the ones that did leave first */
    fw_frame lost[TXQ];
    int n = b->txq_n;
    for (int i = 0; i < n; i++) lost[i] = b->txq[i];
    b->txq_n = 0; /* (before the report: a frame the core sends again is queued into the now empty record) */
    for (int i = 0; i < n; i++) hal_core_tx_lost(k, &lost[i]);
    return n;
}

void HAL_FDCAN_TxEventFifoCallback(FDCAN_HandleTypeDef *h, uint32_t its) {
    if (its & FDCAN_IT_TX_EVT_FIFO_NEW_DATA) drain_events(bus_of(h));
}

void HAL_FDCAN_ErrorStatusCallback(FDCAN_HandleTypeDef *h, uint32_t its) {
    int k = bus_of(h);
    hbus *b = &g_can[k];
    char line[96];
    if (its & (FDCAN_IT_BUS_OFF | FDCAN_IT_ERROR_PASSIVE)) {
        fw_log_alert(line, sizeof line, k, its, (int64_t)(hal_ticks() / (BOARD_TICK_HZ / 1000000U)),
                     (int64_t)(b->last_tx / (BOARD_TICK_HZ / 1000000U)), (int64_t)(b->last_rx / (BOARD_TICK_HZ / 1000000U)), hal_outstanding(k));
        say(line);
    }
    if (its & FDCAN_IT_BUS_OFF) {
        b->bus_offs++;
        hal_core_bus_off(k); /* the core is quiet on this bus first: a frame it must send again waits for the recovery (fw_ctl.c) */
        lose_queued(k);      /* the controller's reset takes what was queued */
        CLEAR_BIT(h->Instance->CCCR, FDCAN_CCCR_INIT); /* recovery starts */
    }
}

/* at one priority the NVIC takes pending interrupts lowest number first: FDCAN2 (86) waits while TIM2 (28, re-pended whenever
 * work is due) or USB (20) are pending, so its TX events left the 3-deep FIFO booked full (reads and F5s refused, a leg unread for
 * 500 ms) and its replies late. The tick event therefore takes both buses' events first (#755) */
void hal_can_poll(void) {
    for (int k = 0; k < CAN_N; k++) {
        ISR_ENTER();
        HAL_FDCAN_IRQHandler(&g_can[k].h);
        ISR_LEAVE(k == BOARD_BUS_FDCAN1 ? ISR_CAN1 : ISR_CAN2); /* (counted like the vector's own run: the poll comes before the tick event's t0, so these cycles are in no other count) */
    }
}

/* protocol errors (the HAL calls this on every interrupt until ErrorCode is cleared): a frame collision or a bit error
 * in the arbitration phase is the same-id collision C2 exists to prevent, so it is a line of its own */
void HAL_FDCAN_ErrorCallback(FDCAN_HandleTypeDef *h) {
    static fw_gate said[CAN_N]; /* a bus with no ACK raises this per retransmission, thousands a second by the bit times (#632, not measured): the counters count them all, the line and the trace are bounded */
    int k = bus_of(h);
    hbus *b = &g_can[k];
    uint32_t code = h->ErrorCode;
    h->ErrorCode = HAL_FDCAN_ERROR_NONE;
    if (code & HAL_FDCAN_ERROR_PROTOCOL_ARBT) b->arb_lost++;
    if (code & FDCAN_IR_PED) b->proto_errs++;
#ifdef HAL_ERRCB_UNGATED /* drg_st10_prof_ungated, the A arm of the #632 test: a line (and the trace) for every event, as the image that restarted on 12-12 did */
    (void)said;
    if (!(code & (HAL_FDCAN_ERROR_PROTOCOL_ARBT | FDCAN_IR_PED))) return;
#else
    if (!(code & (HAL_FDCAN_ERROR_PROTOCOL_ARBT | FDCAN_IR_PED)) || !fw_gate_pass(&said[k], hal_ticks(), BOARD_TICK_HZ / 10U)) return;
#endif
#ifdef HAL_TRACE
    {
        FDCAN_ErrorCountersTypeDef ec;
        FDCAN_ProtocolStatusTypeDef ps;
        HAL_FDCAN_GetErrorCounters(h, &ec);
        HAL_FDCAN_GetProtocolStatus(h, &ps);
        uint8_t d[3] = {(uint8_t)ec.TxErrorCnt, (uint8_t)ec.RxErrorCnt, (uint8_t)(code >> 16)};
        hal_trace(k, 'E', ps.LastErrorCode, 3, d, (uint32_t)hal_ticks());
    }
#endif
    char line[96];
    fw_log_alert(line, sizeof line, k, code, (int64_t)(hal_ticks() / (BOARD_TICK_HZ / 1000000U)),
                 (int64_t)(b->last_tx / (BOARD_TICK_HZ / 1000000U)), (int64_t)(b->last_rx / (BOARD_TICK_HZ / 1000000U)), hal_outstanding(k));
    say(line);
}

/* once a wake (800 Hz): stuck TX frames; once a second: the S lines */
void hal_can_watch(double now) {
    static double next_s;
    uint64_t ticks = hal_ticks();
    for (int k = 0; k < CAN_N; k++) {
        hbus *b = &g_can[k];
        if (b->txq_n > 0 && ticks - b->since > (uint64_t)(BOARD_TX_STUCK_S * BOARD_TICK_HZ)) {
            HAL_FDCAN_AbortTxRequest(&b->h, FDCAN_TX_BUFFER0 | FDCAN_TX_BUFFER1 | FDCAN_TX_BUFFER2);
            int n = lose_queued(k);
            char line[64];
            _Static_assert(sizeof "E a CAN frame stuck 20 ms in the TX FIFO: cancelled\n" <= sizeof line, "the line is cut and the next one glued on (#518: it was 52 bytes in a 48-byte buffer)");
            fw_log_error(line, sizeof line, "a CAN frame stuck 20 ms in the TX FIFO: cancelled");
            say(line);
            for (int i = 0; i < n; i++) hal_core_tx_cancelled(k); /* (each of the cancelled frames leaves the core's wire book) */
        }
    }
    if (now < next_s) return;
    next_s = now + 1.0;
    for (int k = 0; k < CAN_N; k++) {
        FDCAN_ErrorCountersTypeDef ec;
        FDCAN_ProtocolStatusTypeDef ps;
        char line[96];
        HAL_FDCAN_GetErrorCounters(&g_can[k].h, &ec);
        HAL_FDCAN_GetProtocolStatus(&g_can[k].h, &ps);
        const char *state = ps.BusOff ? "BUS_OFF" : ps.ErrorPassive ? "PASSIVE" : ps.Warning ? "WARNING" : "RUNNING";
        fw_log_status(line, sizeof line, k, state, (int)ec.TxErrorCnt, (int)ec.RxErrorCnt, g_can[k].rx_lost, g_can[k].proto_errs,
                      g_can[k].arb_lost, g_can[k].tx_full);
        say(line);
    }
}
