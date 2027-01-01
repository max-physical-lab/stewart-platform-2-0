/* The FDCANs (controller-g474 §4): classic CAN, standard ids, 500 kbit/s from the board's CAN clock at its sample point;
 * a range filter for the drives' addresses 1-FW_N into RX FIFO0, the rest rejected; the TX FIFO in FIFO
 * (not queue) mode, so frames leave in the order the core queued them; TIM3 as the external timestamp source, so
 * every RX frame and every TX event carries its start-of-frame time. */
#include <string.h>

#include "fw_bittime.h"
#include "fw_cfg.h" /* FW_CAN_RATE: the one bit rate of the port and the core */
#include "fw_canbits.h"
#include "hal_can.h"
#include "fw_wire.h"
_Static_assert(CAN_N == FW_BUSES, "the bus count the core reports (fw_wire.h) is the HAL's");

hbus g_can[CAN_N];

/* the HAL's DataLength is the DLC code itself (0-8 bytes: FDCAN_DLC_BYTES_n == n). A HAL that encodes it as n << 16 breaks this build
 * instead of sending frames of the wrong length (and indexing its DLC table far past the end) */
_Static_assert(FDCAN_DLC_BYTES_0 == 0U && FDCAN_DLC_BYTES_2 == 2U && FDCAN_DLC_BYTES_8 == 8U, "FDCAN_DLC_BYTES_n must be n");

typedef struct {
    FDCAN_GlobalTypeDef *inst;
    GPIO_TypeDef *rx_port, *tx_port;
    uint16_t rx_pin, tx_pin;
    uint32_t af;
    IRQn_Type irq;
} pins;

#define X(inst, rxp, rxpin, txp, txpin, af, irq) {inst, rxp, txp, rxpin, txpin, af, irq},
static const pins PINS[] = {BOARD_DRIVE_CAN_LIST};
#undef X
_Static_assert(sizeof PINS / sizeof PINS[0] == CAN_N, "board.h's bus list is the machine's");

static void gpio_af(GPIO_TypeDef *port, uint16_t pin, uint32_t af) {
    GPIO_InitTypeDef g = {0};
    g.Pin = pin;
    g.Mode = GPIO_MODE_AF_PP;
    g.Pull = GPIO_NOPULL;
    g.Speed = GPIO_SPEED_FREQ_VERY_HIGH;
    g.Alternate = af;
    HAL_GPIO_Init(port, &g);
}

void HAL_FDCAN_MspInit(FDCAN_HandleTypeDef *h) {
    __HAL_RCC_FDCAN_CLK_ENABLE();
    __HAL_RCC_GPIOA_CLK_ENABLE(); /* every port board.h may put a FDCAN on */
    __HAL_RCC_GPIOB_CLK_ENABLE();
    __HAL_RCC_GPIOD_CLK_ENABLE();
    for (int k = 0; k < CAN_N; k++) {
        if (h->Instance != PINS[k].inst) continue;
        gpio_af(PINS[k].rx_port, PINS[k].rx_pin, PINS[k].af);
        gpio_af(PINS[k].tx_port, PINS[k].tx_pin, PINS[k].af);
        HAL_NVIC_SetPriority(PINS[k].irq, HAL_PRIO_CORE, 0);
        HAL_NVIC_EnableIRQ(PINS[k].irq);
    }
}

static void fail(void) { hal_halt(); } /* (the IWDG, not a spin: hal_halt.c) */

static void init_bus(int k, const fw_bittime *bt) {
    FDCAN_HandleTypeDef *h = &g_can[k].h;
    h->Instance = PINS[k].inst;
    h->Init.ClockDivider = FDCAN_CLOCK_DIV1;
    h->Init.FrameFormat = FDCAN_FRAME_CLASSIC;
    h->Init.Mode = FDCAN_MODE_NORMAL;
    h->Init.AutoRetransmission = ENABLE; /* a collision can only be the same id (C2 removes it); the stuck-frame watchdog covers the rest */
    h->Init.TransmitPause = DISABLE;
    h->Init.ProtocolException = DISABLE;
    h->Init.NominalPrescaler = bt->presc;
    h->Init.NominalSyncJumpWidth = bt->sjw;
    h->Init.NominalTimeSeg1 = bt->seg1;
    h->Init.NominalTimeSeg2 = bt->seg2;
    h->Init.DataPrescaler = 1;
    h->Init.DataSyncJumpWidth = 1;
    h->Init.DataTimeSeg1 = 1;
    h->Init.DataTimeSeg2 = 1;
    h->Init.StdFiltersNbr = 1;
    h->Init.ExtFiltersNbr = 0;
    h->Init.TxFifoQueueMode = FDCAN_TX_FIFO_OPERATION;
    if (HAL_FDCAN_Init(h) != HAL_OK) fail();

    FDCAN_FilterTypeDef f = {0};
    f.IdType = FDCAN_STANDARD_ID;
    f.FilterIndex = 0;
    f.FilterType = FDCAN_FILTER_RANGE; /* the drives' addresses; which are on THIS bus is the core's to say (a stray is counted) */
    f.FilterConfig = FDCAN_FILTER_TO_RXFIFO0;
#ifdef HAL_TRACE /* the recorder sees every frame on the wire, strays too */
    f.FilterID1 = 0;
    f.FilterID2 = 0x7FF;
    if (HAL_FDCAN_ConfigFilter(h, &f) != HAL_OK) fail();
    if (HAL_FDCAN_ConfigGlobalFilter(h, FDCAN_ACCEPT_IN_RX_FIFO0, FDCAN_ACCEPT_IN_RX_FIFO0, FDCAN_FILTER_REMOTE, FDCAN_FILTER_REMOTE) != HAL_OK) fail();
#else
    f.FilterID1 = 1;
    f.FilterID2 = FW_N;
    if (HAL_FDCAN_ConfigFilter(h, &f) != HAL_OK) fail();
    if (HAL_FDCAN_ConfigGlobalFilter(h, FDCAN_REJECT, FDCAN_REJECT, FDCAN_REJECT_REMOTE, FDCAN_REJECT_REMOTE) != HAL_OK) fail();
#endif
    if (HAL_FDCAN_ConfigTimestampCounter(h, FDCAN_TIMESTAMP_PRESC_1) != HAL_OK) fail();
    HAL_FDCAN_EnableTimestampCounter(h, FDCAN_TIMESTAMP_EXTERNAL);
    HAL_FDCAN_ConfigInterruptLines(h, FDCAN_IT_GROUP_RX_FIFO0 | FDCAN_IT_GROUP_TX_FIFO_ERROR | FDCAN_IT_GROUP_MISC |
                                          FDCAN_IT_GROUP_PROTOCOL_ERROR | FDCAN_IT_GROUP_BIT_LINE_ERROR,
                                   FDCAN_INTERRUPT_LINE0);
    if (HAL_FDCAN_ActivateNotification(h, FDCAN_IT_RX_FIFO0_NEW_MESSAGE | FDCAN_IT_RX_FIFO0_MESSAGE_LOST | FDCAN_IT_TX_EVT_FIFO_NEW_DATA |
                                               FDCAN_IT_BUS_OFF | FDCAN_IT_ERROR_PASSIVE | FDCAN_IT_ARB_PROTOCOL_ERROR,
                                       0) != HAL_OK)
        fail();
    if (HAL_FDCAN_Start(h) != HAL_OK) fail();
}

