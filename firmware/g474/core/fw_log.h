/* The console's lines: the ESP32 bridge's diagnostics (the bridge was removed in 02a910e0), one per event, with the
 * bus the event is on after the letter (the bridge has one bus, this has three). Text, newline-ended, written to
 * the debug UART (never the USB link: its frames are binary, host/link/wire.py).
 *
 *   A <bus> <alerts_hex> <t_us> <last_tx_us> <last_rx_us> <outstanding>   an FDCAN error flag (bus error, TX failed,
 *                                                                          arbitration lost, error passive, bus-off, RX FIFO full)
 *   X <bus> <t_us> <n>                                                      n requests unanswered 150 ms, given up on (C2)
 *   S <bus> <state> <tec> <rec> <rx_missed> <bus_err> <arb_lost> <tx_failed>   the bus's counters (once a second)
 *   E <message>                                                             an error
 *   U <leg> <heard_ms> <en_ms> <over_ms> <enabled>                          a drive's power-up after the supply's switch went on (fw_boot.c): ms after the switch
 *                                                                          it first answered and first said enabled (-1: never) and its wait ended, and the
 *                                                                          0x3A that ended it (1: it powered up enabled and is disabled now; 0: it did not
 *                                                                          say enabled, or was silent). A time is held to +-2^31 ms
 *   T <leg> <turn> <window>                                                 a leg's whole turn picked by continuity (fw_turn.c), not the window's:
 *                                                                          a note, not a fault (the window was the wrong turn at that boot)
 * Each returns the length written (snprintf: truncated to `n`). */
#ifndef FW_LOG_H
#define FW_LOG_H
#include <stddef.h>
#include <stdint.h>

int fw_log_alert(char *out, size_t n, int bus, uint32_t alerts, int64_t t_us, int64_t tx_us, int64_t rx_us, int outstanding);
int fw_log_giveup(char *out, size_t n, int bus, double t, int count);
int fw_log_status(char *out, size_t n, int bus, const char *state, int tec, int rec, uint32_t rx_missed, uint32_t bus_err,
                  uint32_t arb_lost, uint32_t tx_failed);
int fw_log_error(char *out, size_t n, const char *msg);
int fw_log_up(char *out, size_t n, int leg, double heard_s, double en_s, double over_s, int enabled); /* "U leg heard en over enabled", ms after the switch-on; heard_s / en_s NaN (-1): never answered / never said enabled */
int fw_log_turn(char *out, size_t n, int leg, int turn, int window); /* "T leg turn window", the note of a continuity pick */
#endif
