/* The G474 firmware core (the spec of the simulated machine too, host/emu/cmachine.py since E4): bus mode, "locked" delivery, whole-count F5 targets. No HAL: a port feeds it
 * frames and time and takes frames out (fw_port). Time is G474 seconds (double); every entry takes
 * `now`, the time the caller reached (the Python's p.t). One object, static storage, no heap. */
#ifndef FW_CORE_H
#define FW_CORE_H

#include "fw_can42d.h"
#include "fw_play.h"
#include "fw_tick.h"

typedef enum { FW_BOOTING, FW_OFF, FW_ENABLING, FW_ON, FW_STOPPED, FW_FAULT, FW_CLEARING } fw_state;
typedef enum { DV_OFF, DV_ON, DV_TRIPPED, DV_CLEARING } fw_dv;
typedef enum { RQ_NONE, RQ_POS, RQ_EN, RQ_TRIP, RQ_STALL_RD, RQ_STALL_WR, RQ_SILENCE, RQ_ORIGIN, RQ_ERR, RQ_SPD, RQ_CFG, RQ_CFGW, RQ_PING, RQ_UP, RQ_DSTAT, RQ_DIO, RQ_DHOME, RQ_DORIGIN } fw_rq; /* RQ_DSTAT, RQ_DIO, RQ_DHOME, RQ_DORIGIN: a follow fault's diagnosis reads 0x3E, 0x34, 0x00 0x90 and 0x35 (fw_boot.c); the 0x35 has a kind of its own, so a late answer to it can never be taken for the boot's origin (RQ_ORIGIN); RQ_PING: the drive heartbeat's version read (fw_ping.c); RQ_UP: the 0x3A a leg asks while its drive powers up (fw_boot.c); kinds after RQ_CFGW, so expected()'s tables (kinds below RQ_CFG) are untouched */
typedef enum { WANT_NONE, WANT_EN, WANT_TRIP } fw_want;
typedef enum { TS_ENABLED, TS_RELEASE, TS_RELEASED, TS_EXPECT, TS_CLEARED, TS_DIAG } fw_ts;
/* a follow fault's diagnosis: the step a leg waits for, in the order asked (0: none). 0x39 first: the lag it shows is the key datum and a hold ends it */
enum { DG_NONE, DG_ERR, DG_ORIGIN, DG_SPD, DG_STAT, DG_IO, DG_HOME, DG_END };
/* how a diagnosis ended, and what its end ordered for the leg (the F5 itself waits for its bus): the codes FDIAG carries (host/link/wire.py), so a new one goes last */
typedef enum { DE_NONE, DE_COMPLETE, DE_CAP, DE_SECOND_FAULT, DE_POWER_COMMAND, DE_SUPPLY_OFF } fw_dend;
typedef enum { DH_NOT_HELD, DH_HELD, DH_READ_TOO_OLD } fw_dhold;

/* one register of a diagnosis: asked NaN = never sent; asked and answered NaN = no answer by the diagnosis' end */
typedef struct {
    uint8_t code, n, data[6];  /* the bytes between the reply's code and its CRC, as sent */
    double asked, answered;    /* G474 s: the request queued, the reply's last bit */
} fw_dread;

/* the last follow fault's diagnosis (fw_boot.c): the console line and the fault text are made from it, and the host gets it whole (FDIAG, fw_app.c) */
typedef struct {
    uint16_t n;                /* diagnoses since boot, this one counted: a gap is one the host never got */
    uint8_t leg, end, hold;    /* fw_dend (DE_NONE: under way, or none since boot), fw_dhold */
    double t, done;            /* G474 s: the fault, the diagnosis' end */
    double cmd, read;          /* crank deg: the command, and the leg's last stored position read (the one the hold uses), as they stood at the fault before any hold */
    double origin;             /* crank deg: 0x35 in the whole turn the leg's angle is in; NaN: not answered */
    fw_dread rd[DG_END - 1];   /* by DG_* - 1 */
} fw_diagrec;

#define FW_FAULT_LEN 192
#define FW_STOP_NOTE_MAX 96 /* the pending-Stop notice fw_status puts before a fault ("stop: F7 not yet on the wire for legs [0, 1, 2, 3, 4, 5] (...); ": 90 bytes at most) */
#define FW_STATUS_FAULT_LEN (FW_FAULT_LEN + FW_STOP_NOTE_MAX) /* a STATUS fault holds the notice and a whole stored fault: the core cuts neither (the wire's FW_MAX_TEXT is the one cut) */
#define FW_DUE_MAX 16
#define FW_CTL_MAX 16 /* control frames (0x92 F3 F7 0x3D...) waiting for a bus that cannot take them now */
#define FW_TXQ_MAX 8 /* frames of a bus whose spans are corrected when the port reports them done (the port's TX FIFO is 3 deep) */
#define FW_ALL_LEGS ((1u << FW_N) - 1) /* the legs as a bit mask */

