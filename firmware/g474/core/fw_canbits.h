/* How long a classic CAN frame (standard id, data) occupies the wire: exact, stuff bits included. The silicon gives a
 * frame's start (its SOF timestamp); the core wants its end (fw_can_rx's t_end, fw_tx_done): the port adds this, the
 * core takes it off again for a reply's first bit (fw_reads.c rx_start), and hw/can.py frame_bits counts the same bits. */
#ifndef FW_CANBITS_H
#define FW_CANBITS_H
#include <stdint.h>

/* bits from SOF to the end of the intermission (3 bit times after EOF), stuff bits counted */
unsigned fw_can_bits(uint16_t id, uint8_t dlc, const uint8_t *data);
void fw_can_bits_init(void); /* builds its tables (the first fw_can_bits does it too: the port calls this at start so no interrupt pays for it) */
/* the wire time of nb bits in s, nb / FW_CAN_RATE: a table lookup (the divisions were done once per nb when the tables were built, not a
 * soft-double divide per frame on the G474) */
double fw_bits_secs(unsigned nb);
#endif
