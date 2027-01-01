/* The FDCAN buses (board.h BOARD_DRIVE_CAN_LIST)' state, shared by hal_can.c (set-up, transmit) and hal_can_irq.c (events, supervision). */
#ifndef HAL_CAN_H
#define HAL_CAN_H
#include "fw_cfg.h" /* FW_NB: the machine's buses */
#include "hal_port.h"

#define CAN_N FW_NB
#define TXQ 3 /* frames waiting in a bus' TX FIFO we remember: the FIFO's depth (SRAMCAN_TFQ_NBR) */

typedef struct {
    FDCAN_HandleTypeDef h;
    fw_frame txq[TXQ];     /* the frames queued, oldest first: a TX event is the oldest's */
    int txq_n;
    uint64_t since;        /* when the oldest was queued (timer ticks) */
    uint32_t tx_full, rx_lost, bus_offs, proto_errs, arb_lost, strays;
    uint64_t last_tx, last_rx; /* ticks */
} hbus;

extern hbus g_can[CAN_N];

/* both buses' waiting frames and TX events, handled here and now (from an interrupt of the core's priority) */
void hal_can_poll(void);
#endif
