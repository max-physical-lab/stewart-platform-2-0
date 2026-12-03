/* The ESP32-C3 link on USART3 (board.h BOARD_AUX_*; the protocol is firmware/g474/core/fw_aux.h). Registers, not the HAL UART driver: its one
 * TxCplt callback is the console's (hal_uart.c). Each received byte goes into the core from the interrupt at HAL_PRIO_CORE, so it
 * needs no lock; a receive error (overrun, framing, noise) is cleared and counted. The 1 Hz line goes out of a small buffer on
 * TXE interrupts: nothing waits for the wire. */
#include <string.h>

#include "hal_port.h"

extern fw_app g_app;

static char tx[NMEA_MAX + 4];
static size_t tx_n, tx_i; /* the line going out, and how much of it has */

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
    u->CR1 = USART_CR1_TE | USART_CR1_RE | USART_CR1_RXNEIE_RXFNEIE | USART_CR1_UE;
    HAL_NVIC_SetPriority(BOARD_AUX_IRQ, HAL_PRIO_CORE, 0);
    HAL_NVIC_EnableIRQ(BOARD_AUX_IRQ);
}

void hal_aux_write(void *ctx, const char *p, size_t n) {
    (void)ctx;
    if (tx_i < tx_n || n > sizeof tx) return; /* the last line is still going out (115200 baud: 1.2 ms for 14 bytes, a second apart) */
    memcpy(tx, p, n);
    tx_n = n, tx_i = 0;
    BOARD_AUX_UART->CR1 |= USART_CR1_TXEIE_TXFNFIE;
}

void USART3_IRQHandler(void) {
    USART_TypeDef *u = BOARD_AUX_UART;
    uint32_t isr = u->ISR, err = 0;
    if (isr & (USART_ISR_ORE | USART_ISR_FE | USART_ISR_NE | USART_ISR_PE)) {
        err = 1;
        u->ICR = USART_ICR_ORECF | USART_ICR_FECF | USART_ICR_NECF | USART_ICR_PECF;
    }
    if (isr & USART_ISR_RXNE_RXFNE) {
        uint8_t b = (uint8_t)u->RDR; /* (reading RDR clears RXNE) */
        fw_app_aux_rx(&g_app, hal_now(), &b, 1, err);
    } else if (err) {
        fw_app_aux_rx(&g_app, hal_now(), NULL, 0, err);
    }
    if ((u->CR1 & USART_CR1_TXEIE_TXFNFIE) && (isr & USART_ISR_TXE_TXFNF)) {
        if (tx_i < tx_n) u->TDR = (uint8_t)tx[tx_i++];
        if (tx_i >= tx_n) u->CR1 &= ~USART_CR1_TXEIE_TXFNFIE;
    }
}
