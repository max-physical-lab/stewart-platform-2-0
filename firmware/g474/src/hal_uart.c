/* The debug console: the lines of firmware/g474/core/fw_log.h on the ST-LINK's virtual COM port (115200 8N1), interrupt-driven out of a
 * ring so a line never waits for the wire. A full ring drops the line (the counter says so). One writer (#518): the thread writes the
 * history and the ring (fw_console_put, firmware/g474/core/fw_diag.c); a line an interrupt says waits in irq_q and the thread writes it first, whole
 * and in order. Same interrupt priority as the core's, so the ring needs no lock: the thread is its only writer. */
#include <string.h>

#include "fw_diag.h"
#include "hal_port.h"

static UART_HandleTypeDef hu;
static uint8_t ring[BOARD_CONSOLE_RING];
static size_t head, tail, in_flight;
uint32_t console_dropped;
static fw_hist hist; /* the last lines, whatever the UART did: `LOG!` over the USB link dumps them (usb_link.c, firmware/g474/core/fw_diag.c) */
static fw_irq_q irq_q; /* the lines an interrupt said, until the thread writes them */

const fw_hist *hal_console_ring(void) { return &hist; }

static void start(void) {
    if (in_flight || head == tail) return;
    in_flight = head > tail ? head - tail : sizeof ring - tail; /* the contiguous part */
    if (HAL_UART_Transmit_IT(&hu, &ring[tail], (uint16_t)in_flight) != HAL_OK) in_flight = 0; /* (else the console would wait for a completion that is not coming) */
}

/* the thread's writer's output: the UART ring (a line that does not fit is dropped and counted) */
static void console_out(void *ctx, const char *s, size_t n) {
    (void)ctx;
    if ((tail - head - 1 + sizeof ring) % sizeof ring < n) {
        console_dropped++;
        return;
    }
    for (size_t i = 0; i < n; i++) ring[(head + i) % sizeof ring] = (uint8_t)s[i];
    head = (head + n) % sizeof ring;
    start();
}

void hal_console(void *ctx, const char *line) {
    (void)ctx;
    size_t n = strlen(line);
    if (line[0] == 'X') hal_trace_freeze(); /* a request given up on: the wire's last moments stay (hal_trace.c), at the moment it is said */
    if (__get_IPSR() != 0U) { /* said in an interrupt: queued, the thread writes it (hal_console_flush, or its next line) */
        fw_irq_put(&irq_q, line, n);
        return;
    }
    fw_console_put(&hist, &irq_q, console_out, NULL, line, n);
}

/* the main loop's turn: the interrupts' lines go out now (the loop wakes at least every heartbeat) */
void hal_console_flush(void) { fw_console_put(&hist, &irq_q, console_out, NULL, NULL, 0); }

void HAL_UART_TxCpltCallback(UART_HandleTypeDef *h) {
    tail = (tail + in_flight) % sizeof ring;
    in_flight = 0;
    start();
}

void HAL_UART_MspInit(UART_HandleTypeDef *h) {
    if (h->Instance != BOARD_CONSOLE_UART) return;
    __HAL_RCC_USART2_CLK_ENABLE();
    __HAL_RCC_GPIOA_CLK_ENABLE();
    GPIO_InitTypeDef g = {0};
    g.Pin = GPIO_PIN_2 | GPIO_PIN_3;
    g.Mode = GPIO_MODE_AF_PP;
    g.Pull = GPIO_NOPULL;
    g.Speed = GPIO_SPEED_FREQ_LOW;
    g.Alternate = GPIO_AF7_USART2;
    HAL_GPIO_Init(GPIOA, &g);
    HAL_NVIC_SetPriority(USART2_IRQn, HAL_PRIO_CORE, 0);
    HAL_NVIC_EnableIRQ(USART2_IRQn);
}

void USART2_IRQHandler(void) { HAL_UART_IRQHandler(&hu); }

void hal_uart_init(void) {
    hu.Instance = BOARD_CONSOLE_UART;
    hu.Init.BaudRate = BOARD_CONSOLE_BAUD;
    hu.Init.WordLength = UART_WORDLENGTH_8B;
    hu.Init.StopBits = UART_STOPBITS_1;
    hu.Init.Parity = UART_PARITY_NONE;
    hu.Init.Mode = UART_MODE_TX;
    hu.Init.HwFlowCtl = UART_HWCONTROL_NONE;
    hu.Init.OverSampling = UART_OVERSAMPLING_16;
    HAL_UART_Init(&hu);
}