typedef struct fw_port {
    void *ctx;
    bool (*can_tx)(void *ctx, int bus, const fw_frame *f); /* a frame queued on a bus, now (the port's TX FIFO); false: not queued (the FIFO is full) */
    void (*report)(void *ctx);                             /* the F5 timer ticked: the USB status goes up */
    void (*log)(void *ctx, const char *line);              /* the console: a line of text (fw_log.h); may be NULL */
} fw_port;

typedef struct {
    double ratio[FW_N]; /* gearbox N, per drive */
    int rpm, acc;      /* the F5 speed and acc fields */
    double read_hz;    /* reads per drive */
    int pattern;       /* drive ticks per pattern (FW_PATTERN) */
    int f5n;           /* of them with an F5 (FW_F5N); 0: pattern - 1 for a pattern that is not the default */
    double tim_period, tim_phase; /* the F5 timer on the G474's clock */
    double isr_margin; /* dispatch ISR latency allowance (the plant's step, 0.1 ms) */
    double sign[FW_N]; /* +1 / -1 per leg: mirrored legs (controller-g474 §0; sim: all +1) */
    bool prove;        /* an Enable makes the check stroke (fw_prove.c) before it is on: off only in the C tests whose scripted drives stand still */
    bool drives_switched; /* the drives are fed through the motor supply's switch (the DRG ST-10, board.h BOARD_DRIVES_SWITCHED): the core starts with it off (fw_app_init, #512) */
    uint32_t fw_id;    /* the source hash baked in (lessons E) */
} fw_cfg_t;

