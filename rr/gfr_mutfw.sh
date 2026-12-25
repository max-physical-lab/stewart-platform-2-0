#!/bin/sh
# Reader's mutants of the board's half (fw_ping.c, fw_cfg.h) under the firmware's own unit tests (throwaway).
cd firmware/g474 || exit 1
try() { # name file sed
  cp "$2" /tmp/keep; [ -z "$3" ] || sed -i "$3" "$2"
  if [ -n "$3" ] && cmp -s "$2" /tmp/keep; then echo "$1: NOT APPLIED"; return; fi
  if make -s build/fwtest > /tmp/mk 2>&1; then build/fwtest > /tmp/out 2>&1; echo "$1: rc $? | $(grep -i "fail\|ut_" /tmp/out | head -3 | tr '\n' ';' | cut -c1-300)"; else echo "$1: does not build: $(tail -2 /tmp/mk)"; fi
  cat /tmp/keep > "$2"
}
try clean core/fw_ping.c ""
try window-ten-times core/fw_cfg.h 's/^#define FW_BACK_WINDOW (.*0\.05)/#define FW_BACK_WINDOW 7.0/'
try window-below-the-period core/fw_cfg.h 's/^#define FW_BACK_WINDOW (.*0\.05)/#define FW_BACK_WINDOW 0.40/'
try window-forever core/fw_ping.c 's/now - f->leg\[i\].heard <= FW_BACK_WINDOW/!isnan(f->leg[i].heard)/'
try reported-in-its-reboot core/fw_ping.c 's/ \&\& !(f->reboot_mask \& bit);/;/'
try reported-with-an-angle core/fw_ping.c 's/ \&\& !(f->qok_mask \& bit)//'
try reported-in-every-state core/fw_ping.c 's/(f->state == FW_OFF || f->state == FW_FAULT) \&\& !(f->qok/!(f->qok/'
try never-reported core/fw_ping.c 's/back |= 1u << i;/back |= 0;/'
try off-only core/fw_ping.c 's/(f->state == FW_OFF || f->state == FW_FAULT) \&\& !(f->qok/(f->state == FW_OFF) \&\& !(f->qok/'
