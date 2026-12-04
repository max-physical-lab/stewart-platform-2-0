// The ESP32-C3 end of the G474 link (platformio.ini): send `$ESP,<seq>,<up_ms>*HH` on Serial1 (every 20 ms by default), read the
// G474's `$G474,<seq>*HH` lines, blink the LED on each, and print the counts once a second on the USB serial.
//
// Commands, one per line, from the USB serial or from the host through the G474 (any line that is not its `G474,` heartbeat: the
// host's `esp send`, host/machine/realesp.py). Each is answered with one line to where it came from (the defaults come back at reset):
//   ping         pong <up_ms>
//   status       tx=<heartbeats sent> good=<good lines in> bad=<bad lines in> g474=<the G474's last heartbeat seq>
//   rate <hz>    heartbeat lines per second; 0 = back to back (as fast as the UART takes them)
//   pad <n>      n filler characters in each heartbeat (`$ESP,<seq>,<up_ms>,<pad>*HH`), up to what fits a line
//   baud <b>     Serial1's baud, USB only (both ends must agree: the G474's is BOARD_AUX_BAUD, fixed at its build)
//   imu          the MPU6050 on I2C (SDA GPIO21, SCL GPIO0, address 0x68), raw counts: `imu ax ay az gx gy gz t` (±2 g, ±250 dps:
//                16384 /g, 131 /dps; t/340+36.53 = degC), or `imu none <why>` when it does not answer
// Anything else is answered `? <line>`. The USB also gets a report once a second, with tx_bytes: a link test reads the offered load beside
// what the G474 counts (HEALTH aux).
#include <Arduino.h>
#include <Wire.h>

#include "nmea_line.h"

static const int PIN_RX = 4, PIN_TX = 10, PIN_LED = 8;  // LED: SuperMini GPIO8, active low
static const int PIN_SDA = 21, PIN_SCL = 0;                // the MPU6050 (GPIO21 is also the ROM's boot-log TX: it toggles at reset only)
static const uint8_t MPU = 0x68;                           // AD0 low
static const uint32_t REPORT_MS = 1000, BLINK_MS = 30;
static const size_t BODY = NMEA_MAX - 4;  // a line body's bytes at most (what nmea_format takes; the G474's FW_AUX_TEXT)

static nmea_rx rx;
static uint32_t seq, g474_seq, last_tx_us, last_report, blink_until, tx_bytes;
static bool g474_seen;
static uint32_t rate_hz = 50, pad = 0, baud = 1000000;  // = the G474 BOARD_AUX_BAUD (firmware/g474/include/board.h)
static char cmd[40];
static size_t cmd_n;

// one line to the G474 (the host reads it), checksummed: false if it does not fit a line or the TX buffer has no room for it whole
static bool link_line(const char *body) {
    char line[NMEA_MAX + 8];
    size_t ln = nmea_format(line, sizeof line, body);
    if (!ln || (size_t)Serial1.availableForWrite() < ln) return false;
    tx_bytes += ln;
    Serial1.write((const uint8_t *)line, ln);
    return true;
}

// one register write to the MPU6050: false when it does not acknowledge
static bool mpu_put(uint8_t reg, uint8_t v) {
    Wire.beginTransmission(MPU);
    Wire.write(reg);
    Wire.write(v);
    return Wire.endTransmission() == 0;
}

// the MPU6050's raw sample into `out` (woken first: it powers up asleep, and a power-cycle of the sensor alone sends it back to sleep)
static void imu_read(char *out, size_t cap) {
    uint8_t b[14];
    if (!mpu_put(0x6B, 0x01)) {  // PWR_MGMT_1: awake, clock from the X gyro
        snprintf(out, cap, "imu none (no ack at 0x%02x)", MPU);
        return;
    }
    Wire.beginTransmission(MPU);
    Wire.write(0x3B);  // ACCEL_XOUT_H: accel xyz, temperature, gyro xyz, big-endian
    if (Wire.endTransmission(false) != 0 || Wire.requestFrom(MPU, (uint8_t)14) != 14) {
        snprintf(out, cap, "imu none (short read)");
        return;
    }
    for (uint8_t &x : b) x = (uint8_t)Wire.read();
    int16_t v[7];
    for (int i = 0; i < 7; i++) v[i] = (int16_t)((b[2 * i] << 8) | b[2 * i + 1]);
    snprintf(out, cap, "imu %d %d %d %d %d %d %d", v[0], v[1], v[2], v[4], v[5], v[6], v[3]);
}

