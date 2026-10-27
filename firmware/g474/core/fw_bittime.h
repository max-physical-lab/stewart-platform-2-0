/* FDCAN nominal bit timing from the FDCAN kernel clock: exact bit rate, the sample point closest to the one asked
 * (controller-g474 §4: 80 %, as the bench's TWAI_TIMING_CONFIG_500KBITS), as many time quanta as fit (finest
 * resolution), SJW = min(seg2, 4). The kernel clock is the board's (board.h), so the numbers follow it. */
#ifndef FW_BITTIME_H
#define FW_BITTIME_H
#include <stdbool.h>
#include <stdint.h>

typedef struct {
    uint16_t presc;  /* kernel clock / presc = the time quantum's rate */
    uint16_t seg1;   /* time quanta after the sync segment, up to the sample point (FDCAN NTSEG1 + 1) */
    uint8_t seg2, sjw, tq;
    double sample;   /* (1 + seg1) / tq */
} fw_bittime;

bool fw_bittime_choose(uint32_t clk_hz, uint32_t bitrate, double sample, fw_bittime *out); /* false: no exact timing */
#endif
