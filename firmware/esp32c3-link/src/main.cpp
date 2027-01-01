// The ESP32-C3 end of the G474 link (platformio.ini): send `$ESP,<seq>,<up_ms>*HH` on Serial1 (every 20 ms by default), read the
// G474's `$G474,<seq>*HH` lines, and print the counts once a second on the USB serial.
//
// Commands, one per line, from the USB serial or from the host through the G474 (any line that is not its `G474,` heartbeat: the
// host's `esp send`, host/machine/espaux.py). Each is answered with one line to where it came from (the defaults come back at reset):
//   ping           pong <us>   (µs since boot: the ESP's clock, whole; an imu line's stamp is the same clock in 10 µs units mod 100 s)
//   status         tx=<heartbeats sent> good=<good lines in> bad=<bad lines in> g474=<the G474's last heartbeat seq>
//   rate <hz>      heartbeat lines per second; 0 = back to back (as fast as the UART takes them)
//   pad <n>        n filler characters in each heartbeat (`$ESP,<seq>,<up_ms>,<pad>*HH`), up to what fits a line
//   baud <b>       Serial1's baud, USB only (both ends must agree: the G474's is BOARD_AUX_BAUD, fixed at its build)
//   reboot         `rebooting`, then a restart
//   counts         imu=<stream samples taken> skipped=<stream slots skipped> drop_imu=<samples not sent: no TX room> drop_ans=<answers not sent>
//   info           elf=<the image's ELF SHA-256, 8 hex> slot=<app0|app1> probation=<0|1> reset=<esp_reset_reason> up=<ms>
//   imu            one plate IMU sample, raw counts: `imu ax ay az gx gy gz t ts` (t: the die's temperature, its transfer in host/sense/imumount.py; the scales: imu cfg; ts: when it was read, the ESP clock in 10 µs units mod 100 s), or `imu none (…)`
//   imu <hz>       a stream of those lines to the link (0 stops; at most 1000)
//   imu rate <query>  read stream rate without changing it; echo the eight lowercase hex digits with the answer
//   imu cfg <a> <g> <dlpf> [<adlpf>]  ranges ±2/4/8/16 g (a 0-3: 16384 >> a counts/g), ±250/500/1000/2000 dps (g 0-3: 131 >> g counts/dps), gyro filter 0-6; adlpf: the accelerometer's own (A_DLPF_CFG 0-7: 460/184/92/41/20/10/5/460 Hz; not set: the sensor's reset)
//   imu avg <n>    average n reads into each line (default 5; 1 = every read a line; the reads a second are rate x n, at most 1000, so `imu 200` reads at 1 kHz; `imu 0` puts it back to 5): stamped at the window's middle
//   imu id         its WHO_AM_I        i2c scan   the addresses that acknowledge
//   ota begin <size> <md5> · D<off><base64> · ota end · ota abort · ota confirm · ota status   a firmware update (src/ota.h)
// Anything else is answered `? <line>`. The USB also gets a report once a second, with tx_bytes: a link test reads the offered load beside
// what the G474 counts (HEALTH aux).
#include <Arduino.h>

#include <esp_timer.h>

#include "imu.h"
#include "linkcmd.h"
#include "ota.h"

#include "nmea_line.h"

static const int PIN_RX = 4, PIN_TX = 10, PIN_LED = 8;  // LED: SuperMini GPIO8, active low; held off (the user 2026-12-05: a blink per G474 heartbeat is a nuisance)
static const uint32_t REPORT_MS = 1000;
static const size_t BODY = NMEA_MAX - 4;  // a line body's bytes at most (what nmea_format takes; the G474's FW_AUX_TEXT)

static nmea_rx rx;
static uint32_t seq, g474_seq, last_tx_us, last_report, tx_bytes;
static uint32_t drop_ans, drop_imu;  // lines not sent for no room in Serial1's TX buffer: answers, stream samples
static bool g474_seen;
static uint32_t rate_hz = 50, pad = 0, baud = 1000000;  // = the G474 BOARD_AUX_BAUD (firmware/g474/machines/stewart/board.h)
static char cmd[BODY + 1];
static uint32_t reboot_at;  // 0: none due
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

