/* The IMU on the bridge: MPU-9255 (GY-9255) on I2C3, polled from the main loop at 100 Hz, one line per sample:
 *   M <t_us> <ax> <ay> <az> <gx> <gy> <gz>     raw counts, accel +-4 g (8192 /g), gyro +-500 dps (65.5 /dps), DLPF 41 Hz
 *   I <who>                                    WHO_AM_I (0x71 MPU-9250, 0x73 MPU-9255) once found; E imu while it is not there
 * The magnetometer (AK8963 behind the bypass mux) is not read yet. A blocking read is ~0.4 ms: the CAN pacing does not notice. */
#include "bridge.h"
#include "hal_port.h"

static uint16_t ADDR = 0x68U << 1; /* AD0 low; high is 0x69 (probe tries both) */
#define PERIOD_US 10000
#define RETRY_US 2000000

static I2C_HandleTypeDef hi2c;
static bool up;
static uint64_t next_us, retry_us;

static bool wr(uint8_t reg, uint8_t v) { return HAL_I2C_Mem_Write(&hi2c, ADDR, reg, 1, &v, 1, 5) == HAL_OK; }

static void bus_init(void) {
    __HAL_RCC_I2C3_CLK_ENABLE();
    __HAL_RCC_GPIOC_CLK_ENABLE();
    GPIO_InitTypeDef g = {0};
    g.Pin = BOARD_IMU_SCL | BOARD_IMU_SDA;
    g.Mode = GPIO_MODE_AF_OD;
    g.Pull = GPIO_NOPULL;
    g.Speed = GPIO_SPEED_FREQ_HIGH;
    g.Alternate = BOARD_IMU_AF;
    HAL_GPIO_Init(BOARD_IMU_PORT, &g);
    hi2c.Instance = BOARD_IMU_I2C;
    hi2c.Init.Timing = BOARD_IMU_TIMING;
    hi2c.Init.AddressingMode = I2C_ADDRESSINGMODE_7BIT;
    hi2c.Init.NoStretchMode = I2C_NOSTRETCH_DISABLE;
    HAL_I2C_Init(&hi2c);
    HAL_I2CEx_ConfigAnalogFilter(&hi2c, I2C_ANALOGFILTER_ENABLE);
}

static bool probe(void) {
    uint8_t who = 0;
    HAL_StatusTypeDef r = HAL_ERROR;
    for (uint16_t a = 0x68; a <= 0x69 && r != HAL_OK; a++) {
        ADDR = (uint16_t)(a << 1);
        r = HAL_I2C_Mem_Read(&hi2c, ADDR, 0x75, 1, &who, 1, 5);
    }
    if (r != HAL_OK) return false;
    if (who != 0x71 && who != 0x73 && who != 0x70) {
        out("E imu who=0x%02X\n", who);
        return false;
    }
    bool ok = wr(0x6B, 0x01) /* wake, PLL clock */ && wr(0x1A, 0x03) /* DLPF 41 Hz */ && wr(0x1B, 0x08) /* gyro +-500 dps */ &&
              wr(0x1C, 0x08) /* accel +-4 g */ && wr(0x1D, 0x03);
    if (ok) out("I 0x%02X\n", who);
    return ok;
}

void imu_init(void) { bus_init(); }

void imu_poll(void) {
    uint64_t t = now_us();
    if (!up) {
        if (t < retry_us) return;
        retry_us = t + RETRY_US;
        if (!(up = probe())) {
            HAL_I2C_DeInit(&hi2c);
            bus_init(); /* a slave holding SDA low after a reset: re-init clocks it out */
            uint32_t in = BOARD_IMU_PORT->IDR; /* idle levels: both 1 = pulled up (the module is wired and powered); 0 = floating or shorted */
            out("E imu scl=%d sda=%d\n", !!(in & BOARD_IMU_SCL), !!(in & BOARD_IMU_SDA));
            return;
        }
        next_us = t;
    }
    if (t < next_us) return;
    next_us += PERIOD_US;
    if (next_us < t) next_us = t + PERIOD_US;
    uint8_t d[14];
    if (HAL_I2C_Mem_Read(&hi2c, ADDR, 0x3B, 1, d, 14, 5) != HAL_OK) {
        up = false; /* unplugged or the bus is stuck: probe again in 2 s */
        retry_us = t + RETRY_US;
        HAL_I2C_DeInit(&hi2c);
        bus_init();
        out("E imu read\n");
        return;
    }
    int16_t v[7];
    for (int i = 0; i < 7; i++) v[i] = (int16_t)(d[2 * i] << 8 | d[2 * i + 1]);
    char ts[21];
    u64s(ts, t);
    out("M %s %d %d %d %d %d %d\n", ts, v[0], v[1], v[2], v[4], v[5], v[6]); /* v[3] is the die temperature */
}

/* the 'i' command: which 7-bit addresses answer on the IMU bus (a bus with no answer at all = wiring or power, not the chip) */
void imu_scan(void) {
    bus_init();
    for (uint16_t a = 1; a < 128; a++)
        if (HAL_I2C_IsDeviceReady(&hi2c, (uint16_t)(a << 1), 1, 5) == HAL_OK) out("I2C 0x%02X\n", a);
    out("I2C done\n");
}
