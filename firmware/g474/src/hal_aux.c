/* The ESP32-C3 link on USART3 (board.h BOARD_AUX_*; the protocol is firmware/g474/core/fw_aux.h). Registers, not the HAL UART driver: its
 * one TxCplt callback is the console's (hal_uart.c).
 *
 * Receive: one byte every 87 us at 115200, while a core interrupt (a tick event, ~220 us) can hold HAL_PRIO_CORE longer than that: at
 * that priority the bytes overran (bench 2026-12-04: 2.6 % of bytes lost, half the lines bad). So the USART interrupt runs above the core
 * (HAL_PRIO_AUX) with its 8-byte FIFO on, touches nothing but a single-producer ring and an error count, and the core takes the bytes
 * at its own priority on each tick event (hal_aux_drain). Transmit: the 1 Hz line goes out of a small buffer on TXE interrupts. */
#include <string.h>

#include "hal_port.h"

extern fw_app g_app;

#define RING 512U /* bytes: ~0.5 s of the ESP's 50 lines/s, far beyond any gap between two tick events */
static uint8_t ring[RING];
static volatile uint32_t head;   /* written by the interrupt only */
static uint32_t tail;            /* read and written by the core only */
static volatile uint32_t errs;   /* receive errors: overrun, framing, noise, parity, and bytes the full ring dropped */
static uint32_t errs_seen;

static char tx[NMEA_MAX + 4];
static volatile size_t tx_n, tx_i; /* the line going out, and how much of it has */

void hal_aux_init(void) {
    __HAL_RCC_USART3_CLK_ENABLE();
    __HAL_RCC_GPIOB_CLK_ENABLE();
    GPIO_InitTypeDef g = {0};
    g.Pin = BOARD_AUX_PINS;
    g.Mode = GPIO_MODE_AF_PP;
    g.Pull = GPIO_PULLUP; /* RX idles high when the ESP is unplugged: no noise read as bytes */
    g.Speed = GPIO_SPEED_FREQ_LOW;
    g.Alternate = BOARD_AUX_AF;
    HAL_GPIO_Init(BOARD_AUX_PORT, &g);
    USART_TypeDef *u = BOARD_AUX_UART;
    u->CR1 = 0;
    u->PRESC = 0;
    u->BRR = (HAL_RCC_GetPCLK1Freq() + BOARD_AUX_BAUD / 2U) / BOARD_AUX_BAUD; /* oversampling 16 */
    u->CR2 = 0;
    u->CR3 = USART_CR3_EIE; /* framing, noise and overrun raise the interrupt too */
    u->ICR = 0xFFFFFFFFU;
    u->CR1 = USART_CR1_FIFOEN; /* (FIFOEN only while UE = 0) */
    u->CR1 |= USART_CR1_TE | USART_CR1_RE | USART_CR1_RXNEIE_RXFNEIE | USART_CR1_UE;
    HAL_NVIC_SetPriority(BOARD_AUX_IRQ, HAL_PRIO_AUX, 0);
    HAL_NVIC_EnableIRQ(BOARD_AUX_IRQ);
}

void hal_aux_drain(double now) {
    uint32_t h = head, e = errs;
    uint32_t new_errs = e - errs_seen;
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
    if (tx_i < tx_n || n > sizeof tx) return; /* the last line is still going out (115200 baud: 1.2 ms for 14 bytes, a second apart) */
    memcpy(tx, p, n);
    tx_i = 0;
    tx_n = n;
    BOARD_AUX_UART->CR1 |= USART_CR1_TXEIE_TXFNFIE; /* (the interrupt touches CR1 only while TXEIE is set: no race on it) */
}

void USART3_IRQHandler(void) {
    USART_TypeDef *u = BOARD_AUX_UART;
    uint32_t isr;
    while ((isr = u->ISR) & (USART_ISR_RXNE_RXFNE | USART_ISR_ORE | USART_ISR_FE | USART_ISR_NE | USART_ISR_PE)) {
        if (isr & (USART_ISR_ORE | USART_ISR_FE | USART_ISR_NE | USART_ISR_PE)) {
            errs = errs + 1U;
            u->ICR = USART_ICR_ORECF | USART_ICR_FECF | USART_ICR_NECF | USART_ICR_PECF;
        }
        if (isr & USART_ISR_RXNE_RXFNE) {
            uint8_t b = (uint8_t)u->RDR; /* (reading RDR pops the FIFO) */
            uint32_t h = head, next = (h + 1U) % RING;
            if (next == tail) errs = errs + 1U; /* the ring is full: the byte is dropped, and counted */
            else ring[h] = b, head = next;
        }
    }
    if ((u->CR1 & USART_CR1_TXEIE_TXFNFIE) && (u->ISR & USART_ISR_TXE_TXFNF)) {
        if (tx_i < tx_n) u->TDR = (uint8_t)tx[tx_i], tx_i = tx_i + 1U;
        if (tx_i >= tx_n) u->CR1 &= ~USART_CR1_TXEIE_TXFNFIE;
    }
}