// a command `c` and its answer into `out` (cap BODY + 1: a longer answer is cut to one that still fits a line; printable, no `$` or `*`;
// which command `c` is: linkcmd.h, host-tested)
static void command(const char *c, bool from_link, char *out, size_t cap) {
    unsigned long v;
    switch (linkcmd_head(c)) {
        case LINKCMD_PING:
            snprintf(out, cap, "pong %lld", (long long)esp_timer_get_time());
            return;
        case LINKCMD_STATUS:
            snprintf(out, cap, "tx=%lu good=%lu bad=%lu g474=%lu", (unsigned long)seq, (unsigned long)rx.good, (unsigned long)rx.bad,
                     (unsigned long)g474_seq);
            return;
        default:
            break;
    }
    if (imu_command(c, out, cap) || ota_command(c, out, cap)) return;
    switch (linkcmd_tail(c, from_link, &v)) {
        case LINKCMD_COUNTS: {
            uint32_t n, skipped;
            imu_counts(&n, &skipped);
            snprintf(out, cap, "counts imu=%lu skipped=%lu drop_imu=%lu drop_ans=%lu", (unsigned long)n, (unsigned long)skipped,
                     (unsigned long)drop_imu, (unsigned long)drop_ans);
            return;
        }
        case LINKCMD_REBOOT:
            snprintf(out, cap, "rebooting");
            reboot_at = millis() + 20;  // (the answer goes out first)
            return;
        case LINKCMD_RATE:
            rate_hz = v;
            break;
        case LINKCMD_PAD:
            pad = linkcmd_pad_clamp(v);
            break;
        case LINKCMD_BAUD:
            baud = v;
            Serial1.updateBaudRate(baud);
            break;
        case LINKCMD_BAUD_USB_ONLY:
            snprintf(out, cap, "? baud is USB only (the G474's is fixed at its build)");
            return;
        default:  // LINKCMD_UNKNOWN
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
    Serial.setRxBufferSize(4096);  // (a USB-fed update's lines: the default 256 B cut them)
    ota_begin();  // (first: an image on probation has its deadline running before anything else can hang)
#ifdef OTA_TEST_BOOT  // the rollback's bench test images (platformio.ini env:rollback-crash, env:rollback-hang): never fit to run
    if (OTA_TEST_BOOT == 1) abort();
    for (;;) delay(1000);
#endif
    Serial.begin(115200);
    Serial1.setTxBufferSize(1024);
    Serial1.setRxBufferSize(8192);  // the update's window in flight (host/machine/espota.py WINDOW) while a flash sector is erased
    Serial1.begin(baud, SERIAL_8N1, PIN_RX, PIN_TX);
    pinMode(PIN_LED, OUTPUT);
    digitalWrite(PIN_LED, HIGH);
    imu_begin();
    link_line("boot");  // the ESP's clock begins again: the host's map of it starts anew (host/machine/espaux.py Heard)
    enableLoopWDT();  // a loop stuck 5 s resets (and an image on probation then rolls back: src/ota.h)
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
        } else {  // the host's line, through the G474: answered over the link
            char ans[BODY + 1];
            command(rx.buf, true, ans, sizeof ans);
            if (!link_line(ans)) {
                drop_ans++;
                Serial.printf("! answer to %s not sent (no room)\n", rx.buf);
            }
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
    char imu[BODY + 1];
    if (!ota_busy() && imu_poll(us, imu, sizeof imu) && !link_line(imu)) drop_imu++;  // (a sample with no room is dropped, and counted: counts)
    if (reboot_at && (int32_t)(now - reboot_at) >= 0) {
        Serial1.flush();
        ESP.restart();
    }
    if (now - last_report >= REPORT_MS) {
        last_report = now;
        char g[16] = "-";
        if (g474_seen) snprintf(g, sizeof g, "%lu", (unsigned long)g474_seq);
        Serial.printf("tx=%lu tx_bytes=%lu rx_good=%lu rx_bad=%lu g474_seq=%s\n", (unsigned long)seq, (unsigned long)tx_bytes,
                      (unsigned long)rx.good, (unsigned long)rx.bad, g);
    }
}
