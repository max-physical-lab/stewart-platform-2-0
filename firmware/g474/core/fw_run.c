/* The core's setup and its one entry for time. */
#include <stdio.h>
#include <string.h>

#include "fw_core.h"
#include "fw_log.h"

void fw_cfg_default(fw_cfg_t *c) {
    c->ratio = FW_RATIO; /* rig JSON gearbox.ratio (fw_cfg.h) */
    c->rpm = FW_F5_RPM; /* hw/servo.py F5_RPM_MAX, the machine's speed field */
    c->acc = FW_F5_ACC; /* the reference jumps to each target (host/machine/machine.py ACC) */
    c->read_hz = 100.0;
    c->drives_switched = false; /* the app's build says it (the board: board.h; the emulator: its start) */
    c->pattern = FW_PATTERN;
    c->f5n = 0;
    c->tim_period = FW_TICK;
    c->tim_phase = 0.0;
    c->isr_margin = 0.1e-3;
    for (int i = 0; i < FW_N; i++) c->sign[i] = 1.0;
    c->hardened = true; /* the real build: the safety layer on (the parity tests, which compare with the unhardened Python model, turn it off) */
    c->fw_id = 0;
}

void fw_set_cal(fw_t *f, const double *abs_zero, const double *land) {
    memcpy(f->abs_zero, abs_zero, sizeof f->abs_zero);
    memcpy(f->land, land, sizeof f->land);
    f->cal_valid = true;
}

void fw_init(fw_t *f, const fw_cfg_t *c, const fw_port *p, double now) {
    memset(f, 0, sizeof *f);
    f->cfg = *c;
    f->acq_gap = 0.9 / c->read_hz;
    f->port = *p;
    f->state = FW_BOOTING;
    f->now = now;
    f->pattern = c->pattern;
    f->every = (int)nearbyint(1 / (c->read_hz * FW_TICK));
    f->f5n = c->f5n ? c->f5n : c->pattern == FW_PATTERN ? FW_F5N : c->pattern - 1;
    f->read_gaps = (int)nearbyint((f->pattern - f->f5n) / (c->read_hz * c->pattern * FW_DRIVE_TICK));
    if (f->read_gaps < 1) f->read_gaps = 1;
    f->usb_t = f->f5_t = now;
    f->last_tag = f->last_arr = NAN;
    f->tim_next = now + c->tim_phase;
    fw_play_init(&f->play);
    for (int i = 0; i < FW_N; i++) {
        fw_leg *l = &f->leg[i];
        f->slot0[i] = i * f->every / FW_N;
        l->asked = NAN;
        l->read_due = NAN;
        l->quiet = -INFINITY;
        l->reply_due = -INFINITY;
        l->q = l->t_read = NAN;
        l->q_ref = l->q_pre = NAN;
        l->heard = -INFINITY;
        l->ping_next = NAN; /* (fw_ping.c schedules it when the leg is first silent) */
        l->up_heard = l->up_en = NAN; /* no power-up waited for (fw_supply) */
        l->up_by = -INFINITY;
        l->fz_t = l->fz_c = NAN; /* no follow window yet (fw_reads.c follow_check) */
        l->slot_t = l->send_at = l->rw0 = l->rw1 = l->read_slot = INFINITY;
        l->read_at = l->acq_t = -INFINITY;
        l->drive = DV_OFF;
        fw_tick_init(&l->tick, FW_DRIVE_TICK);
    }
    for (int i = 0; i < FW_N; i++) { /* the wiring the sim has until a CONFIG says another: address leg+1, buses in threes, the flash's current */
        f->current_ma[i] = FW_CURRENT_MA_DEFAULT;
        f->addr[i] = (uint8_t)(i + 1);
        f->bus_of[i] = (uint8_t)(i / FW_PER_BUS);
    }
    for (int k = 0; k < FW_NB; k++) {
        for (int j = 0; j < FW_PER_BUS; j++) f->bus[k].legs[j] = FW_PER_BUS * k + j;
        f->bus[k].nlegs = FW_PER_BUS;
    }
}

/* The drives of `mask` are silent and the fault says so (`m`): the no-reply fault of fw_run. Their angles are taken away (fw_q_forget keeps each as the
 * reference of the next reboot), the fault stops the drives' targets as a silent drive does */
void fw_drives_silent(fw_t *f, unsigned mask, const char *m) {
    fw_q_forget(f, mask);
    fw_fail(f, m, false, false);
}

/* The motor supply's switch changed (fw_app.c mpwr_cmd). The G474 switches it, so the core is told what it did and is not left to find out from the
 * drives' silence; from here to the boot's end the core alone acts, and the host only watches (state, qok).
 *   off  every drive is unpowered. Nothing the core holds about a drive stands: no drive is on, enabled or tripped, no boot is done (a drive powers up
 *        with its count at 0), no timed step or control frame is still owed; the angles are taken away and kept as the next origins' references
 *        (fw_q_forget). Until it is on again nothing is asked of a drive or sent to one (fw_slots.c, fw_ping.c), and the machine is in fault saying so.
 *   on   every drive is powering up: the boot again, each leg by itself (fw_boot.c: wait until its drive's power-up is over, disable it, boot it). The state is
 *        booting from now, so no power command is taken meanwhile (fw_power.c), and it ends off with every qok, or in fault naming the leg and why. */
