/* The G474's power states and what it does when a drive fails: host/fwpower.py (controller-g474 §6).
 *   booting  power-up: configure, find each origin, then off
 *   off      drives disabled, the platform where it fell (reads go on)
 *   enabling F3 1 per drive, then (once all are enabled) 0x92 -> F5 here per drive; on
 *   on       the host's crank angles go out as F5 (silent past USB_FAULT: fault, the last targets held)
 *   stopped  F7: every drive braked to rest and holding; the host ignored
 *   fault    something failed: the running drives hold where they were (the heartbeat; after an E-stop no
 *            F5 at all: the F7 stands), the host ignored
 *   clearing 0x3D sent to the tripped drives; stopped once they re-enable and are resynced, else fault again
 * Commands (fw_power): enable, release, stop, clear; a refusal says why in f->err (the Python's ValueError). */
#include <stdio.h>
#include <string.h>

#include "fw_core.h"

static const char *const STATE[] = {"booting", "off", "enabling", "on", "stopped", "fault", "clearing"};
static const char *const ACTION[] = {"enable", "release", "stop", "clear", "reboot"};
#define ALL ((1u << FW_N) - 1)

static bool at_rest(fw_t *f, const char *action) {
    unsigned stale = fw_stale_legs(f);
    if (stale) { /* a leg that has not answered lately: its last speed is not its speed */
        char l[24];
        fw_legs_str(l, sizeof l, stale);
        snprintf(f->err, sizeof f->err, "%s: legs %s have not answered a position read for %.0f ms: not known to be at rest", action, l, FW_READ_FRESH * 1e3);
        return false;
    }
    double m = 0.0;
    for (int i = 0; i < FW_N; i++) {
        double a = fabs(f->leg[i].qd);
        if (isnan(a)) { m = NAN; break; }
        if (a > m) m = a;
    }
    if (m > FW_REST) {
        snprintf(f->err, sizeof f->err, "%s: the platform is moving (stop, let it come to rest)", action);
        return false;
    }
    return true;
}

static bool refuse(fw_t *f, const char *what, unsigned mask, const char *tail) {
    char s[24];
    fw_legs_str(s, sizeof s, mask);
    snprintf(f->err, sizeof f->err, "%s %s %s", what, s, tail);
    return false;
}

/* A Release lets the platform fall. With a leg whose crank angle is unknown (found running at power-up: the machine may be
 * standing up there) it is asked twice: the first is refused and says so, the same command within FW_RELEASE_CONFIRM s is
 * the confirmation. There is no "force" on the wire, and none is guessed from a single frame. */
static bool release_confirmed(fw_t *f, double now) {
    if (f->release_ok_until > 0.0 && now <= f->release_ok_until) {
        f->release_ok_until = 0.0;
        return true;
    }
    f->release_ok_until = now + FW_RELEASE_CONFIRM;
    char s[24];
    fw_legs_str(s, sizeof s, ALL & ~f->qok_mask);
    snprintf(f->err, sizeof f->err, "release: legs %s hold the platform at an unknown height (no crank angle, qok 0) and it falls when they let go: "
             "Stop and support it, then Release again within %.0f s to confirm", s, FW_RELEASE_CONFIRM);
    return false;
}

