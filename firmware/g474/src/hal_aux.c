/* The ESP32-C3 link on USART3 (board.h BOARD_AUX_*; the protocol is firmware/g474/core/fw_aux.h). Registers, not the HAL UART driver: its
 * one TxCplt callback is the console's (hal_uart.c).
 *
 * Receive: DMA1 channel 1 writes every byte into a circular ring with no interrupt per byte, and the core takes the new bytes at its own
 * priority on each tick event (hal_aux_drain; the ring's write position is RING - CNDTR). Why: a core interrupt (a tick event, ~220 us)
 * holds HAL_PRIO_CORE longer than a byte takes (87 us at 115200, 10 us at 1 Mbaud), so a receive interrupt at that priority overran
 * (bench 2026-12-04: half the lines bad), and one interrupt per byte above the core costs the control loop at a high baud. The USART
 * interrupt (HAL_PRIO_AUX) only counts receive errors and sends the 1 Hz line out of a small buffer on TXE. A ring lapped between two
 * drains loses bytes without an error count; RING holds 10 ms at 1 Mbaud against a drain every tick event, and lost bytes still show
 * as bad lines and missed sequence numbers (fw_aux.h). */
#include <string.h>

#include "hal_port.h"

extern fw_app g_app;

#define RING 1024U /* bytes */
#define RX_DMA DMA1_Channel1
#define RX_MUX DMAMUX1_Channel0 /* (DMA1 channel 1's request line) */
static uint8_t ring[RING];
static uint32_t tail;          /* read and written by the core only */
static volatile uint32_t errs; /* receive errors: overrun, framing, noise, parity */
static uint32_t errs_seen;

static char tx[NMEA_MAX + 4];
static volatile size_t tx_n, tx_i; /* the line going out, and how much of it has */

void hal_aux_init(void) {
    __HAL_RCC_USART3_CLK_ENABLE();
    __HAL_RCC_GPIOB_CLK_ENABLE();
    __HAL_RCC_DMAMUX1_CLK_ENABLE();
    __HAL_RCC_DMA1_CLK_ENABLE();
    GPIO_InitTypeDef g = {0};
    g.Pin = BOARD_AUX_PINS;
    g.Mode = GPIO_MODE_AF_PP;
    g.Pull = GPIO_PULLUP; /* RX idles high when the ESP is unplugged: no noise read as bytes */
    g.Speed = GPIO_SPEED_FREQ_HIGH; /* (edges for a Mbaud TX) */
    g.Alternate = BOARD_AUX_AF;
    HAL_GPIO_Init(BOARD_AUX_PORT, &g);
    USART_TypeDef *u = BOARD_AUX_UART;
    u->CR1 = 0;
    u->PRESC = 0;
    u->BRR = (HAL_RCC_GetPCLK1Freq() + BOARD_AUX_BAUD / 2U) / BOARD_AUX_BAUD; /* oversampling 16 */
    u->CR2 = 0;
    u->CR3 = USART_CR3_EIE | USART_CR3_DMAR; /* errors raise the interrupt; bytes go to the DMA, which keeps going after one (DDRE = 0) */
    u->ICR = 0xFFFFFFFFU;
    RX_DMA->CCR = 0;
    RX_MUX->CCR = DMA_REQUEST_USART3_RX;
    RX_DMA->CPAR = (uint32_t)&u->RDR;
    RX_DMA->CMAR = (uint32_t)ring;
    RX_DMA->CNDTR = RING;
    RX_DMA->CCR = DMA_CCR_PL_1 | DMA_CCR_MINC | DMA_CCR_CIRC | DMA_CCR_EN; /* byte to byte, peripheral to memory, high priority */
    u->CR1 = USART_CR1_FIFOEN; /* (FIFOEN only while UE = 0) */
    u->CR1 |= USART_CR1_TE | USART_CR1_RE | USART_CR1_UE;
    HAL_NVIC_SetPriority(BOARD_AUX_IRQ, HAL_PRIO_AUX, 0);
    HAL_NVIC_EnableIRQ(BOARD_AUX_IRQ);
}

void hal_aux_drain(double now) {
    uint32_t h = (RING - RX_DMA->CNDTR) % RING; /* (CNDTR reloads to RING after the last byte of a lap) */
    uint32_t e = errs, new_errs = e - errs_seen;
    errs_seen = e;
    while (tail != h) {
        uint32_t end = h > tail ? h : RING; /* the contiguous part */
        fw_app_aux_rx(&g_app, now, &ring[tail], end - tail, new_errs);
        new_errs = 0;
        tail = end % RING;
    }
    if (new_errs) fw_app_aux_rx(&g_app, now, NULL, 0, new_errs);
}

void hal_aux_write(void *ctx, const char *p, size_t n) {
    (void)ctx;
    if (tx_i < tx_n || n > sizeof tx) return; /* the last line is still going out (14 bytes take 0.14 ms at 1 Mbaud, and they go a second apart) */
    memcpy(tx, p, n);
    tx_i = 0;
    tx_n = n;
    BOARD_AUX_UART->CR1 |= USART_CR1_TXEIE_TXFNFIE; /* (the interrupt touches CR1 only while TXEIE is set: no race on it) */
}

void USART3_IRQHandler(void) {
    USART_TypeDef *u = BOARD_AUX_UART;
    if (u->ISR & (USART_ISR_ORE | USART_ISR_FE | USART_ISR_NE | USART_ISR_PE)) {
        errs = errs + 1U;
        u->ICR = USART_ICR_ORECF | USART_ICR_FECF | USART_ICR_NECF | USART_ICR_PECF;
    }
    if ((u->CR1 & USART_CR1_TXEIE_TXFNFIE) && (u->ISR & USART_ISR_TXE_TXFNF)) {
        if (tx_i < tx_n) u->TDR = (uint8_t)tx[tx_i], tx_i = tx_i + 1U;
        if (tx_i >= tx_n) u->CR1 &= ~USART_CR1_TXEIE_TXFNFIE;
    }
}