// a command `c` and its answer into `out` (cap BODY + 1: a longer answer is cut to one that still fits a line; printable, no `$` or `*`)
static void command(const char *c, bool from_link, char *out, size_t cap) {
    unsigned long v;
    if (strcmp(c, "ping") == 0) {
        snprintf(out, cap, "pong %lu", (unsigned long)millis());
        return;
    }
    if (strcmp(c, "status") == 0) {
        snprintf(out, cap, "tx=%lu good=%lu bad=%lu g474=%lu", (unsigned long)seq, (unsigned long)rx.good, (unsigned long)rx.bad,
                 (unsigned long)g474_seq);
        return;
    }
    if (strcmp(c, "imu") == 0) {
        imu_read(out, cap);
        return;
    }
    if (sscanf(c, "rate %lu", &v) == 1) rate_hz = v;
    else if (sscanf(c, "pad %lu", &v) == 1) pad = v > NMEA_MAX ? NMEA_MAX : v;
    else if (sscanf(c, "baud %lu", &v) == 1 && v >= 1200) {
        if (from_link) {
            snprintf(out, cap, "? baud is USB only (the G474's is fixed at its build)");
            return;
        }
        baud = v;
        Serial1.updateBaudRate(baud);
    } else {
        snprintf(out, cap, "? %.40s", c);
        return;
    }
    snprintf(out, cap, "ok rate=%lu pad=%lu baud=%lu", (unsigned long)rate_hz, (unsigned long)pad, (unsigned long)baud);
}

static void send_line(uint32_t now) {
    char body[NMEA_MAX + 1], line[NMEA_MAX + 8];
    int n = snprintf(body, sizeof body, "ESP,%lu,%lu", (unsigned long)seq, (unsigned long)now);
    if (pad && n > 0 && (size_t)n < sizeof body - 2) {
        body[n++] = ',';
        for (uint32_t i = 0; i < pad && (size_t)n < sizeof body - 1; i++) body[n++] = 'x';
        body[n] = 0;
    }
    size_t ln = nmea_format(line, sizeof line, body);
    if (!ln) return;  // (a pad too long for NMEA_MAX: nothing sent)
    seq++;
    tx_bytes += ln;
    Serial1.write((const uint8_t *)line, ln);
}

void setup() {
    Serial.begin(115200);
    Serial1.setTxBufferSize(1024);
    Serial1.begin(baud, SERIAL_8N1, PIN_RX, PIN_TX);
    pinMode(PIN_LED, OUTPUT);
    digitalWrite(PIN_LED, HIGH);
    Wire.begin(PIN_SDA, PIN_SCL, 400000);
    Wire.setTimeOut(5);  // ms: a stuck bus costs the link loop at most this
}

void loop() {
    uint32_t now = millis(), us = micros();
    if (rate_hz == 0) {
        // back to back: top the TX buffer up, a few lines a pass (a full buffer blocks write, and availableForWrite may not show it:
        // bench 2026-12-04, an unbounded fill never left this loop and the reports stopped)
        for (int i = 0; i < 4 && Serial1.availableForWrite() > NMEA_MAX + 8; i++) send_line(now);
    } else if (us - last_tx_us >= 1000000UL / rate_hz) {
        last_tx_us += 1000000UL / rate_hz;
        if (us - last_tx_us > 1000000UL) last_tx_us = us;  // (after a rate change: no burst to catch up)
        send_line(now);
    }
    while (Serial1.available()) {
        unsigned long s;
        if (!nmea_feed(&rx, (char)Serial1.read())) continue;
        if (sscanf(rx.buf, "G474,%lu", &s) == 1) {
            g474_seq = s, g474_seen = true;
            digitalWrite(PIN_LED, LOW);
            blink_until = now + BLINK_MS;
        } else {  // the host's line, through the G474: answered over the link
            char ans[BODY + 1];
            command(rx.buf, true, ans, sizeof ans);
            if (!link_line(ans)) Serial.printf("! answer to %s not sent (no room)\n", rx.buf);
        }
    }
    while (Serial.available()) {
        char c = (char)Serial.read();
        if (c == '\n' || c == '\r') {
            if (cmd_n) {
                char ans[BODY + 1];
                cmd[cmd_n] = 0;
                command(cmd, false, ans, sizeof ans);
                Serial.println(ans);
            }
            cmd_n = 0;
        } else if (cmd_n < sizeof cmd - 1) {
            cmd[cmd_n++] = c;
        }
    }
    if ((int32_t)(now - blink_until) >= 0) digitalWrite(PIN_LED, HIGH);
    if (now - last_report >= REPORT_MS) {
        last_report = now;
        char g[16] = "-";
        if (g474_seen) snprintf(g, sizeof g, "%lu", (unsigned long)g474_seq);
        Serial.printf("tx=%lu tx_bytes=%lu rx_good=%lu rx_bad=%lu g474_seq=%s\n", (unsigned long)seq, (unsigned long)tx_bytes,
                      (unsigned long)rx.good, (unsigned long)rx.bad, g);
    }
}