void fw_supply(fw_t *f, double now, bool on) {
    f->now = now;
    f->ndue = f->nctl = 0;
    f->booted_mask = f->adopted_mask = 0;
    f->stop_settles = f->braked = f->relapse = f->trip_only = false;
    f->last_tag = f->last_arr = NAN;
    fw_q_forget(f, FW_ALL_LEGS);
    for (int i = 0; i < FW_N; i++) {
        fw_leg *l = &f->leg[i];
        l->adopted = l->enabled = l->tripped = l->suspect = l->boot_wr = l->en_seen = l->retry = false;
        l->boot = 0;
        l->rewrites = l->misses = 0;
        l->offs = 0;
        l->drive = DV_OFF;
        l->want = WANT_NONE;
        l->diag = 0;
        l->asked = NAN; /* (a request out: its reply, if one comes, is nobody's) */
        l->read_slot = l->rw0 = l->rw1 = INFINITY;
        l->reply_due = -INFINITY;
        l->ping_next = NAN;
        l->up = on && f->cfg.hardened; /* (the unhardened core is the Python model's: its drives are in the state the boot wants) */
        l->up_heard = l->up_en = NAN;
        l->up_by = now + FW_MPWR_UP_S;
    }
    f->unpowered = !on;
    f->has_fault = false; /* what the drives did before is over with their power */
    f->fault[0] = 0;
    if (!on) {
        f->fresh_mask = f->reboot_mask = 0;
        f->state = FW_FAULT;
        fw_say(f, "motor power off (the host): every drive is unpowered, legs held where they stand, crank angles kept as their references (qok 0)");
        return;
    }
    f->fresh_mask = FW_ALL_LEGS;
    f->reboot_mask = f->cfg.hardened ? FW_ALL_LEGS : 0; /* each leg's boot is its own: another leg's fault does not end it (fw_slots.c boot_filter) */
    f->up_at = now;
    f->state = FW_BOOTING;
    f->boot_sent = false; /* (fw_run starts it, once the wiring is known) */
}

/* Host silence (fw_cfg.h: FW_USB_QUIET, FW_USB_RELEASE, #945): ON only. Past QUIET the machine is `host_quiet`, holding (nothing to do: the playout stands at the last pose);
 * past RELEASE the drives are let go by the host's own Release (a fault first, so the release is the one taken from a fault: safe at any pose, no rest wait). The exit is an Enable. */
static void host_silence(fw_t *f, double t) {
    if (f->state != FW_ON) {
        f->host_quiet = false;
        return;
    }
    double silent = t - f->usb_t;
    if (silent > FW_USB_RELEASE) {
        char m[64], line[96];
        snprintf(m, sizeof m, "host silent for %.0f ms: drives released", silent * 1e3);
        f->host_quiet = false;
        f->quiet_released++;
        fw_quiet_note(f, silent * 1e3);
        fw_fail(f, m, false, true);
        if (f->port.log) {
            fw_log_error(line, sizeof line, m);
            f->port.log(f->port.ctx, line);
        }
        f->silence_released = fw_power(f, t, FW_POWER_RELEASE);
    } else if (silent > FW_USB_QUIET && !f->host_quiet) {
        f->host_quiet = true;
        f->quiet_n++;
    }
}

void fw_quiet_note(fw_t *f, double ms) {
    f->quiet_max_ms = ms > 65535.0 ? 65535U : ms > f->quiet_max_ms ? (uint16_t)ms : f->quiet_max_ms;
}

double fw_silence_due(const fw_t *f) {
    if (f->state != FW_ON) return INFINITY;
    return f->usb_t + (f->host_quiet ? FW_USB_RELEASE : FW_USB_QUIET);
}

/* everything due at `now`: the buses' frames were delivered by fw_can_rx; the boot, requests given up
 * on (C2), the timed steps, a silent host, the F5 timer and each locked drive's slots */
