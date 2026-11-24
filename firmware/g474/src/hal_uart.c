/* The debug console: the lines of core/fw_log.h on the ST-LINK's virtual COM port (115200 8N1), interrupt-driven out of a
 * ring so a line never waits for the wire. A full ring drops the line (the counter says so). Same interrupt priority as
 * the core's, so the ring needs no lock. */
#include <string.h>

#include "hal_port.h"

static UART_HandleTypeDef hu;
static uint8_t ring[1024];
static size_t head, tail, in_flight;
uint32_t console_dropped;
static char hist[1536]; /* the last lines, whatever the UART did: `LOG!` over the USB link dumps them (main.c) */
static size_t hist_n;

size_t hal_console_history(char *out, size_t max) { /* the oldest first, up to `max` bytes */
    size_t n = hist_n < sizeof hist ? hist_n : sizeof hist, from = hist_n - n;
    if (n > max) { from += n - max; n = max; }
    for (size_t i = 0; i < n; i++) out[i] = hist[(from + i) % sizeof hist];
    return n;
}

static void start(void) {
    if (in_flight || head == tail) return;
    in_flight = head > tail ? head - tail : sizeof ring - tail; /* the contiguous part */
    if (HAL_UART_Transmit_IT(&hu, &ring[tail], (uint16_t)in_flight) != HAL_OK) in_flight = 0; /* (else the console would wait for a completion that is not coming) */
}

void hal_console(void *ctx, const char *line) {
    (void)ctx;
    if (line[0] == 'X') hal_trace_freeze(); /* a request given up on: the wire's last moments stay (hal_trace.c) */
    size_t n = strlen(line);
    for (size_t i = 0; i < n; i++) hist[(hist_n + i) % sizeof hist] = line[i];
    hist_n += n;
    if ((tail - head - 1 + sizeof ring) % sizeof ring < n) {
        console_dropped++;
        return;
    }
    for (size_t i = 0; i < n; i++) ring[(head + i) % sizeof ring] = (uint8_t)line[i];
    head = (head + n) % sizeof ring;
    start();
}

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
