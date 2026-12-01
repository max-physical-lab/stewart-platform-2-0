/* The console's lines: the ESP32 bridge's diagnostics (the bridge was removed in 02a910e0), one per event, with the
 * bus the event is on after the letter (the bridge has one bus, this has three). Text, newline-ended, written to
 * the debug UART (never the USB link: its frames are binary, host/link/wire.py).
 *
 *   A <bus> <alerts_hex> <t_us> <last_tx_us> <last_rx_us> <outstanding>   an FDCAN error flag (bus error, TX failed,
 *                                                                          arbitration lost, error passive, bus-off, RX FIFO full)
 *   X <bus> <t_us> <n>                                                      n requests unanswered 150 ms, given up on (C2)
 *   S <bus> <state> <tec> <rec> <rx_missed> <bus_err> <arb_lost> <tx_failed>   the bus's counters (once a second)
 *   E <message>                                                             an error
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
#endif
