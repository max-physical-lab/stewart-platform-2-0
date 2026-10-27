#include "fw_bittime.h"

#include <math.h>

bool fw_bittime_choose(uint32_t clk_hz, uint32_t bitrate, double sample, fw_bittime *out) {
    double best = INFINITY;
    bool found = false;
    for (uint32_t tq = 25; tq >= 8; tq--) { /* (a classic frame's 8-25 quanta a bit) */
        uint64_t div = (uint64_t)bitrate * tq;
        if (clk_hz % div) continue;
        uint32_t presc = (uint32_t)(clk_hz / div);
        if (presc < 1 || presc > 512) continue;
        int seg1 = (int)lround(sample * tq) - 1;
        int seg2 = (int)tq - 1 - seg1;
        if (seg1 < 2 || seg2 < 2) continue;
        double s = (1.0 + seg1) / tq, err = fabs(s - sample);
        if (err < best - 1e-12) { /* (ties: the larger tq, tried first) */
            best = err;
            found = true;
            out->presc = (uint16_t)presc;
            out->seg1 = (uint16_t)seg1;
            out->seg2 = (uint8_t)seg2;
            out->sjw = (uint8_t)(seg2 < 4 ? seg2 : 4);
            out->tq = (uint8_t)tq;
            out->sample = s;
        }
    }
    return found;
}
