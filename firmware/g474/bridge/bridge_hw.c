/* The bridge's board side: TIM2 time, the USB byte stream and its line output, the clocks and the LED, the jump to the ROM's DFU.
 * (The CAN side is bridge_can.c, the bench probes bridge_probe.c; pins and clocks are board.h's.) */
#include <stdarg.h>
#include <stdio.h>

#include "bridge.h"
#include "hal_port.h"

/* ---- time ---- */
uint64_t now_us(void) {
    static uint32_t last;
    static uint64_t hi;
    uint32_t pm = __get_PRIMASK();
    __disable_irq(); /* the stream interrupt (transmit -> can_tx) calls this too: a torn update would add a bogus 2^32 us */
    uint32_t c = TIM2->CNT;
    if (c < last) hi += 1ULL << 32;
    last = c;
    uint64_t t = hi | c;
    __set_PRIMASK(pm);
    return t;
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
    uint32_t pm = __get_PRIMASK();
    __disable_irq(); /* usb_cdc.c's ring is also touched by the transfer-done interrupt */
    hal_usb_write(NULL, (const uint8_t *)s, (size_t)n < sizeof s ? (size_t)n : sizeof s - 1, false);
    __set_PRIMASK(pm);
}

void hex(char *s, const uint8_t *d, uint8_t n) {
    for (uint8_t i = 0; i < n; i++) sprintf(s + 2 * i, "%02X", d[i]);
    s[2 * n] = 0;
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

void u64s(char *s, uint64_t v) { /* newlib-nano's printf has no %llu */
    char t[21];
    int n = 0;
    do t[n++] = (char)('0' + v % 10); while (v /= 10);
    while (n) *s++ = t[--n];
    *s = 0;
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