void hal_can_init(void) {
    fw_bittime bt;
    fw_can_bits_init(); /* the stuffing and CRC tables, before any frame: the first one would build them inside an interrupt */
    __HAL_RCC_GPIOA_CLK_ENABLE();
    __HAL_RCC_GPIOC_CLK_ENABLE();
#define X(port, pin, level) /* a transceiver's switch (board.h), on before its FDCAN starts */ \
    do { \
        GPIO_InitTypeDef g = {.Pin = (pin), .Mode = GPIO_MODE_OUTPUT_PP, .Pull = GPIO_NOPULL, .Speed = GPIO_SPEED_FREQ_LOW}; \
        HAL_GPIO_WritePin(port, pin, level); \
        HAL_GPIO_Init(port, &g); \
    } while (0);
    BOARD_CAN_ON_PINS
#undef X
    /* the kernel clock and sample point are the board's (hal_clock.c selects the source) */
    if (!fw_bittime_choose(BOARD_CAN_CLK_HZ, (uint32_t)FW_CAN_RATE, BOARD_CAN_SAMPLE, &bt)) fail();
    bt.sjw = bt.seg2 < BOARD_CAN_SJW_MAX ? bt.seg2 : BOARD_CAN_SJW_MAX;
    __HAL_RCC_FDCAN_CLK_ENABLE();
    for (int k = 0; k < CAN_N; k++) init_bus(k, &bt);
}

/* the bus's error counters (ECR: TEC bits 0-7, REC bits 8-14), 10 Hz into HEALTH */
void hal_can_ec(void *ctx, int bus, uint8_t *tec, uint8_t *rec) {
    (void)ctx;
    uint32_t ecr = g_can[bus].h.Instance->ECR;
    *tec = (uint8_t)(ecr & FDCAN_ECR_TEC);
    *rec = (uint8_t)((ecr & FDCAN_ECR_REC) >> FDCAN_ECR_REC_Pos);
}

/* a frame from the core into bus `bus`' TX FIFO. The core sends only when the wire is meant to be free, so the FIFO is
 * normally empty. A full one (the FIFO is 3 deep) is counted and refused: the core sends a read or an F5 again (C2, the next tick)
 * and keeps a control frame (0x92 F3 F7 0x3D) in its own queue until the port takes it (fw_ctl.c). */
bool hal_can_tx(void *ctx, int bus, const fw_frame *fr) {
    hbus *b = &g_can[bus];
    FDCAN_TxHeaderTypeDef hdr = {0};
    hdr.Identifier = fr->id;
    hdr.IdType = FDCAN_STANDARD_ID;
    hdr.TxFrameType = FDCAN_DATA_FRAME;
    hdr.DataLength = fr->dlc; /* FDCAN_DLC_BYTES_n is n (asserted above) */
    hdr.ErrorStateIndicator = FDCAN_ESI_ACTIVE;
    hdr.BitRateSwitch = FDCAN_BRS_OFF;
    hdr.FDFormat = FDCAN_CLASSIC_CAN;
    hdr.TxEventFifoControl = FDCAN_STORE_TX_EVENTS; /* the event carries the SOF timestamp (fw_tx_done) */
    hdr.MessageMarker = 0;
    if (b->txq_n == TXQ || HAL_FDCAN_AddMessageToTxFifoQ(&b->h, &hdr, (uint8_t *)fr->d) != HAL_OK) {
        b->tx_full++;
        return false;
    }
    hal_trace(bus, 'Q', fr->id, fr->dlc, fr->d, (uint32_t)hal_ticks());
    if (b->txq_n == 0) b->since = hal_ticks();
    b->txq[b->txq_n++] = *fr;
    return true;
}
