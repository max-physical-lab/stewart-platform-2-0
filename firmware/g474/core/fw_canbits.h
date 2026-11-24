/* How long a classic CAN frame (standard id, data) occupies the wire: exact, stuff bits included. The silicon gives a
 * frame's start (its SOF timestamp); the core wants its end (fw_can_rx's t_end, fw_tx_done): the model's end is
 * FW_FT (balance/can.py: a flat 10 % for stuffing), the real one is this. */
#ifndef FW_CANBITS_H
#define FW_CANBITS_H
#include <stdint.h>

/* bits from SOF to the end of the intermission (3 bit times after EOF), stuff bits counted */
unsigned fw_can_bits(uint16_t id, uint8_t dlc, const uint8_t *data);
void fw_can_bits_init(void); /* builds its two tables (the first fw_can_bits does it too: the port calls this at start so no interrupt pays for it) */
#endif