typedef struct {
    double asked;      /* t a request went out, unanswered; NaN none (C2) */
    int64_t asks, epoch, since, k_en;
    int misses, rot, boot, rewrites, drive, want, req_kind;
    int64_t req_k, req_ep;
    bool enabled, tripped, suspect, acq_hold, boot_wr;
    uint8_t diag;     /* a follow fault reads the drive's 0x39, 0x35, 0x32, 0x3E, 0x34, 0x90 (DG_*) one after another; what came is kept in fw_t.dg */
    double hold_to;   /* hold_wait: the target the hold sets, taken at the fault from the leg's stored read (its command when that read was already older than FW_READ_FRESH: hold_stale) */
    bool hold_stale;
    double hold_by;   /* hold_wait: the leg's hold F5 waits for its diagnosis until then (FW_DIAG_CAP after the fault), then goes out whatever the drive answered */
    bool hold_wait;   /* the fault's hold of this leg is deferred: it keeps its command until fw_diag_end */
    bool adopted;      /* its drive was enabled at power-up: held where it stands, q relative to that pose, nothing written to it */
    bool up;           /* its drive is powering up (the supply's switch went on: fw_supply): asked 0x3A until its wait is over (fw_up_end), nothing else (fw_boot.c) */
    uint8_t offs;      /* F3 0 sent to it this boot: a drive that powered up enabled is disabled before its boot (FW_UP_OFF_TRIES at most) */
    double up_heard;   /* when it first answered since the switch went on (NaN: not yet): the console's U line */
    double up_en;      /* when it first said enabled since then (NaN: not yet): its power-up ends FW_UP_READY after (fw_boot.c fw_up_end) */
    double up_by;      /* until when it is waited for to answer at all (FW_MPWR_UP_S after the switch): after that its boot asks it, and its first answer starts its wait */
    uint8_t req_code, req_dlc; /* the reply the request out waits for (dlc 0: any length) */
    double quiet, q, qd, t_read, c, target;
    double q_ref;      /* the crank angle the leg had when its drive went silent (fw_q_forget): the next origin picks its whole turn nearest to it; NaN: none, the CONFIG's window */
    double q_pre, t_giveup; /* its q at the first give-up of a run of misses (NaN: none; fw_turn.c), and the last give-up's time */
    bool amb;          /* its last origin was refused as ambiguous (fw_turn_pick): a CONFIG's q_ref replaces its own */
    int16_t amb_tenths; /* with amb: the refusal's offset Δ in tenths of a degree (fw_turn_pick; the HEALTH tail carries it, the fault text prints it) */
    bool en_seen;      /* a 0x3A = 1 was read since its last Enable (the enable check, or the boot's B_ENQ for an adopted drive): a disabled read while held is then a drive that lost its enable, not one not yet enabled */
    bool gave_up;      /* a request to it was given up on and no good read has come since (fw_turn.c restart check) */
    double reply_due;  /* until when the reply to a control frame (F3 F7 0x92 0x3D) may still be on its way; -inf none (fw_reply_hazard) */
    uint8_t reply_code; /* the code of that frame */
    double cmd;        /* the last crank angle a TARGET was admitted at (the slew limiter's base) */
    double prev_q;     /* the last admitted TARGET's requested crank angle (rad, for the acceleration guard: fw_admit.c) */
    double vel;        /* the last admitted TARGET velocity (crank rad/s, for the acceleration guard: fw_admit.c) */
    double fz_t, fz_rlo, fz_rhi, fz_lo, fz_hi, fz_c; /* fz_c: when the F5 travel in the window first exceeded FW_FOLLOW_SPAN (NaN: not yet); the fault needs FW_FOLLOW_WIN after it */
    /* the follow check (fw_reads.c follow_check): since fz_t the reads have spanned fz_rlo..fz_rhi, within FW_FOLLOW_MOVE (motor rad), while the F5s sent spanned fz_lo..fz_hi; NaN fz_t: no window */
    double slot_t, send_at, rw0, rw1, read_slot, read_at, acq_t;
    int slot_k;
    int64_t slot_i;    /* the tick index slot_t was taken at (fw_tick_index), valid while slot_ep == tick.epoch: the next slot is the next index, no division */
    uint32_t slot_ep;
    int64_t skips, gaps, slips;
    int64_t giveups; /* C2 gave up on a read unanswered FW_NO_REPLY: lifetime (misses is the run in a row, cleared by an answer) */
    double heard;      /* when a frame of this drive last arrived (any: a reply, a late one, an unasked one); -inf none (fw_can_rx): the drive heartbeat's evidence (fw_ping.c) */
    double ping_next;  /* the earliest the next heartbeat ping may go; NaN: not scheduled (fw_ping.c) */
    double read_due; /* the time of the next position read (NaN: not started) */
    int flag_pos, flag_alt; /* position reads since the last flag read (FW_FLAG_EVERY); which flag is next (flag_alt toggled, 0/1) */
    double ask_t;    /* when the request whose reply is being taken was asked (set by the reply, read by fw_got_pos) */
    int64_t asks_p;  /* the leg's request count at its last position reply */
    uint32_t ep_p; /* the tick fit's epoch at the last position reply */
    int64_t st_ep, st_unl; /* of the stalls: those with a tick-fit restart inside them; those answered by a drive not locked (a partner's gap or the acquire read) */
    int64_t unl_ticks, on_ticks; /* F5 timer ticks while ON: all, and those with this drive not locked */
    uint8_t raw_p[6]; /* the six payload bytes of the last accepted position reply (fw_reads.c fw_can_rx) */
    int64_t same;     /* the accepted position replies in a row that carried exactly those bytes: a drive that holds its 0x31 answer for a while shows here; the follow fault says it (#341) */
    int64_t old_n[12]; /* timer ticks while ON with the position read older than FW_READ_MAX, by what the leg was: [0] locked [1] carried by a partner [2] neither [3] a request out [4] quiet [5] a control reply due [6] its timer slot came [7] and the request went out; a request of an old position refused: [8] one out [9] a control reply due [10] a control frame waiting [11] the port's FIFO full */
    bool retry; /* its last read was refused by a full FIFO: the timer asks again on its next tick, not its next slot (a slot that always lands on a full FIFO starved leg 5 for 100+ ms) */
    bool st_ok; /* the last position reply came while ON */
    int64_t st_n, st_asks; /* position-read gaps over FW_STALL_READ while ON: how many; the requests asked inside the worst */
    double st_gap, st_wait, st_rt; /* the worst gap, split: the previous reply to the ask of this one (the scheduler's), the ask to its reply (bus, drive) */
    double pv_home, pv_off, pv_way;    /* the check stroke (crank rad): where the Enable found it and it ends, how far from there it starts, its whole way */
    fw_tick tick;
#if FW_ENDLESS
    uint8_t fold;                                    /* the fold under way (fw_fold.c); 0: none */
    double fold_since, fold_target, fold_raw, fold_off; /* since when the target has stood and at what; the last 0x35 and the first pair's 0x35 - 0x31 (motor rad) */
#endif
} fw_leg;

