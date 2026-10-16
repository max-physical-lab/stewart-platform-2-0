// TWAI <-> USB-CDC 透明橋：不懂馬達協議，CRC/指令全在 host 端。
//
// host -> 橋（一行一指令，hex 不分大小寫）：
//   T <id> <data>                 送標準幀，例 "T 3 3034"（data 0–8 bytes，可空）
//   Q <id> <data>                 同 T，但送出後要等該 id 回覆（或逾時）才放行下一幀——
//                                 會回覆的指令（讀取、設定、F3、0x92…）在輪詢中一律用 Q
//   P <id> <data> <period_us> <n> 板上定時輪詢 n 次（n=0 停止）；ping-pong：
//                                 等到該 id 回覆（或 150 ms 逾時）才放行下一幀，
//                                 期間的 T 也排隊到回覆之後才送，避免同 ID 撞幀
//   S                             印匯流排狀態
//   R                             bus-off 時發起恢復
// 橋 -> host：
//   F <id> <data> <t_us>          收到的幀（t_us = esp_timer 微秒）
//   K <t_us> <data>               T 的幀已送進 TX 佇列（回顯 data 供 host 配對）
//   X <t_us> <n>                  n 個請求連續 150 ms 毫無回覆，視為被丟棄；之後等匯流排安靜 3 ms 才送
//   D                             輪詢 n 次完成
//   S <state> <tec> <rec> <rx_missed> <bus_err> <arb_lost> <tx_failed>
//   A <alerts_hex> <t_us> <last_tx_us> <last_rx_us> <outstanding>
//                                 TWAI 告警（bus error、TX 失敗…）＋上次送出/收到時刻，用來判斷撞幀時序
//   E <msg>                       錯誤
#include <Arduino.h>
#include "driver/twai.h"

static const char *kState[] = {"STOPPED", "RUNNING", "BUS_OFF", "RECOVERING"};
// SERVO42D 依序處理請求、每 1 ms tick 回一個，失聰期間（0x3D 解除後約 100 ms、0x9D 寫入 5.4 ms）也照收進佇列。
// 若逾時就放行下一幀，未回的請求留在馬達佇列 → 之後每個回覆都晚 N ms 且永不消化（收到任何回覆就補一幀），
// 馬達隨時可能發送 → 同 ID 撞幀（DLC 欄位 bit error，~17 次直到一方 error passive）。
// 所以用「未回請求數」：送出要回覆的幀 +1、收到該 id 任何幀 −1，歸零才放行；連續 150 ms 毫無回覆才視為被丟棄，
// 並等匯流排安靜 3 ms 再送。
static const int64_t kExpireUs = 150000;
static const int64_t kQuietUs = 3000;
static int64_t drainUntilUs = 0;

static twai_message_t pollMsg;
static uint32_t pollPeriodUs = 0, pollLeft = 0;
static int64_t pollNextUs = 0, lastWaitEventUs = 0;
static uint32_t waitId = 0;  // 橋接單顆馬達量測用：只追蹤最後一個要回覆的 id
static int outstanding = 0;

static twai_message_t txQueue[8];
static bool txExpect[8];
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

static int64_t lastTxUs = 0, lastRxUs = 0;  // 告警診斷：錯誤發生時，上一次送出/收到的時刻

static bool transmit(const twai_message_t &m) {
  lastTxUs = esp_timer_get_time();
  esp_err_t e = twai_transmit(&m, pdMS_TO_TICKS(20));
  if (e != ESP_OK) Serial.printf("E tx %s\n", esp_err_to_name(e));
  return e == ESP_OK;
}

static void enqueue(const char *p, bool expectReply) {
  twai_message_t m;
  if (!parseFrame(p, m)) { Serial.println("E bad frame"); return; }
  if (txCount == sizeof(txQueue) / sizeof(txQueue[0])) { Serial.println("E tx queue full"); return; }
  uint8_t slot = (txHead + txCount++) % 8;
  txQueue[slot] = m;
  txExpect[slot] = expectReply;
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
    case 't': enqueue(line + 1, false); break;
    case 'q': enqueue(line + 1, true); break;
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
    lastRxUs = t;
    if (drainUntilUs && t + kQuietUs > drainUntilUs) drainUntilUs = t + kQuietUs;
    if (outstanding && m.identifier == waitId) { outstanding--; lastWaitEventUs = t; }
    Serial.printf("F %lx ", (unsigned long)m.identifier);
    for (int i = 0; i < m.data_length_code; i++) Serial.printf("%02X", m.data[i]);
    Serial.printf(" %lld\n", t);
  }
}

static void expectReply(uint32_t id, int64_t now) {
  outstanding++;
  waitId = id;
  lastWaitEventUs = now;
}

// 有未回請求就不送任何幀；T 只在空檔送出（no-ack 下運動指令本身不回覆）
static void schedule() {
  int64_t now = esp_timer_get_time();
  if (outstanding) {
    if (now - lastWaitEventUs < kExpireUs) return;
    Serial.printf("X %lld %d\n", now, outstanding);
    outstanding = 0;
    drainUntilUs = now + kQuietUs;
  }
  if (drainUntilUs) {
    if (now < drainUntilUs) return;
    drainUntilUs = 0;
  }
  if (txCount) {
    twai_message_t &m = txQueue[txHead];
    bool expect = txExpect[txHead];
    txHead = (txHead + 1) % 8;
    txCount--;
    if (transmit(m)) {
      if (expect) expectReply(m.identifier, esp_timer_get_time());
      // 回顯幀內容：host 依內容配對時間戳，掉幀時不會整串錯位
      Serial.printf("K %lld ", esp_timer_get_time());
      for (int i = 0; i < m.data_length_code; i++) Serial.printf("%02X", m.data[i]);
      Serial.println();
    }
    return;
  }
  if (pollLeft && now >= pollNextUs) {
    if (transmit(pollMsg)) expectReply(pollMsg.identifier, now);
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
  g.alerts_enabled = TWAI_ALERT_BUS_ERROR | TWAI_ALERT_TX_FAILED | TWAI_ALERT_ARB_LOST |
                     TWAI_ALERT_ERR_PASS | TWAI_ALERT_BUS_OFF | TWAI_ALERT_RX_QUEUE_FULL;
  twai_timing_config_t t = TWAI_TIMING_CONFIG_500KBITS();
  twai_filter_config_t f = TWAI_FILTER_CONFIG_ACCEPT_ALL();
  if (twai_driver_install(&g, &t, &f) != ESP_OK || twai_start() != ESP_OK) {
    for (;;) { Serial.println("E twai init"); delay(1000); }
  }
}

static void readAlerts() {
  uint32_t a;
  if (twai_read_alerts(&a, 0) == ESP_OK && a)
    Serial.printf("A %lx %lld %lld %lld %d\n", (unsigned long)a, esp_timer_get_time(), lastTxUs, lastRxUs, outstanding);
}

void loop() {
  readSerial();
  readBus();
  readAlerts();
  schedule();
}
