// TWAI <-> USB-CDC 透明橋：不懂馬達協議，CRC/指令全在 host 端。
//
// host -> 橋（一行一指令，hex 不分大小寫）：
//   T <id> <data>   送標準幀，例 "T 1 3031"（data 0–8 bytes，可空）
//   S               印匯流排狀態
//   R               bus-off 時發起恢復
// 橋 -> host：
//   F <id> <data> <t_us>          收到的幀（t_us = 收到時 esp_timer 微秒）
//   K <t_us>                      T 已排入 TX 佇列
//   S <state> <tec> <rec> <rx_missed> <bus_err> <arb_lost> <tx_failed>
//   E <msg>                       錯誤
#include <Arduino.h>
#include "driver/twai.h"

static const char *kState[] = {"STOPPED", "RUNNING", "BUS_OFF", "RECOVERING"};

static int hexNibble(char c) {
  if (c >= '0' && c <= '9') return c - '0';
  c |= 0x20;
  return (c >= 'a' && c <= 'f') ? c - 'a' + 10 : -1;
}

static void printStatus() {
  twai_status_info_t s;
  if (twai_get_status_info(&s) != ESP_OK) { Serial.println("E status"); return; }
  Serial.printf("S %s %lu %lu %lu %lu %lu %lu\n", kState[s.state],
                (unsigned long)s.tx_error_counter, (unsigned long)s.rx_error_counter,
                (unsigned long)s.rx_missed_count, (unsigned long)s.bus_error_count,
                (unsigned long)s.arb_lost_count, (unsigned long)s.tx_failed_count);
}

static void sendFrame(const char *p) {
  while (*p == ' ') p++;
  char *end;
  unsigned long id = strtoul(p, &end, 16);
  if (end == p || id > 0x7FF) { Serial.println("E bad id"); return; }
  p = end;
  while (*p == ' ') p++;
  twai_message_t m = {};
  m.identifier = id;
  while (*p && *p != ' ') {
    int hi = hexNibble(p[0]), lo = p[1] ? hexNibble(p[1]) : -1;
    if (hi < 0 || lo < 0 || m.data_length_code == 8) { Serial.println("E bad data"); return; }
    m.data[m.data_length_code++] = (hi << 4) | lo;
    p += 2;
  }
  esp_err_t e = twai_transmit(&m, pdMS_TO_TICKS(20));
  if (e == ESP_OK) Serial.printf("K %lld\n", esp_timer_get_time());
  else Serial.printf("E tx %s\n", esp_err_to_name(e));
}

static void handleLine(char *line) {
  switch (line[0] | 0x20) {
    case 't': sendFrame(line + 1); break;
    case 's': printStatus(); break;
    case 'r': Serial.println(twai_initiate_recovery() == ESP_OK ? "K recovery" : "E recovery"); break;
    default: Serial.println("E unknown");
  }
}

void setup() {
  Serial.begin(115200);
  twai_general_config_t g = TWAI_GENERAL_CONFIG_DEFAULT(TWAI_TX, TWAI_RX, TWAI_MODE_NORMAL);
  g.rx_queue_len = 64;
  g.tx_queue_len = 16;
  twai_timing_config_t t = TWAI_TIMING_CONFIG_500KBITS();
  twai_filter_config_t f = TWAI_FILTER_CONFIG_ACCEPT_ALL();
  if (twai_driver_install(&g, &t, &f) != ESP_OK || twai_start() != ESP_OK) {
    for (;;) { Serial.println("E twai init"); delay(1000); }
  }
}

void loop() {
  static char buf[64];
  static size_t n = 0;
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\r') continue;
    if (c == '\n') { buf[n] = 0; if (n) handleLine(buf); n = 0; }
    else if (n < sizeof(buf) - 1) buf[n++] = c;
  }
  twai_message_t m;
  while (twai_receive(&m, 0) == ESP_OK) {
    if (m.extd || m.rtr) continue;
    Serial.printf("F %lx ", (unsigned long)m.identifier);
    for (int i = 0; i < m.data_length_code; i++) Serial.printf("%02X", m.data[i]);
    Serial.printf(" %lld\n", esp_timer_get_time());
  }
}