typedef struct {
    int legs[FW_PER_BUS], nlegs;
    double free;                       /* the wire is busy until then (predicted at each send) */
    double span_s[FW_WIRES], span_e[FW_WIRES];
    int span_h, span_len;              /* the ring: span_len spans from span_h, the oldest first */
    int64_t span_n;                    /* spans booked on the bus so far: span k is the k-th, the ring holds spans span_n - span_len .. span_n - 1 */
    int64_t q_seq[FW_TXQ_MAX];         /* our frames queued on the port, oldest first: each one's span number ... */
    double q_dt[FW_TXQ_MAX];           /* ... and its wire time (fw_send.c) */
    int q_h, q_n;
    bool q_lost;                       /* more were queued than q_seq holds: no correction until nothing is queued */
    int held[FW_PER_BUS], nheld;               /* timer frames held for a reply */
    int txq;                           /* frames queued, not yet reported done (fw_tx_done) */
    double quiet_until;                /* bus-off recovery: nothing sent before (fw_buserr.c) */
    uint32_t bus_offs[3];              /* the last bus-off times, in ms */
} fw_bus;

typedef struct { double t; int64_t k; int kind; unsigned mask; double until; } fw_due;

typedef struct fw {
    fw_cfg_t cfg;
    double acq_gap;    /* 0.9 / cfg.read_hz: the least time between two reads of a drive that is not locked (fw_slots.c acquire), divided once */
    fw_port port;
    fw_state state;
    char fault[FW_FAULT_LEN];
    bool has_fault, trip_only, relapse, braked;
    bool stop_settles;                 /* a host Stop taken in a non-trip fault: the fault settles to stopped once every F7 is on the wire (fw_power.c) */
    int en_tries;                      /* F3 1 asked again so far this Enable (fw_steps.c enabled_step) */
    unsigned en_mask;                  /* the legs this Enable enables: all from off, the follow-faulted legs when Enable re-enables them out of a fault (fw_power.c); 0: they are enabled and make the check stroke (fw_prove.c) */
    unsigned unproven;                 /* legs enabled since their last whole check stroke: no Enable is over before they made one */
    unsigned pv_late;                  /* legs whose read was older than FW_READ_FRESH during this check stroke */
    int pv_tries;                      /* legs the check stroke of this Enable enabled again so far */
    double pv_s, pv_at, pv_by;         /* the check stroke: s of it done, the tick it was last at, its time limit */
    unsigned unzeroed;                 /* legs whose F3 1 went out and whose 0x92 has not: their F3 1 shifted the drive's coordinates by the lag it cleared, so no absolute F5 may reach them (target NaN, fw_set_target_all skips them), and no Enable resumes over them (fw_power.c); only the zero (fw_zero_here) or the supply's loss ends it: an F3 0 does not (a drive that refuses it is still shifted) */
    unsigned follow_mask;              /* the legs whose follow fault the standing fault is (fw_fault.c fail), else 0: Enable re-enables them instead of resuming over their stuck lag */
    fw_state clear_to;
    unsigned booted_mask;              /* legs whose boot is done (an origin found, or the drive adopted) */
    unsigned adopted_mask;             /* legs whose drive 0x3A said enabled at power-up: the machine may be moving, the boot ends in fault */
    unsigned reboot_mask;              /* legs whose boot is re-running by itself (POWER reboot, or the supply's switch went on): their boot steps go on while off or in fault, whatever another leg does; each ends with its own origin or its own failure */
    unsigned fresh_mask;               /* legs whose drive the G474's own switch powered and that have not finished a boot since: such a drive can only be in its power-up state (enabled, at rest), so the boot disables it itself (fw_boot.c) */
    bool unpowered;                    /* the supply's switch is off (fw_supply): nothing is asked of any drive or sent to one */
    double up_at;                      /* when the switch went on (the U lines' zero) */
    unsigned qok_mask;                 /* legs whose q is the crank angle (an origin found); an adopted leg's q is relative to its power-up pose */
    bool boot_sent, cal_valid, use_turns;
    uint8_t addr[FW_N], bus_of[FW_N];  /* each leg: its drive's CAN address (1-6) and the bus that address is wired to */
    int turns[FW_N];                   /* each crank's whole 22.5 deg turns off its boot residue (host/cal/calib.py) */
    int picked[FW_N];                  /* the whole turns each leg's last origin took (by continuity, or the window): HEALTH reports them and their CRC */
    uint16_t current_ma[FW_N];         /* each drive's working current, mA (0x83: written at the boot if the drive reads another) */
    uint32_t cfg_crc;                  /* crc32 of the 36 config bytes (6B 6b 6h 6H) the host sent (0: none yet) */
    double abs_zero[FW_N], land[FW_N];
    double usb_t, f5_t, tim_next;
    double last_tag, last_arr;         /* the last admitted TARGET's host tag and arrival (NaN: none since Enable) */
    double accel_dt;                   /* dt of the last admitted velocity sample (s, for the acceleration guard: fw_admit.c) */
    uint8_t accel_n;                   /* admitted TARGETs since Enable/reset/host_quiet (0..2; checked from the 3rd, when accel_n == 2) */
    bool host_quiet;                   /* ON with no TARGET for FW_USB_QUIET: held at the measured pose, no fault; it ends only by the host's MOTION naming it, Release or Stop (fw_cfg.h, fw_admit.c fw_motion) */
#if FW_ENDLESS
    uint32_t range_quiet;              /* the quiet_n of a hold begun at an axis' range end: the board's own, ended by itself once folded */
#endif
    uint32_t quiet_n;                  /* host silences begun: the count a MOTION names to end the one under way (HEALTH quiet) */
    uint32_t usb_held;                 /* TARGETs refused while held after a host silence (SC3, #1199): the old stream, until a MOTION */
    uint16_t quiet_max_ms;             /* the longest host silence seen, ended by the host's return (ms, saturated) */
    uint32_t usb_late, usb_slewed, usb_rejected, usb_accel; /* TARGETs dropped as out of order; cut to the slew limit; refused (a fault); refused for crank acceleration over FW_ACCEL_LIM */
    int64_t tim_k;
    int every, slot0[FW_N], pattern, f5n;
    fw_play play;
    fw_leg leg[FW_N];
    fw_diagrec dg;                     /* one for the machine: a diagnosis starts only out of ON or an Enable's check stroke, for one leg, so no two legs are in one at once */
    fw_bus bus[FW_NB];
    fw_due due[FW_DUE_MAX];
    int ndue;
    int64_t dk;
    fw_frame ctl[FW_CTL_MAX];          /* control frames not on the wire yet (a bus in bus-off recovery, a full TX FIFO): never dropped, sent in order per bus */
    uint8_t ctl_leg[FW_CTL_MAX];
    int nctl;
    char err[256];            /* why the last power() was refused */
    uint32_t f5_deferred, f5_clipped, f5_sent, f5_dropped, stray, bad_crc, bus_fault_n, tx_refused;
    double now;              /* the time of the call in progress */
} fw_t;

