/* The slice of the STM32G4 HAL and CMSIS that firmware/g474/src/hal_pwm.c touches, as host memory, for firmware/g474/test/ut_pwm_hal.c: timer register blocks (TIM2, TIM3, TIM8, TIM20: the names and
 * the bit values are the device header's), a GPIO port, and a log of every GPIO call and clock enable in order. Not firmware. */
#ifndef MOCK_STM32_H
#define MOCK_STM32_H
#include <stdint.h>

typedef struct { /* the registers of TIM_TypeDef that hal_pwm.c and hal_time.c name (more than the fan uses: a write through any of them is seen) */
    uint32_t CR1, CR2, SMCR, DIER, SR, EGR, CCMR1, CCMR2, CCER, CNT, PSC, ARR, RCR, CCR1, CCR2, CCR3, CCR4, BDTR;
} TIM_TypeDef;
extern TIM_TypeDef mock_tim[9];
#define TIM2 (&mock_tim[2])
#define TIM3 (&mock_tim[3])
#define TIM8 (&mock_tim[8])
extern TIM_TypeDef mock_tim20;
#define TIM20 (&mock_tim20)

#define TIM_CR1_CEN 0x1UL
#define TIM_CR1_ARPE 0x80UL
#define TIM_EGR_UG 0x1UL
#define TIM_CCMR1_OC2PE 0x800UL
#define TIM_CCMR1_OC2M_1 0x2000UL
#define TIM_CCMR1_OC2M_2 0x4000UL
#define TIM_CCER_CC2E 0x10UL
#define TIM_BDTR_MOE 0x8000UL

typedef struct { uint32_t KR, PR, RLR, SR; } IWDG_TypeDef; /* hal_halt.c: the watchdog's key, prescaler, reload and status registers */
extern IWDG_TypeDef mock_iwdg;
#define IWDG (&mock_iwdg)
#define __disable_irq() ((void)0)

typedef struct { uint32_t ODR; } GPIO_TypeDef;
extern GPIO_TypeDef mock_gpioc, mock_gpioe; /* PC7 (the fan) and PE4 (the motor supply's gate): one register each is all the drivers touch */
#define GPIOC (&mock_gpioc)
#define GPIOE (&mock_gpioe)
#define GPIO_PIN_4 0x0010U
#define GPIO_PIN_3 0x0008U
#define GPIO_PIN_7 0x0080U
#define GPIO_PULLUP 1U
#define GPIO_PULLDOWN 2U
#define GPIO_MODE_OUTPUT_PP 1U
#define GPIO_MODE_AF_PP 2U
#define GPIO_NOPULL 0U
#define GPIO_SPEED_FREQ_LOW 0U
#define GPIO_AF4_TIM8 4U
#define GPIO_AF6_TIM20 6U
typedef enum { GPIO_PIN_RESET = 0, GPIO_PIN_SET = 1 } GPIO_PinState;
typedef struct { uint32_t Pin, Mode, Pull, Speed, Alternate; } GPIO_InitTypeDef;

void HAL_GPIO_Init(GPIO_TypeDef *port, GPIO_InitTypeDef *init);
void HAL_GPIO_WritePin(GPIO_TypeDef *port, uint16_t pin, GPIO_PinState s);
void mock_clock_gpioc(void);
void mock_clock_tim8(void);
#define __HAL_RCC_GPIOC_CLK_ENABLE() mock_clock_gpioc()
#define __HAL_RCC_GPIOE_CLK_ENABLE() mock_clock_gpioe()
void mock_clock_gpioe(void);
#define __HAL_RCC_TIM8_CLK_ENABLE() mock_clock_tim8()
void mock_clock_tim20(void);
#define __HAL_RCC_TIM20_CLK_ENABLE() mock_clock_tim20()

#endif
