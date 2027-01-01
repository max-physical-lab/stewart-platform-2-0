/* The check stroke of an Enable (#341): a drive that took its F3 1 can come up unable to hold a slow move (once in about sixty Enables one leg of six, on, untripped,
 * its position reads right), and in the cases on record its next F3 0 and F3 1 brought it back. So before the machine is `on` every leg goes a small way out and back, slowly enough that such a
 * drive is left behind, and each position read on the way is held against the target.
 *   the move   every crank FW_PROVE_DEG toward the middle of its range and back to where it stood when the Enable came, along 16 u^2 (1-u)^2 (at rest at both ends and at
 *              the turn): the host sends the angles of that moment until it hears `on` and after.
 *   behind     more than FW_PROVE_LAG at any read: that leg's drive alone is disabled and enabled again (fw_power.c fw_reenable_legs), the others holding, and the stroke starts
 *              over for all from there (it still ends where the Enable found them), FW_PROVE_TRIES times in one Enable. After those the Enable ends in a follow fault of that
 *              leg, with its diagnosis; the next Enable starts at it.
 *   unread     the stroke stands still while a leg's read is older than FW_READ_FRESH; the drive's own silence faults as in any state (fw_run.c), and the stroke at FW_PROVE_CAP.
 * The state stays `enabling`: no TARGET is taken, a Stop brakes the legs where they are. A leg is `unproven` from its F3 1 to the end of a stroke, whatever stops it between:
 * an Enable that resumes from `stopped` or a fault makes the stroke first.
 * What it does not see: the encoder sits on the motor, so a crank loose behind it (a slipped belt, a loose clamp) follows the check like a sound one. */
#include <stdio.h>

#include "fw_core.h"
#include "fw_log.h"

#define DEG (FW_TWO_PI / 360.0)

bool fw_proving(const fw_t *f) { return f->state == FW_ENABLING && f->en_mask == 0; }

static void passed(fw_t *f) {
    f->unproven = 0;
    fw_admit_reset(f);
    f->state = FW_ON;
    f->usb_t = f->now;
}

/* Every leg holds a target it stands at (its own zero, or where it was read: fw_set_target_all). en_mask 0: no drive waits for its F3 1 */
void fw_prove_start(fw_t *f) {
    if (!f->cfg.prove) {
        passed(f);
        return;
    }
    for (int i = 0; i < FW_N; i++) {
        double lo, hi;
        fw_q_range(f, i, &lo, &hi);
        fw_leg *l = &f->leg[i];
        double at = f->cfg.sign[i] * l->target / f->cfg.ratio[i] + l->c;
        if (!f->pv_tries) l->pv_home = at;
        l->pv_off = at - l->pv_home;
        l->pv_way = (l->pv_home > (lo + hi) / 2 ? -FW_PROVE_DEG_OF(i) : FW_PROVE_DEG_OF(i)) * DEG;
    }
    f->en_mask = f->pv_late = 0;
    f->pv_s = 0.0;
    f->pv_at = f->now;
    f->pv_by = f->now + FW_PROVE_CAP;
}

/* at each tick of the F5 timer while proving: the targets of this instant (sent by fw_stream), and the end */
void fw_prove_tick(fw_t *f, double t) {
    double dt = t - f->pv_at;
    f->pv_at = t;
    unsigned stale = fw_stale_legs(f);
    f->pv_late |= stale;
    if (t > f->pv_by) {
        char m[96], l[24];
        fw_legs_str(l, sizeof l, f->pv_late);
        snprintf(m, sizeof m, "enable: the check stroke did not end in %.1f s: legs %s read too late", FW_PROVE_CAP, l);
        fw_fail(f, m, false);
        return;
    }
    if (stale) return;
    f->pv_s += dt;
    double u = f->pv_s < FW_PROVE_T ? f->pv_s / FW_PROVE_T : 1.0, w = 4.0 * u * (1.0 - u), left = (1.0 - u) * (1.0 - u) * (1.0 + 2.0 * u);
    for (int i = 0; i < FW_N; i++) f->leg[i].target = fw_motor(f, i, f->leg[i].pv_home + f->leg[i].pv_off * left + f->leg[i].pv_way * w * w);
    if (u >= 1.0) passed(f);
}

/* a position read r (motor rad) of leg i while proving */
void fw_prove_got(fw_t *f, int i, double r) {
    double behind = fabs(f->leg[i].target - r) / (f->cfg.ratio[i] * DEG);
    if (!(behind > FW_PROVE_LAG_OF(i))) return;
    char m[144];
    if (f->pv_tries < FW_PROVE_TRIES) {
        f->pv_tries++;
        snprintf(m, sizeof m, "enable: leg %d: its motor was %.2f deg behind the check stroke, its drive is enabled again (%d of %d in this Enable)", i, behind, f->pv_tries, FW_PROVE_TRIES);
        if (f->port.log) {
            char line[160];
            fw_log_error(line, sizeof line, m);
            f->port.log(f->port.ctx, line);
        }
        fw_reenable_legs(f, f->now, 1u << i);
        return;
    }
    snprintf(m, sizeof m, "leg %d: drive does not follow the check stroke of the Enable (its motor %.2f deg behind, in this Enable a drive was enabled again %d times)", i, behind, f->pv_tries);
    fw_fail_defer(f, m, i);
}