typedef struct {
    double t[FW_N], q[FW_N], now, off;
    int state, drive[FW_N];
    bool clearable, has_fault;
    unsigned qok;                      /* bit i: leg i's q and t are valid (STATUS qok) */
    unsigned back;                     /* bit i: leg i has no crank angle (qok 0), no boot of its own under way, the machine is off or in fault, and its drive was heard from within FW_BACK_WINDOW: it is there to be recovered (fw_ping.c) */
    bool pings;                        /* this core runs the drive heartbeat (STATUS flags: the host may rely on `back`) */
    char fault[FW_STATUS_FAULT_LEN];
} fw_status_t;

enum { FW_POWER_ENABLE, FW_POWER_RELEASE, FW_POWER_STOP, FW_POWER_CLEAR, FW_POWER_REBOOT, FW_POWER_INJECT };

/* ---- the port's calls ---- */
void fw_cfg_default(fw_cfg_t *c);
void fw_init(fw_t *f, const fw_cfg_t *c, const fw_port *p, double now);
void fw_set_cal(fw_t *f, const double *abs_zero, const double *land); /* the factory's: abs_zero motor rad, land crank rad */
bool fw_config(fw_t *f, double now, const uint8_t *addr, const int8_t *sign, const int16_t *turns, const uint16_t *current); /* host/link/wire.py (the wire spec) CONFIG; false: refused, f->err says why */
bool fw_config_ref(fw_t *f, double now, const uint8_t *addr, const int8_t *sign, const int16_t *turns, const uint16_t *current, unsigned ref_mask, const float *q_ref);
/* CONFIG with its tail: the legs in ref_mask also get q_ref (crank rad: where the host last saw them at rest). A boot that has not read a leg yet
 * picks that leg's whole turn nearest to it, not from the CONFIG window; a leg that already has its angle, or a q_ref of its own (fw_q_forget), keeps it. */
