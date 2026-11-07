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

/* ---- time ---- */
uint64_t now_us(void) {
    static uint32_t last;
    static uint64_t hi;
    uint32_t c = TIM2->CNT;
    if (c < last) hi += 1ULL << 32;
    last = c;
    return hi | c;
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
    __disable_irq(); /* usb_cdc.c's ring is also touched by the transfer-done interrupt */
    hal_usb_write(NULL, (const uint8_t *)s, (size_t)n < sizeof s ? (size_t)n : sizeof s - 1, false);
    __enable_irq();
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
    hdr.TxEventFifoControl = FDCAN_NO_TX_EVENTS;
    if (HAL_FDCAN_AddMessageToTxFifoQ(&can[k], &hdr, (uint8_t *)f->d) != HAL_OK) out("E tx b%d\n", k + 1);
    else if (!tx_since[k]) tx_since[k] = now_us();
}

bool transmit(const frame *f) {
    bool any = false;
    for (int k = 0; k < N_BUS; k++) {
        if (can[k].Instance->CCCR & FDCAN_CCCR_INIT) continue; /* bus-off (nothing on it, or a fault): R brings it back */
        can_tx(k, f);
        any = true;
    }
    if (!any) out("E all buses off\n");
    return any;
}

void u64s(char *s, uint64_t v) { /* newlib-nano's printf has no %llu */
    char t[21];
    int n = 0;
    do t[n++] = (char)('0' + v % 10); while (v /= 10);
    while (n) *s++ = t[--n];
    *s = 0;
}

bool can_rx(int k, frame *f) {
    FDCAN_RxHeaderTypeDef rh;
    if (HAL_FDCAN_GetRxFifoFillLevel(&can[k], FDCAN_RX_FIFO0) == 0 || HAL_FDCAN_GetRxMessage(&can[k], FDCAN_RX_FIFO0, &rh, f->d) != HAL_OK)
        return false;
    f->id = (uint16_t)rh.Identifier;
    f->n = (uint8_t)(rh.DataLength > 8 ? 8 : rh.DataLength);
    return true;
}

void can_watch(void) {
    for (int k = 0; k < N_BUS; k++) {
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
        out("S %s %lu %lu 0 0 0 0 b%d\n", st, (unsigned long)(ecr & FDCAN_ECR_TEC), (unsigned long)((ecr & FDCAN_ECR_REC) >> FDCAN_ECR_REC_Pos), k + 1);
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
