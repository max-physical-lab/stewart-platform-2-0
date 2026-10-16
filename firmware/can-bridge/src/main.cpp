// TWAI <-> USB-CDC 透明橋：不懂馬達協議，CRC/指令全在 host 端。
//
// host -> 橋（一行一指令，hex 不分大小寫）：
//   T <id> <data>                 送標準幀，例 "T 3 3034"（data 0–8 bytes，可空）
//   P <id> <data> <period_us> <n> 板上定時輪詢 n 次（n=0 停止）；ping-pong：
//                                 等到該 id 回覆（或 5 ms 逾時）才放行下一幀，
//                                 期間的 T 也排隊到回覆之後才送，避免同 ID 撞幀
//   S                             印匯流排狀態
//   R                             bus-off 時發起恢復
// 橋 -> host：
//   F <id> <data> <t_us>          收到的幀（t_us = esp_timer 微秒）
//   K <t_us> <data>               T 的幀已送進 TX 佇列（回顯 data 供 host 配對）
//   X <t_us>                      輪詢逾時（5 ms 內沒回覆）
//   D                             輪詢 n 次完成
//   S <state> <tec> <rec> <rx_missed> <bus_err> <arb_lost> <tx_failed>
//   E <msg>                       錯誤
#include <Arduino.h>
#include "driver/twai.h"

static const char *kState[] = {"STOPPED", "RUNNING", "BUS_OFF", "RECOVERING"};
static const int64_t kReplyTimeoutUs = 5000;

static twai_message_t pollMsg;
static uint32_t pollPeriodUs = 0, pollLeft = 0;
static int64_t pollNextUs = 0, waitUntilUs = 0;
static uint32_t waitId = 0;
static bool waiting = false;

static twai_message_t txQueue[8];
static uint8_t txHead = 0, txCount = 0;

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

// 解析 "<id> <data>"，回傳指向剩餘字串的指標；失敗回 nullptr
static const char *parseFrame(const char *p, twai_message_t &m) {
  while (*p == ' ') p++;
  char *end;
  unsigned long id = strtoul(p, &end, 16);
  if (end == p || id > 0x7FF) return nullptr;
  p = end;
  while (*p == ' ') p++;
  m = {};
  m.identifier = id;
  while (*p && *p != ' ') {
    int hi = hexNibble(p[0]), lo = p[1] ? hexNibble(p[1]) : -1;
    if (hi < 0 || lo < 0 || m.data_length_code == 8) return nullptr;
    m.data[m.data_length_code++] = (hi << 4) | lo;
    p += 2;
  }
  return p;
}

static bool transmit(const twai_message_t &m) {
  esp_err_t e = twai_transmit(&m, pdMS_TO_TICKS(20));
  if (e != ESP_OK) Serial.printf("E tx %s\n", esp_err_to_name(e));
  return e == ESP_OK;
}

static void enqueue(const char *p) {
  twai_message_t m;
  if (!parseFrame(p, m)) { Serial.println("E bad frame"); return; }
  if (txCount == sizeof(txQueue) / sizeof(txQueue[0])) { Serial.println("E tx queue full"); return; }
  txQueue[(txHead + txCount++) % 8] = m;
}

static void startPoll(const char *p) {
  twai_message_t m;
  p = parseFrame(p, m);
  if (!p) { Serial.println("E bad frame"); return; }
  char *end;
  uint32_t period = strtoul(p, &end, 10);
  uint32_t n = strtoul(end, nullptr, 10);
  pollMsg = m;
  pollPeriodUs = period;
  pollLeft = n;
  pollNextUs = esp_timer_get_time();
}

static void handleLine(char *line) {
  switch (line[0] | 0x20) {
    case 't': enqueue(line + 1); break;
    case 'p': startPoll(line + 1); break;
    case 's': printStatus(); break;
    case 'r': Serial.println(twai_initiate_recovery() == ESP_OK ? "K recovery" : "E recovery"); break;
    default: Serial.println("E unknown");
  }
}

static void readSerial() {
  static char buf[80];
  static size_t n = 0;
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\r') continue;
    if (c == '\n') { buf[n] = 0; if (n) handleLine(buf); n = 0; }
    else if (n < sizeof(buf) - 1) buf[n++] = c;
  }
}

static void readBus() {
  twai_message_t m;
  while (twai_receive(&m, 0) == ESP_OK) {
    if (m.extd || m.rtr) continue;
    int64_t t = esp_timer_get_time();
    if (waiting && m.identifier == waitId) waiting = false;
    Serial.printf("F %lx ", (unsigned long)m.identifier);
    for (int i = 0; i < m.data_length_code; i++) Serial.printf("%02X", m.data[i]);
    Serial.printf(" %lld\n", t);
  }
}

// 同一時間只有一幀在等回覆；T 只在空檔送出（no-ack 下運動指令本身不回覆）
static void schedule() {
  int64_t now = esp_timer_get_time();
  if (waiting && now >= waitUntilUs) {
    waiting = false;
    Serial.printf("X %lld\n", now);
  }
  if (waiting) return;
  if (txCount) {
    twai_message_t &m = txQueue[txHead];
    txHead = (txHead + 1) % 8;
    txCount--;
    if (transmit(m)) {
      // 回顯幀內容：host 依內容配對時間戳，掉幀時不會整串錯位
      Serial.printf("K %lld ", esp_timer_get_time());
      for (int i = 0; i < m.data_length_code; i++) Serial.printf("%02X", m.data[i]);
      Serial.println();
    }
    return;
  }
  if (pollLeft && now >= pollNextUs) {
    if (transmit(pollMsg)) {
      waiting = true;
      waitId = pollMsg.identifier;
      waitUntilUs = now + kReplyTimeoutUs;
    }
    pollNextUs += pollPeriodUs;
    if (pollNextUs < now) pollNextUs = now + pollPeriodUs;  // 落後就重新對齊，不補發
    if (--pollLeft == 0) Serial.println("D");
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
  readSerial();
  readBus();
  schedule();
}