bool fw_origin(fw_t *f, double now, const int16_t *turns);   /* host/link/wire.py (the wire spec) ORIGIN: the live re-zero of crank turns (fw_config.c); false: refused, f->err says why */
int fw_leg_of(const fw_t *f, int bus, unsigned id); /* the leg whose drive has that address on that bus; -1 none */
uint32_t fw_crc32(const uint8_t *p, size_t n);
bool fw_usb(fw_t *f, double now, const double *q, double tag, bool tagged); /* true: counted in STATUS tgt (fw_admit.c) */
bool fw_motion(fw_t *f, double now, uint32_t epoch); /* the host's MOTION: ends the host-silence hold `epoch` names; false: refused, f->err says why (fw_admit.c) */
bool fw_power(fw_t *f, double now, int action);   /* false: refused, f->err says why (the Python's ValueError) */
void fw_stop_settle(fw_t *f);                    /* a Stop's fault settles to stopped once no F7 waits (fw_power.c) */
void fw_can_rx(fw_t *f, double now, int leg, const uint8_t *d, uint8_t dlc, double t_end);
void fw_tx_done(fw_t *f, int bus, double t_end);  /* the port: a frame left the bus (TX complete) */
void fw_bus_busy(fw_t *f, int bus, double until); /* the port: a drive's frame holds the wire until then */
void fw_run(fw_t *f, double now);                 /* everything due at `now` (the Python's _events) */
void fw_supply(fw_t *f, double now, bool on);     /* the port: the motor supply's switch changed (fw_run.c): off, every drive is unpowered; on, the boot again by the core alone */
int64_t fw_tim_residue(int64_t k, int every); /* k % every for the F5 timer's tick (fw_slots.c): the same value, by a 32-bit divide while k fits */
double fw_next_wake(const fw_t *f);
void fw_quiet_note(fw_t *f, double ms);           /* a host silence of `ms` ended (fw_run.c): the longest kept */
double fw_silence_due(const fw_t *f);              /* when the host silence next changes what the core does (quiet): INFINITY while not ON or already quiet */
void fw_status(const fw_t *f, double now, fw_status_t *s);
void fw_bus_off(fw_t *f, double now, int bus);    /* the port: FDCAN bus-off, recovery started (fw_buserr.c) */
void fw_tx_cancelled(fw_t *f, double now, int bus); /* the port: a stuck TX frame cancelled after 20 ms */
void fw_tx_lost(fw_t *f, double now, int bus, const fw_frame *fr); /* the port: this frame was queued and is gone (bus-off reset, cancelled): F7 goes again, a lost 0x92 is a fault */

