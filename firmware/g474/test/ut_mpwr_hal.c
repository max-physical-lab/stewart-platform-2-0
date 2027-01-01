/* firmware/g474/src/hal_mpwr.c, the motor supply's gate, run on the host against mock registers (firmware/g474/test/mock_stm32.h): the clock is on, the latch is written OFF before
 * the pin becomes an output, the pull toward OFF is set with it (HAL_GPIO_Init writes PUPDR before MODER), and after that PE4 is high only while the core
 * says ON: no other pin of the port and no other register is touched. HAL_GPIO_Init and HAL_GPIO_WritePin are renamed for this file (hal_pwm.c's test defines
 * its own of the same names, and both files link into one binary). */
#include "board.h"
#include "ut.h"
#ifdef BOARD_MPWR_PIN /* a board with the switch's pin */
#include <string.h>

#include "ut.h"

#define HAL_MPWR_HOST_TEST
#define HAL_GPIO_Init mpwr_gpio_init
#define HAL_GPIO_WritePin mpwr_gpio_write
#include "../src/hal_mpwr.c"

GPIO_TypeDef mock_gpioe;

typedef struct {
    char what[8];
    uint32_t a, b, odr;
} ev;
static ev log_[16];
static int nlog;

static void note(const char *what, uint32_t a, uint32_t b) {
    if (nlog >= 16) return;
    snprintf(log_[nlog].what, sizeof log_[nlog].what, "%s", what);
    log_[nlog].a = a;
    log_[nlog].b = b;
    log_[nlog].odr = mock_gpioe.ODR;
    nlog++;
}

void mock_clock_gpioe(void) { note("clk", 0, 0); }

void mpwr_gpio_init(GPIO_TypeDef *port, GPIO_InitTypeDef *init) {
    CHECK(port == GPIOE && init->Pin == GPIO_PIN_4);
    note("init", init->Mode, init->Pull); /* (the latch as it is now: written before this call) */
}

void mpwr_gpio_write(GPIO_TypeDef *port, uint16_t pin, GPIO_PinState s) {
    CHECK(port == GPIOE && pin == GPIO_PIN_4);
    if (s) port->ODR |= pin;
    else port->ODR &= ~(uint32_t)pin;
    note("write", (uint32_t)s, 0);
}

static void the_latch_is_off_before_the_pin_is_an_output_and_its_pull_holds_it_off(void) {
    memset(&mock_gpioe, 0, sizeof mock_gpioe);
    mock_gpioe.ODR = GPIO_PIN_4 | 0xFFEFU; /* worst case: the latch high on the rest of the port too */
    nlog = 0;
    hal_mpwr_init();
    CHECK(nlog == 4);
    CHECK(!strcmp(log_[0].what, "clk")); /* the clock first: the latch is written through its register */
    CHECK(!strcmp(log_[1].what, "write") && log_[1].a == GPIO_PIN_RESET); /* the latch OFF ... */
    CHECK(!strcmp(log_[2].what, "init") && log_[2].a == GPIO_MODE_OUTPUT_PP); /* ... before the pin is an output ... */
    CHECK(!(log_[2].odr & GPIO_PIN_4)); /* ... and at that moment it is low */
    CHECK(log_[2].b == (BOARD_MPWR_ON_LEVEL ? GPIO_PULLDOWN : GPIO_PULLUP)); /* the pull toward OFF */
    CHECK(!strcmp(log_[3].what, "write") && log_[3].a == GPIO_PIN_RESET); /* the OFF level written again after the init (HAL_GPIO_Init does not write ODR) */
    CHECK(!(mock_gpioe.ODR & GPIO_PIN_4)); /* the OFF level at the end of the init */
    CHECK((mock_gpioe.ODR & 0xFFEFU) == 0xFFEFU); /* no other pin of the port was touched */
}

static void the_gate_is_high_only_while_the_core_says_on(void) {
    memset(&mock_gpioe, 0, sizeof mock_gpioe);
    mock_gpioe.ODR = 0x00A5U; /* other pins: their latches are not ours */
    hal_mpwr_init();
    CHECK(!(mock_gpioe.ODR & GPIO_PIN_4));
    hal_mpwr_set(NULL, false);
    CHECK(!(mock_gpioe.ODR & GPIO_PIN_4));
    hal_mpwr_set(NULL, true);
    CHECK((mock_gpioe.ODR & GPIO_PIN_4) != 0); /* the core's ON: the level the board says powers the motors (BOARD_MPWR_ON_LEVEL) */
    CHECK(BOARD_MPWR_ON_LEVEL == 1 ? (mock_gpioe.ODR & GPIO_PIN_4) != 0 : (mock_gpioe.ODR & GPIO_PIN_4) == 0);
    hal_mpwr_set(NULL, false);
    CHECK(!(mock_gpioe.ODR & GPIO_PIN_4) && (mock_gpioe.ODR & 0xFFEFU) == 0x00A5U); /* and only that bit ever moved */
}

void ut_mpwr_hal(void) {
    the_latch_is_off_before_the_pin_is_an_output_and_its_pull_holds_it_off();
    the_gate_is_high_only_while_the_core_says_on();
}
#else
UT_NOT_RUN(ut_mpwr_hal, "a board with a motor supply pin")
#endif