bool fw_power(fw_t *f, double now, int action) {
    fw_state s = f->state;
    unsigned tripped = fw_legs_where(f, 0);
    f->now = now;
    f->err[0] = 0;
    if (action == FW_POWER_ENABLE && (s == FW_OFF || s == FW_STOPPED)) {
        if (!at_rest(f, "enable")) return false; /* (also: every leg's position is a fresh read, the zero and the slew base are taken from it) */
        if (f->qok_mask != ALL) return refuse(f, "enable: legs", ALL & ~f->qok_mask, "have no crank angle (found running at power-up): POWER reboot each with the platform on its landing");
        if (tripped) return refuse(f, "enable: legs", tripped, "are tripped (0x3E): Clear first");
        if (s == FW_OFF) {
            for (int i = 0; i < FW_N; i++) { /* F3 1 first (it clears the lag a disabled drive has gathered and shifts its coordinates by it, servo42d-model §5); the zero follows in enabled_step, when 0x39 is ~0 */
                f->leg[i].cmd = f->leg[i].q;
                if (FW_ENABLE_STAGGER > 0.0 && i > 0) fw_at(f, now + i * FW_ENABLE_STAGGER, TS_ENLEG, 1u << i, NAN); /* (bench: one leg at a time) */
                else fw_send_ctl(f, i, 0xF3, true);
                f->leg[i].drive = DV_ON;
            }
            fw_expect(f, FW_ENABLE_STAGGER > 0.0 ? 1u : ALL);
            f->last_tag = f->last_arr = NAN;
            f->en_tries = 0;
            f->state = FW_ENABLING;
            fw_at(f, now + FW_SETTLE + (FW_ENABLE_STAGGER > 0.0 ? (FW_N - 1) * FW_ENABLE_STAGGER : 0.0), TS_ENABLED, 0, NAN);
        } else if (fw_legs_where(f, 2) != ALL) { /* stopped after a clear that never ran the others */
            return refuse(f, "enable: legs", fw_legs_where(f, 1), "are disabled: Release, then Enable");
        } else {
            fw_set_target_all(f); /* resume where it stands */
            fw_admit_reset(f);
            f->state = FW_ON;
            f->has_fault = false;
            f->usb_t = now;
            f->braked = false;
            fw_f5_all(f);
        }
    } else if (action == FW_POWER_RELEASE && (s == FW_ON || s == FW_STOPPED || s == FW_FAULT)) {
        if (s != FW_FAULT) {
            if (!at_rest(f, "release")) return false;
        } else if (f->booted_mask != ALL) {
            snprintf(f->err, sizeof f->err, f->cfg.hardened ? "release: the boot failed, there are no origins: reboot the failed legs (POWER reboot) or power-cycle the machine"
                                                            : "release: the boot failed, there are no origins: power-cycle the machine"); /* (the unhardened text is the Python model's) */
            return false;
        }
        if (f->qok_mask != ALL && !release_confirmed(f, now)) return false;
        fw_set_target_all(f); /* F5 where each stands: no lag for F3 0 to refuse (§4) */
        fw_f5_all(f);
        f->state = FW_OFF;
        f->has_fault = false;
        f->braked = false;
        fw_at(f, now + FW_RELEASE_AFTER, TS_RELEASE, 0, NAN);
    } else if (action == FW_POWER_STOP && (s == FW_ON || s == FW_ENABLING || s == FW_FAULT || s == FW_CLEARING ||
                                          (s == FW_BOOTING && f->adopted_mask))) { /* (booting with a drive found running: it is stopped too) */
        for (int i = 0; i < FW_N; i++)
            if (f->leg[i].drive == DV_ON || f->leg[i].adopted) fw_send_ctl(f, i, 0xF7, false); /* queued if its bus cannot take it now: fw_ctl.c */
        if (s == FW_ON || s == FW_ENABLING) f->state = FW_STOPPED;
        f->braked = true;
    } else if (action == FW_POWER_CLEAR && tripped && (s == FW_FAULT || s == FW_OFF)) {
        if (s == FW_FAULT && !f->trip_only) {
            snprintf(f->err, sizeof f->err, "clear: not only stall trips (%s): Release, then Enable", f->fault);
            return false;
        }
        bool running = true;
        for (int i = 0; i < FW_N; i++)
            if (f->leg[i].drive != DV_TRIPPED && f->leg[i].drive != DV_ON) running = false;
        f->clear_to = s == FW_FAULT && running ? FW_STOPPED : FW_OFF;
        f->trip_only = true; /* from off: only these trips are left */
        for (int i = 0; i < FW_N; i++)
            if (tripped >> i & 1) {
                fw_send_ctl(f, i, 0x3D, false);
                f->leg[i].drive = DV_CLEARING;
                f->leg[i].epoch++; /* a read asked before the 0x3D still says tripped */
                f->leg[i].quiet = now + FW_CLEAR_QUIET;
            }
        f->state = FW_CLEARING;
        f->relapse = false;
        fw_at(f, now + FW_CLEAR_WAIT, TS_EXPECT, tripped, NAN); /* past every re-enable (1.28-1.38 s): asked now */
        fw_at(f, now + FW_CLEAR_WAIT, TS_CLEARED, tripped, NAN);
    } else if (action == FW_POWER_CLEAR && (s == FW_FAULT || s == FW_OFF)) {
        snprintf(f->err, sizeof f->err, "clear: no drive is tripped: Release, then Enable");
        return false;
    } else {
        snprintf(f->err, sizeof f->err, "%s: not while %s", ACTION[action], STATE[s]);
        return false;
    }
    return true;
}

/* POWER reboot (wire action 5 + a leg): the boot of ONE drive again, for a leg that has no crank angle (found running at
 * power-up, then released) or whose boot failed. Only off or fault; that leg disabled; its crank angle unknown (a known one is
 * never taken from the landing again); nothing is sent to any other drive. Like a power-up it takes the leg to be on its
 * landing. The answer is "started": the leg's qok bit coming up in STATUS is the proof. */
bool fw_reboot(fw_t *f, double now, int leg) {
    f->now = now;
    f->err[0] = 0;
    fw_state s = f->state;
    if (leg < 0 || leg >= FW_N) {
        snprintf(f->err, sizeof f->err, "reboot: no leg %d", leg);
        return false;
    }
    if (s != FW_OFF && s != FW_FAULT) {
        snprintf(f->err, sizeof f->err, "reboot: not while %s (off or fault only)", STATE[s]);
        return false;
    }
    const fw_leg *l = &f->leg[leg];
    if (f->qok_mask >> leg & 1) {
        snprintf(f->err, sizeof f->err, "reboot: leg %d's crank angle is known (qok 1): it is not taken from the landing again", leg);
        return false;
    }
    if (l->drive != DV_OFF || l->enabled) {
        snprintf(f->err, sizeof f->err, "reboot: leg %d is not disabled (drive held or running, 0x3A = %d): Release first", leg, l->enabled ? 1 : 0);
        return false;
    }
    fw_boot_restart(f, leg);
    return true;
}