/* ---- internal, between the core's files ---- */
int fw_bus_of(const fw_t *f, int leg);
bool fw_tx(fw_t *f, int leg, const fw_frame *fr); /* false: not on the wire (the bus is recovering, or the port's FIFO is full) */
void fw_txq_clear(fw_bus *b);
bool fw_txq_pop(fw_bus *b, int64_t *seq, double *dt); /* the oldest of our queued frames leaves the port: its span's number and wire time; false if none is recorded (fw_send.c) */
void fw_f5(fw_t *f, int leg, double x);
void fw_f5_all(fw_t *f);
void fw_f5_legs(fw_t *f, unsigned legs);          /* the hold F5 of the legs in the mask */
void fw_set_target_all(fw_t *f);                  /* target = N (q - c), the setter: the playout restarts */
void fw_stream(fw_t *f, int leg, double mid);
void fw_reply_tick(fw_t *f, int leg, double start, double tr, bool current); /* start: the reply's first bit (fw_reads.c rx_start) */
void fw_sends(fw_t *f, double t);
bool fw_sending(const fw_t *f); /* the states whose slots send (fw_sends): ON, an unbraked fault or adopted boot, a partial ENABLING */
double fw_send_wake(const fw_t *f);
void fw_expect_reply(fw_t *f, int leg, double tau);
double fw_acquiring(const fw_t *f, int bus);
/* measurement hooks (#939): the HAL_PROF image (hal_prof.c) records each skipped slot and who last moved a bus's `free`; no code in any other build */
#ifdef HAL_PROF
void prof_skip(int bus, int leg, bool f5, double t, double go, double wire, double dead, double send_at, double slot_t);
void prof_free(int bus, unsigned cause); /* cause: an own frame's command byte, or 0x100 + the port's report (4 a drive's frame seen, 5 TX complete, 6 bus-off) */
void prof_send(int leg, double now, unsigned site); /* a leg's send_at was just set at `now`; site: hal_skip.h SKIP_SITE_* */
#define FW_PROBE_SKIP(...) prof_skip(__VA_ARGS__)
#define FW_PROBE_FREE(...) prof_free(__VA_ARGS__)
#define FW_PROBE_SEND(...) prof_send(__VA_ARGS__)
#else
#define FW_PROBE_SKIP(...) ((void)0)
#define FW_PROBE_FREE(...) ((void)0)
#define FW_PROBE_SEND(...) ((void)0)
#endif
void fw_dispatch(fw_t *f, int bus, double t);
void fw_unhold(fw_t *f, int leg);
bool fw_acquiring_by_partner(const fw_t *f, int leg);
int fw_start_k(const fw_t *f, int leg);            /* the place in the pattern a drive starts at (fw_slots.c) */
bool fw_locked(const fw_t *f, int leg);
double fw_send_time(const fw_t *f, int leg);
void fw_read(fw_t *f, unsigned which, int reg); /* reg < 0: by want / rotation */
bool fw_request(fw_t *f, int leg, int kind);
bool fw_request_frame(fw_t *f, int leg, int kind, const fw_frame *fr, uint8_t code, uint8_t dlc);
void fw_expect(fw_t *f, unsigned legs);
bool fw_fresh(fw_t *f, unsigned legs);
void fw_boot_start(fw_t *f);
void fw_boot_retry(fw_t *f, int leg);
void fw_boot_restart(fw_t *f, int leg);            /* POWER reboot of one leg: its boot again, nothing sent to any other (fw_boot.c) */
void fw_drives_silent(fw_t *f, unsigned mask, const char *m); /* the drives of `mask` gave no reply (fw_run.c): fw_q_forget and the fault `m` */
void fw_q_forget(fw_t *f, unsigned mask);          /* the drives of `mask` were silent (may have restarted): their angles are taken away (qok 0), the q before the silence kept as the next origin's reference (fw_turn.c) */
void fw_q_giveup(fw_t *f, int leg, double t);      /* a request to `leg` was given up on (before misses counts it): fw_turn.c */
void fw_q_settle(fw_t *f, double t);               /* lets go of the q_pre of legs well again (fw_turn.c) */
bool fw_restart_seen(fw_t *f, int leg, double q, double t); /* a position read q of `leg` at t says its drive restarted (fw_turn.c): the angle is forgotten, a fault said */
bool fw_turn_pick(fw_t *f, int leg, double res, double *q); /* the origin's whole turn: continuity with q_ref, else the window; false: ambiguous, refused (fw_turn.c) */
uint32_t fw_picked_crc(const fw_t *f);             /* the CONFIG CRC with each leg's picked turns in place of `turns` (fw_config.c) */
void fw_boot_done(fw_t *f, int leg, int kind, const fw_reply *r, double tr);
#if FW_ENDLESS
bool fw_fold_holds(const fw_leg *l);                /* the fold's 0x92 is out: no F5 to this drive (fw_fold.c) */
int fw_fold_rq(const fw_leg *l);                    /* the read the fold asks next; RQ_NONE: the slot's own */
void fw_fold_end(fw_leg *l);                        /* a zero by another hand: nothing left to fold */
void fw_fold_tick(fw_t *f);                         /* every fw_run: an axis at rest and far from its zero starts one */
bool fw_fold_got(fw_t *f, int leg, int kind, int64_t counts, double t); /* a reply the fold takes */
void fw_range_folded(fw_t *f);                      /* the range end's hold ends: nothing is left to fold (fw_admit.c) */
#endif
int fw_diag_rq(const fw_leg *l); /* the request a leg's diagnosis asks next; RQ_NONE: none */
void fw_diag_open(fw_t *f, int leg);                 /* a follow fault of `leg`, now: its record starts, its first register is asked next (fw_boot.c) */
void fw_diag_end(fw_t *f, int leg, fw_dend end);     /* its diagnosis ends: the deferred hold goes out, the line is said */
void fw_diag_end_all(fw_t *f, fw_dend end);
void fw_diag_close(fw_t *f, int leg, fw_dend end, fw_dhold hold); /* its record alone ends: nothing sent, nothing said (fw_supply) */
void fw_fail_defer(fw_t *f, const char *why, int leg); /* fw_fail with leg's hold deferred to its diagnosis (fw_fault.c) */
void fw_got_pos(fw_t *f, int leg, double r, double t);
void fw_got_trip(fw_t *f, int leg, bool tripped);
void fw_got_en(fw_t *f, int leg, bool enabled);
void fw_zero_here(fw_t *f, int leg);
unsigned fw_moving_legs(const fw_t *f, unsigned mask); /* legs in mask whose last speed is above FW_REST_OF (fw_power.c) */
void fw_reenable_legs(fw_t *f, double now, unsigned mask); /* F3 0, F3 1, the zero and the check stroke for the legs in mask, the others holding (fw_power.c) */
bool fw_proving(const fw_t *f);                        /* the check stroke of an Enable is under way (fw_prove.c) */
void fw_prove_start(fw_t *f);
void fw_prove_tick(fw_t *f, double t);
void fw_prove_got(fw_t *f, int leg, double r);
void fw_enable_drives(fw_t *f, double now, unsigned mask); /* F3 1 to the legs in mask, then the enable check (fw_power.c, fw_steps.c enabled_step) */
void fw_at(fw_t *f, double t, int kind, unsigned mask, double until);
void fw_due_run(fw_t *f, const fw_due *d);
void fw_fail(fw_t *f, const char *why, bool trip); /* into fault: every drive held at its measured pose (a leg whose read is old keeps its command), never released */
void fw_say(fw_t *f, const char *why);
void fw_boot_finished(fw_t *f);
void fw_send_ctl(fw_t *f, int leg, int code, bool on); /* F3 on/off or a one-byte command (0x92 0xF7 0x3D): queued if its bus cannot take it now, never dropped (fw_ctl.c) */
void fw_ctl_flush(fw_t *f);                            /* the queued control frames that can go now */
void fw_ctl_cancel_enables(fw_t *f);                   /* a fault: an F3 1 not yet sent is dropped (nothing enables itself after a fault) */
void fw_ctl_drop_f5(fw_t *f, int leg);                 /* the leg's count is not the drive's any more: an F5 still queued for it would turn the drive */
void fw_ctl_push(fw_t *f, int leg, const fw_frame *fr); /* out now if its bus can take it, else queued (in order per bus) */
bool fw_reply_hazard(const fw_t *f, int leg);          /* a frame queued to that drive now would start together with its reply (fw_send.c) */
bool fw_ctl_leg_waiting(const fw_t *f, int leg);       /* a control frame for that drive is still waiting (its F5 must not overtake it) */
unsigned fw_ctl_pending(const fw_t *f, int code);      /* legs with a frame of that first byte still waiting */
unsigned fw_stale_legs(const fw_t *f);                 /* legs whose last position read is older than FW_READ_FRESH or none */
unsigned fw_legs_where(const fw_t *f, int what);       /* what: 0 tripped drives, 1 disabled legs, 2 enabled legs */
void fw_q_range(const fw_t *f, int leg, double *lo, double *hi); /* the crank range a leg's target may take (machine.h FW_Q_*) */
void fw_admit_reset(fw_t *f);                          /* the slew limiter's base: the pose held now (Enable) */
double fw_motor(const fw_t *f, int i, double q);        /* drive i's F5 target for crank angle q: sign N (q - c) */
bool fw_reboot(fw_t *f, double now, int leg);          /* POWER reboot: re-run drive `leg`'s boot (off/fault only, that leg disabled) */
void fw_slots(fw_t *f);
void fw_ping(fw_t *f);                                /* the drive heartbeat: each silent leg asked its version at a low rate (fw_ping.c) */
void fw_ping_given_up(fw_t *f, int leg);              /* a heartbeat ping went unanswered FW_NO_REPLY: not a miss, not a fault */
void fw_up_given_up(fw_t *f, int leg);                /* a powering-up drive's 0x3A went unanswered FW_NO_REPLY: not a miss; past its wait's end the wait is over (fw_boot.c) */
double fw_up_end(const fw_leg *l);                    /* when a powering-up drive's wait ends: FW_UP_READY after it first said enabled, else FW_UP_HEARD after its first answer, else its up_by (fw_boot.c) */
unsigned fw_back(const fw_t *f, double now);          /* the legs that are back (fw_status_t.back) */
void fw_legs_str(char *out, size_t n, unsigned mask); /* "[0, 1]" as Python prints a list of ints */
double fw_amin(const fw_t *f);

#endif
