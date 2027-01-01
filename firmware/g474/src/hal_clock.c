/* Clocks and the reset cause. System clock 170 MHz from the PLL (range 1 boost), fed by the board's crystal where it has
 * one (BOARD_HSE; the FDCANs then run straight from it: controller-g474 §4), else by the HSI16 (machines/<m>/board.h has
 * the CAN tolerance); USB from the HSI48 trimmed by the CRS against the host's SOF. */
#include "hal_port.h"

static void fail(void) { hal_halt(); } /* (the IWDG, not a spin: hal_halt.c) */

void hal_clock_init(void) {
    if (HAL_PWREx_ControlVoltageScaling(PWR_REGULATOR_VOLTAGE_SCALE1_BOOST) != HAL_OK) fail();
    RCC_OscInitTypeDef osc = {0};
#if BOARD_HSE
    osc.OscillatorType = RCC_OSCILLATORTYPE_HSE | RCC_OSCILLATORTYPE_HSI48;
    osc.HSEState = RCC_HSE_ON;
    osc.PLL.PLLSource = RCC_PLLSOURCE_HSE;
#else
    osc.OscillatorType = RCC_OSCILLATORTYPE_HSI | RCC_OSCILLATORTYPE_HSI48;
    osc.HSIState = RCC_HSI_ON;
    osc.HSICalibrationValue = RCC_HSICALIBRATION_DEFAULT;
    osc.PLL.PLLSource = RCC_PLLSOURCE_HSI;
#endif
    osc.HSI48State = RCC_HSI48_ON;
    osc.PLL.PLLState = RCC_PLL_ON;
    osc.PLL.PLLM = BOARD_PLL_M;
    osc.PLL.PLLN = BOARD_PLL_N;
    osc.PLL.PLLP = RCC_PLLP_DIV2;
    osc.PLL.PLLQ = RCC_PLLQ_DIV2;
    osc.PLL.PLLR = (BOARD_PLL_R == 2U) ? RCC_PLLR_DIV2 : RCC_PLLR_DIV4;
    if (HAL_RCC_OscConfig(&osc) != HAL_OK) fail();
    RCC_ClkInitTypeDef clk = {0};
    clk.ClockType = RCC_CLOCKTYPE_HCLK | RCC_CLOCKTYPE_SYSCLK | RCC_CLOCKTYPE_PCLK1 | RCC_CLOCKTYPE_PCLK2;
    clk.SYSCLKSource = RCC_SYSCLKSOURCE_PLLCLK;
    clk.AHBCLKDivider = RCC_SYSCLK_DIV1;
    clk.APB1CLKDivider = RCC_HCLK_DIV1;
    clk.APB2CLKDivider = RCC_HCLK_DIV1;
    if (HAL_RCC_ClockConfig(&clk, BOARD_FLASH_LATENCY) != HAL_OK) fail();
#if BOARD_FLASH_PREFETCH
    __HAL_FLASH_PREFETCH_BUFFER_ENABLE();
#endif
    RCC_PeriphCLKInitTypeDef per = {0};
    per.PeriphClockSelection = RCC_PERIPHCLK_FDCAN | RCC_PERIPHCLK_USB;
#if BOARD_HSE
    per.FdcanClockSelection = RCC_FDCANCLKSOURCE_HSE;
#else
    per.FdcanClockSelection = RCC_FDCANCLKSOURCE_PCLK1;
#endif
    per.UsbClockSelection = RCC_USBCLKSOURCE_HSI48;
    if (HAL_RCCEx_PeriphCLKConfig(&per) != HAL_OK) fail();
    __HAL_RCC_CRS_CLK_ENABLE();
    RCC_CRSInitTypeDef crs = {0};
    crs.Prescaler = RCC_CRS_SYNC_DIV1;
    crs.Source = RCC_CRS_SYNC_SOURCE_USB;
    crs.Polarity = RCC_CRS_SYNC_POLARITY_RISING;
    crs.ReloadValue = __HAL_RCC_CRS_RELOADVALUE_CALCULATE(48000000UL, 1000UL);
    crs.ErrorLimitValue = 34U;
    crs.HSI48CalibrationValue = 32U;
    HAL_RCCEx_CRSConfig(&crs);
}

/* why the chip came up (read once, then cleared); the console logs it, nothing decides on it (fw_app.h: the boot asks
 * each drive 0x3A, because the drives keep their power through every reset but a power-on). LPWRRSTF is the
 * low-power reset (an illegal entry to Stop/Standby/Shutdown with the option bytes set against it), not a CPU lockup:
 * a lockup is a hard fault that runs into the watchdog. */
#ifdef HAL_BOOT_DRILL
uint32_t hal_drill_csr;
#endif
fw_reset hal_reset_cause(void) {
    uint32_t csr = RCC->CSR;
#ifdef HAL_BOOT_DRILL
    hal_drill_csr = csr;
#endif
    __HAL_RCC_CLEAR_RESET_FLAGS();
    if (csr & (RCC_CSR_IWDGRSTF | RCC_CSR_WWDGRSTF)) return FW_RESET_WATCHDOG;
    if (csr & RCC_CSR_SFTRSTF) return FW_RESET_SOFTWARE;
    if (csr & RCC_CSR_LPWRRSTF) return FW_RESET_LOWPOWER;
    return (csr & RCC_CSR_PINRSTF) ? FW_RESET_PIN : FW_RESET_POWER;
}