void fw_run(fw_t *f, double t) {
    f->now = t;
    if (!f->boot_sent && f->cal_valid && !f->unpowered) fw_boot_start(f);
    unsigned late = 0, out = 0, silent = 0;
    for (int i = 0; i < FW_N; i++)
        if (!isnan(f->leg[i].asked) && t - f->leg[i].asked > FW_NO_REPLY) late |= 1u << i; /* (NaN: none out) */
    for (int i = 0; i < FW_N; i++) { /* given up on (C2): left alone a moment, asked again; MISSES in a row fault */
        if (!(late >> i & 1)) continue;
        fw_leg *l = &f->leg[i];
        if (l->req_kind == RQ_PING) { /* a heartbeat ping: nothing is lost, no miss, no fault (fw_ping.c) */
            fw_ping_given_up(f, i);
            continue;
        }
        if (l->req_kind == RQ_UP) { /* a drive that is powering up: the same (fw_boot.c) */
            fw_up_given_up(f, i);
            continue;
        }
        l->asked = NAN;
        l->read_slot = l->rw0 = l->rw1 = INFINITY; /* (its reply, if it comes yet, samples the tick only) */
        if (t + FW_QUIET_GIVE_UP > l->quiet) l->quiet = t + FW_QUIET_GIVE_UP;
        l->asks++;
        l->giveups++;
        if (f->port.log) { /* the bridge's "X": a request unanswered 150 ms */
            char line[48];
            fw_log_giveup(line, sizeof line, fw_bus_of(f, i), t, 1);
            f->port.log(f->port.ctx, line);
        }
        fw_q_giveup(f, i, t); /* (the first of a run keeps its q: fw_turn.c) */
        if (++l->misses >= FW_MISSES) out |= 1u << i;
    }
    fw_q_settle(f, t);
    if (out) {
        char m[96], l[24];
        for (int i = 0; i < FW_N; i++) /* the legs that went silent, before their count is reset: these out, and any other not answering lately */
            if (f->leg[i].misses > 0) silent |= 1u << i;
        for (int i = 0; i < FW_N; i++)
            if (out >> i & 1) f->leg[i].misses = 0;
        fw_legs_str(l, sizeof l, out);
        snprintf(m, sizeof m, "legs %s: no reply %d\xc3\x97 %.0f ms (\xc2\xa7" "6)", l, FW_MISSES, FW_NO_REPLY * 1e3);
        f->reboot_mask &= ~(out | silent); /* a boot of theirs under way ends here (nobody answers it); another leg's goes on */
        fw_drives_silent(f, out | silent, m); /* a drive that was silent may have restarted: its 0x31 begins at 0 again, so its q (c + 0x31) is not kept; the others keep theirs */
    }
    for (;;) { /* the timed steps, earliest first, in the order they were set */
        int b = -1;
        for (int k = 0; k < f->ndue; k++)
            if (f->due[k].t <= t && (b < 0 || f->due[k].t < f->due[b].t || (f->due[k].t == f->due[b].t && f->due[k].k < f->due[b].k))) b = k;
        if (b < 0) break;
        fw_due d = f->due[b];
        f->due[b] = f->due[--f->ndue];
        fw_due_run(f, &d);
    }
    fw_ctl_flush(f); /* the control frames a bus could not take earlier (fw_ctl.c) */
    fw_stop_settle(f); /* a Stop's F7s that have just gone out (fw_power.c) */
    host_silence(f, t);
    if (t >= fw_send_wake(f)) fw_sends(f, t); /* the F5 timer, each locked drive's slots */
}

/* the first time anything of the core's own can be due (the port arms its timer for it) */
double fw_next_wake(const fw_t *f) {
    double w = fw_send_wake(f);
    if (f->ndue)
        for (int k = 0; k < f->ndue; k++)
            if (fw_lt(f->due[k].t, w)) w = f->due[k].t;
    double s = fw_silence_due(f);
    if (fw_lt(s, w)) w = s;
    if (f->nctl && fw_lt(f->now + FW_TICK, w)) w = f->now + FW_TICK; /* a control frame waiting for its bus: asked again next tick */
    double a = fw_amin(f);
    if (!isnan(a) && fw_lt(a + FW_NO_REPLY, w)) w = a + FW_NO_REPLY;
    if (!f->boot_sent && f->cal_valid && !f->unpowered) w = f->now;
    return w;
}

void fw_status(const fw_t *f, double now, fw_status_t *s) {
    bool tripped = false;
    for (int i = 0; i < FW_N; i++) {
        bool known = f->qok_mask >> i & 1; /* a leg with no crank angle (adopted: its q is relative to its power-up pose) reports none: NaN, not a pose */
        s->t[i] = known ? f->leg[i].t_read : NAN;
        s->q[i] = known ? f->leg[i].q : NAN;
        s->drive[i] = f->leg[i].drive;
        tripped = tripped || f->leg[i].drive == DV_TRIPPED;
    }
    s->state = f->state;
    s->has_fault = f->has_fault;
    memset(s->fault, 0, sizeof s->fault);
    memcpy(s->fault, f->fault, sizeof f->fault);
    unsigned stopping = fw_ctl_pending(f, 0xF7); /* a Stop not on the wire yet is said so, not hidden behind state "stopped" */
    if (stopping) {
        char l[24];
        fw_legs_str(l, sizeof l, stopping);
        snprintf(s->fault, sizeof s->fault, "stop: F7 not yet on the wire for legs %s (its bus is recovering or full)%s%s", l, f->has_fault ? "; " : "",
                 f->has_fault ? f->fault : "");
        s->has_fault = true;
    }
    s->clearable = tripped && (f->state == FW_OFF || (f->state == FW_FAULT && f->trip_only));
    s->now = now;
    s->off = f->play.off;
    s->qok = f->qok_mask;
    s->pings = f->cfg.hardened;
    s->back = fw_back(f, now);
}
