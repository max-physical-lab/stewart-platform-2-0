SHIP AFTER FIXES

# Hostile review of `fix-1866`

Reviewed: a1e3f081f on c4c22cc7c, against merge base aaae3efcf. Lines are at a1e3f081f.
**RAN** = executed, with the result given. **READ** = code path only.
Two reviewers worked apart: pass A read and proved, pass B planted mistakes. A coordinator then repeated the main results; that is marked "repeated".

**Before the flash**

1. Fix A1: after a CONFIG with other content, the next diagnosis can be lost for good. It is two lines in `fw_config.c`. Both passes found it without knowing of each other.
2. Take patch T4: the branch's new emulator test fails by itself in about 1 run of 11.
3. Build every target image. The firmware workflow builds only after a merge to main, and there was no ARM compiler here, so this branch has never been compiled for the board as far as I can tell.

**Recommended with it:** T1, T2, T3 and T5, which close eight gaps in the tests.

**Points 1 and 2 are done**, on branch `claude/determined-thompson-cxfzuw`: four commits on top of a1e3f081f, for the owner of `fix-1866` to take. It holds the A1 fix, F1, F1b, T1 to T5, and the wording fixes of A2, A3 and A4. A5 is left as it is. Take the tests from that branch, not from this file: F1b as printed below calls a private helper of another test, which `tests/test_private_reach_ratchet.py` refuses; the branch makes the helper public. RAN on 2026-12-24, after the review:

- `tools/lint.sh`: all stages ok. The C tests: 371785 checks, 0 failed; without the fix, 1 failed.
- The 45 G474 scenario, app and DSP tests equal recordings made from the merge base.
- Merged with main f5337802e: 63 of the 64 test files the four commits reach pass. `tests/test_delivery_version.py` fails, and fails the same on main alone in this container (9th digit).
- Not run: the other test files `fix-1866` itself reaches (344 in all, against main), and any build for the board. **Point 3 is still open.**

**What holds:** the claim that matters most for safety. What the board does with the leg and on the buses during a fault is unchanged, bit for bit, in every scenario generated.

UTC, 2026-12-24: start 12:07:38, environment ready 12:12:42, end 13:40:42.

---

# Pass A: reading and proving

| # | Severity | Finding | Proof |
|---|---|---|---|
| A1 | **fix before the flash** | A CONFIG with other content makes the next diagnosis unsendable | RAN, repeated |
| A2 | minor | 0x39 and 0x32 have the opposite sign on mirrored legs, labelled "crank deg" | RAN |
| A3 | minor | `held` means the hold was ordered, not that it was on the bus | RAN |
| A4 | minor | `never_sent` and `timed_out` each cover two different things | READ, repeated |
| A5 | minor | New daemon event, same PROTOCOL number | READ, repeated |
| A6 | minor | Small losses and duplicates of the row | READ, part RAN |

## A1. A CONFIG between two faults hides the second diagnosis

`firmware/g474/core/fw_config.c:91`, `firmware/g474/core/fw_app.c:52`

**Scenario.** A leg stops following. Release. The host sends a CONFIG with other content, for example another working current. A leg stops following again. The board diagnoses it and never sends the record, however long the fault stands. There is no `follow_diag` row, which is the loss #1866 is about.

**Code path**

1. A CONFIG whose content differs, taken in OFF or BOOTING, calls `fw_init` (`fw_config.c:91`). That clears the whole `fw_t`, so `dg.n` is 0 again. `bus_fault_n` and others are saved around the call; `dg` is not.
2. `fw_app.diag_sent` is outside `fw_t` and keeps its value, say 1.
3. The next fault gets `n = 0 + 1 = 1` (`fw_boot.c:289`).
4. `diag_up` sees `d->n == a->diag_sent`, and `diag_stands` went false when the first fault was left. It returns every time (`fw_app.c:52`).

It is certain when one diagnosis was sent before the CONFIG. In general it hits the diagnosis whose new number equals the last one sent. A record closed but not yet sent (up to 100 ms) is also wiped by the CONFIG.

**Who sends such a CONFIG.** `calrun.current`: each step of a current trial and its end (`host/calrun/calcurrent.py:57`), so also a person who raises the current because a leg stopped following. `set_calib` with other turns does the same. A CONFIG with the same content does not.

**Proof (RAN)**

- C, real `fw_app` with scripted drives: 0 FDIAG frames in 3.5 s of standing fault, against 5 without the CONFIG.
- C regression test F1 (below): `ut_diag_record.c:199: CHECK(healths(1) == 1) failed` on the branch; passes with the fix. Repeated, also with a third test written separately.
- Emulated machine, hub to link log, test F1b (below): two faults, one row. On the branch `1 failed, 1 passed`; with the fix `2 passed`. Repeated.
- Random scenarios, 4500 seeds, a port that takes everything: 6 of 3659 records never sent; with the fix 0.

**Smallest fix**

```diff
diff --git a/firmware/g474/core/fw_config.c b/firmware/g474/core/fw_config.c
index 332275b..a55b597 100644
--- a/firmware/g474/core/fw_config.c
+++ b/firmware/g474/core/fw_config.c
@@ -66,6 +66,7 @@ bool fw_config(fw_t *f, double now, const uint8_t *addr, const int8_t *sign, con
         fw_port p = f->port;
         fw_bus saved[FW_NB];
         uint32_t offs = f->bus_fault_n;
+        fw_diagrec dg = f->dg; /* the last diagnosis and its number since boot are the board's, not the wiring's: fw_app.c tells a new one by its number */
         bool unpowered = f->unpowered;
         unsigned fresh = 0; /* by the new leg numbers: what is waited out is a physical drive (its address), and a CONFIG may give its address to another leg */
         double up_at = f->up_at, heard[FW_N], en[FW_N], by[FW_N], ref[FW_N];
@@ -94,6 +95,7 @@ bool fw_config(fw_t *f, double now, const uint8_t *addr, const int8_t *sign, con
             f->bus[k].quiet_until = saved[k].quiet_until;
         }
         f->bus_fault_n = offs;
+        f->dg = dg;
         f->unpowered = unpowered; /* what the supply's switch said is the switch's, not the wiring's (fw_supply): the drives it powered are fresh still */
         f->fresh_mask = f->reboot_mask = fresh;
         f->up_at = up_at;
```

It keeps the whole record, not only `n`, so a record waiting for the port survives too. With the fix, F1 and T2 applied: 371785 checks, 0 failed, also under the address and undefined-behaviour sanitizers. The fixed core still sends the same CAN frames at the same times as the merge base (600 seeds). It costs 192 bytes of stack in `fw_config`.

## A2. 0x39 and 0x32 are in the drive's direction

`host/link/linkwatch.py:69-70`; the console line and fault text (`fw_boot.c:348`) did the same before the branch.

`command_deg`, `read_deg` and 0x35 have the leg's `sign` applied. 0x39 and 0x32 do not. The same lag, on a leg wired each way (RAN):

```
sign +1:  0x39 error -8.11 deg, command 8.12 deg, read 0.00
sign -1:  0x39 error  8.11 deg, command 8.12 deg, read 0.00
```

On a mirrored leg, a drive that lags reads as one that is ahead, in the field that decides whether the drive took the commands. `raw` is right, so nothing is lost. The fix is on the host and needs no flash. Smallest: name the unit `crank deg, drive direction` and update the expected unit in `tests/test_linkwatch.py`.

## A3. `held` is the order, not the wire

`firmware/g474/core/fw_boot.c:414`. The code is set right after `fw_f5_legs`, which reports nothing back. In 5000 seeds, 3136 records said held. The F5 followed in all but 4, where the machine left the fault first; 69 came later than 2 ms, the latest after 53 ms, during bus-off recovery (RAN). The behaviour is the merge base's. One sentence in the FDIAG paragraph of `docs/hardware/controller-g474.md` is enough: `done_ms` is not the time the leg was held.

## A4. Two states with two meanings each

`host/link/linkwatch.py:84-91` (READ)

- `never_sent`: the register's turn never came, or every try was refused by a full transmit queue or a bus-off (`fw_reads.c`, `fw_request_frame` puts `asked` back to NaN).
- `timed_out`: the drive was silent, or its answer came damaged or with another length (`fw_reads.c`, `fw_can_rx` drops it and counts `bad_crc`).

HEALTH's `tx_refused` and `bad_crc` around the fault tell them apart. A sentence in the docstring is enough.

## A5. A new daemon event without a new PROTOCOL number

`rtcore/crates/sp2-daemon/src/protocol.rs`, `host/rtclient/protocol.py`: still `sp2.rt/14`. Version 8 was raised for exactly such an addition (`board_state`). Without it:

- old host, new daemon: one `rt_event_unknown` line a second while the fault stands (`host/rtclient/machine.py:1278`);
- new host, old daemon: no row, and nothing says why.

Neither breaks control. Raising it would refuse the mixed pair at the ping. This is the owner's choice; no patch proposed.

## A6. Smaller ones

- An FDIAG that entered the USB ring counts as sent, whether or not a host read it. If the fault is left within about a second while the hub or daemon is away, there is no row (READ).
- A hub restarted while the fault stands logs the same diagnosis again, in its new log file (RAN). Count by `(n, fault_s)` when adding files up.
- An old daemon cannot take an FDIAG out of a `LOG!` dump made during a standing fault; its bytes stay in that text (READ).
- If one USB transfer takes 1 ms or more, the FDIAG costs about one STATUS a second during a fault: 59 of 48000 in a model of `usb_cdc.c`. At 0.5 ms or less, none (RAN on the model, not on USB).

## Would the record have explained the leg?

Partly. It shows whether the drive's own reference moved (0x39), whether it tripped (0x3E), whether the shaft moved (0x35 against `read_deg`), whether it turns (0x32), and the port bits (0x34).

For the 12-22 event, the comments in #1866 leave two causes open: an output stage without torque, or a jam. **None of the six registers clearly separates those two.** The record would add 0x32, 0x34 and 0x90 to what is known, not the answer.

Still not answerable from the row:

1. **What the other registers said, when one is silent.** There is one request at a time and no retry within the 80 ms cap. One lost 0x39 answer uses all of it, and the other five are `never_sent`. A single lost frame and a drive deaf to that register look alike. The order and cap are the merge base's.
2. **Motor current and supply voltage.** Not read.
3. **What the leg did after the hold.** No register is read again.
4. **Which F5 frames were on the wire.** `command_deg` is the target in force, not the last F5 sent or its time.
5. **How old `read_deg` is.** It is the read before the one that raised the fault, normally one read period old. Only `read_too_old` says it was over 100 ms.
6. **The state of the bus** (error counters, bus-off). A fault of this kind starts only on a position answer from that same leg, so the drive was heard at that moment; what followed is in the HEALTH rows.
7. **When 0x3A last said enabled.** The board reads it in turn, and a lost enable becomes its own fault, but the row does not say when.
8. **The follow window's own numbers** (span of the reads, how long, travel of the target). They are in the fault text only.
9. **What 0x90 means.** Its layout is not documented, so only its bytes are kept.

These are limits, not defects of the branch.

## Checked and found sound

- **The leg and the buses (RAN, repeated).** Old and new core driven through the same random faults, deaf drives, second faults, power commands, supply switches and bus-offs. Every CAN frame with its exact time, refusal, console line, other USB frame, leg target and fault text was compared.
  - 7500 seeds: identical, 43 million CAN frames, 7,926 diagnoses closed in every one of the five ways.
  - Repeated on 1,900 new seeds, 400 with pass A's driver and 1,500 with one rebuilt from its source: identical, 11 million frames.
  - The driver does see small changes: swapped registers, a cap 30 µs late, a diagnosis left open.
- **Races (READ in `src/`, RAN on frames).** Every interrupt that touches the core runs at one priority (`HAL_PRIO_CORE`), and nothing outside the core touches the record. It is written and sent at that one priority, so it cannot be torn. 0 wrong frames in 4500 seeds.
- **Several faults.** Only one leg can be in diagnosis: it opens only from ON, and a second fault closes it. Six legs at once give one record. A new one cannot overwrite an unsent one if the port takes it: Enable plus the follow window is longer than the 100 ms to the next HEALTH. `n` wrapping past 65535 is a new row.
- **The wire (RAN).** 183 bytes with six registers; the buffer is 340, the largest frame 512. STATUS, HEALTH and FDIAG in one tick are at most 754 of the ring's 2047 bytes. Every truncation gives one bad frame and the next one decodes. 20,000 damaged frames never decoded as an FDIAG. Unknown legs are refused, unknown end and hold codes kept as numbers.
- **Old and new together.** The merge base's Python and Rust decoders count one bad frame and read its neighbours (RAN). Every use of that count only reports it; link loss is judged by STATUS silence (READ, repeated).
- **The host (RAN).** One row for five resends, also across a daemon reconnect. A rebooted board gives a new row. A malformed event gives an error row, not a crash.
- **Memory.** The last ARM build on main has the merge base's firmware sources (same tree hashes) and uses 92,768 of 131,072 bytes of RAM; its fullest image uses 123,572 (READ from that build's log). The core's code runs from RAM. The branch adds about 1.1 KB of code and frees 96 bytes of data: clang estimate, not the real compiler. It should fit every image.
- **Stack (clang estimate).** The deepest changed function grows by 16 bytes; the new encoder's frame is 600 bytes, near those of STATUS and HEALTH, and not nested with them.
- **c4c22cc7c is a pure move (READ, compared).** The docs match the code, except "diagnoses since boot" until A1 is fixed.
- **Lint (RAN).** `tools/lint.sh` against the merge base: 19 stages ok, including the weakened-test gate.

---

# Pass B: testing the tests

**59 mutants: 48 killed, 3 equivalent, 8 survived.** Each of the 8 has a test below that passes on the branch and fails on the mutant. All RAN on the host build.

Repeated by the coordinator: P02, P08-P11, C07, C22-C24, R01 and R13, with the same results.

## Findings about the tests

- **B1. The new emulator test is flaky** (`tests/test_follow_diag_record.py:89`). It wants the hung drive's 0x32 speed to be exactly `0000`; the emulated drive sometimes answers 1 rpm. 2 of 27 unmutated runs failed, and 1 of 6 when repeated, all on this line. T4 accepts up to 2 rpm. It changes an assertion, so its commit needs the `Test-changed:` trailer.
- **B2. Five mutants were caught only by that flaky test:** C07, C20, C31, R01 and P03. T2, T3 and T5 catch them without the emulator.
- **B3. No existing test covers A1.**

## Control run, unmutated

| Test | Result |
|---|---|
| C `fwtest` | 371757 checks, 0 failed |
| C `make test` (sanitizers, probe) | 0 failed |
| `test_follow_diag_record.py` | 1 passed (flaky, B1) |
| `test_linkwatch.py` | 18 passed |
| `test_wire.py` | 13 passed |
| `test_wire_golden_frames.py` | 54 passed |
| `test_g474c_wire.py` | 62 passed |
| `test_shadow_events.py` | 3 passed |
| sp2-core `wire_golden` | 6 passed |
| sp2-core, all suites | all passed |
| sp2-daemon lib / main | 196 / 5 passed |
| sp2-daemon `daemon_e2e` | 32 passed, 1 failed (below) |

31 more existing test files that reach the changed code were run and passed.

Failing without any mutation, and never counted as a kill:

| Test | Reason | On the merge base |
|---|---|---|
| `test_g474c_scenarios` (17), `test_g474c_app` (2) | no golden for this platform | the same 19 fail |
| `test_session_rec` (3) | built file `delivery.json` is stale here | the same 3 fail |
| `test_idlepark` (1) | timed out | the same one fails |
| `daemon_e2e` raw-log write failure (1) | appears to fail because the session runs as root | not run |

## Mutants

Each was applied alone to a clean copy, rebuilt, tested and reverted. The hash of the library or daemon the emulator loaded was recorded, so the mutant was really in what ran. A `ut_*.c` line is the failing CHECK in `firmware/g474/test/`; Python tests are in `tests/`.

| # | Language | File:line | Change | Caught by |
|---|---|---|---|---|
| C01 | C | firmware/g474/core/fw_boot.c:290 | record not cleared between diagnoses: `- memset(d, 0, sizeof *d);` (removed) | ut_diag_record.c:109 |
| C02 | C | firmware/g474/core/fw_app.c:50 | resend not stopped after the fault is left: `- if (!faulted) a->diag_stands = false;` (removed) | ut_diag_record.c:171 |
| C03 | C | firmware/g474/core/fw_app.c:56 | resend never happens: `- a->diag_stands = faulted;` (removed) | ut_diag_record.c:167, :169 |
| C04 | C | firmware/g474/core/fw_boot.c:311 | register bytes swapped (stored little-endian): `- memcpy(x->data, r->body, x->n);` `+ for (int k = 0; k < x->n; k++) x->data[k] = r->body[x->n - 1 - k];` | ut_follow_diag.c:123, :125, :126 |
| C05 | C | firmware/g474/core/fw_boot.c:281 | one register's bytes under another register's code (0x32/0x3E): `- static const uint8_t DG_CODE[DG_END] = {0, 0x39, 0x35, 0x32, 0x3E, 0x34, 0x90};` `+ static const uint8_t DG_CODE[DG_END] = {0, 0x39, 0x35, 0x3E, 0x32, 0x34, 0x90};` | ut_follow_diag.c:142; ut_diag_record.c:58 |
| C06 | C | firmware/g474/core/fw_boot.c:392 | a register still out at the end recorded as answered: `- if (fw_diag_rq(l) != RQ_NONE && !isnan(l->asked) && l->req_kind == fw_diag_rq(l)) d->rd[l->diag - 1].asked = l->asked;` `+ if (fw_diag_rq(l) != RQ_NONE && !isnan(l->asked) && l->req_kind == fw_diag_rq(l)) d->rd[l->diag - 1].asked = l->asked, d->rd[l->diag - 1].answered = f->now;` | ut_follow_diag.c:142, :155; ut_diag_record.c:76 |
| C07 | C | firmware/g474/core/fw_boot.c:307 | asked and answered exchanged in the record: `- x->asked = l->ask_t; ; x->answered = tr;` `+ x->asked = tr; ; x->answered = l->ask_t;` | **emulator run only**: test_follow_diag_record.py (T2 now also) |
| C08 | C | firmware/g474/core/fw_wire.c:262 | asked and answered exchanged in the frame: the two `p = i64(p, us(...))` lines for `asked` and `answered` in the other order | ut_wire.c:196 |
| C09 | C | firmware/g474/core/fw_boot.c:292 | wrong leg (counted from 1): `- d->leg = (uint8_t)i;` `+ d->leg = (uint8_t)(i + 1);` | ut_follow_diag.c:121, :125 (then fwtest crashes, rc -11) |
| C10 | C | firmware/g474/core/fw_app.c:51 | frame sent before the diagnosis ended: `- if (d->end == DE_NONE) return;` `+ if (d->n == 0) return;` | ut_diag_record.c:153, :159 |
| C11 | C | firmware/g474/core/fw_boot.c:309 | length off by one (the CRC counted as data): `- x->n = r->dlc >= 2 ? (uint8_t)(r->dlc - 2) : 0;` `+ x->n = r->dlc >= 2 ? (uint8_t)(r->dlc - 1) : 0;` | ut_diag_record.c:58 |
| C12 | C | firmware/g474/core/fw_app.c:54 | diag_sent updated although the port refused: `a->diag_sent = d->n;` moved before the `usb_write` check | ut_diag_record.c:159 |
| C13 | C | firmware/g474/core/fw_boot.c:289 | count n not advanced after the first diagnosis: `- uint16_t n = (uint16_t)(d->n + 1);` `+ uint16_t n = d->n ? d->n : 1;` | ut_diag_record.c:109 |
| C14 | C | firmware/g474/core/fw_wire.c:253 | done and t exchanged in the frame: the two `p = i64(p, us(...))` lines for `t` and `done` in the other order | ut_wire.c:196 |
| C15 | C | firmware/g474/core/fw_boot.c:408 | hold code wrong for a leg the end did not hold: `- fw_dhold hold = DH_NOT_HELD;` `+ fw_dhold hold = DH_HELD;` | SURVIVED: equivalent |
| C16 | C | firmware/g474/core/fw_core.h:19 | end codes renumbered in the header both sides read: `- typedef enum { DE_NONE, DE_COMPLETE, DE_CAP, DE_SECOND_FAULT, DE_POWER_COMMAND, DE_SUPPLY_OFF } fw_dend;` `+ typedef enum { DE_NONE, DE_CAP, DE_COMPLETE, DE_SECOND_FAULT, DE_POWER_COMMAND, DE_SUPPLY_OFF } fw_dend;` | ut_wire.c:196 |
| C17 | C | firmware/g474/core/fw_boot.c:413 | hold not sent at the end of the diagnosis: `- fw_f5_legs(f, 1u << i);` (removed) | ut_follow_diag.c:118, :119 |
| C18 | C | firmware/g474/core/fw_boot.c:310 | data length not clamped: `- if (x->n > sizeof x->data) x->n = sizeof x->data;` (removed) | SURVIVED: equivalent |
| C19 | C | firmware/g474/core/fw_run.c:109 | supply-off path does not close the record: `- if (l->diag \|\| l->hold_wait) fw_diag_close(f, i, DE_SUPPLY_OFF, DH_NOT_HELD);` `+ l->diag = 0; ; l->hold_wait = false;` | ut_diag_record.c:91, :92 |
| C20 | C | firmware/g474/core/fw_boot.c:316 | 0x35 angle in the wrong whole turn (nearest instead of the one q is in): `- f->dg.origin = (pymod(sg * (a - f->abs_zero[i]), FW_TWO_PI) / N + turn * floor(l->q / turn)) * (180.0 / M_PI);` `+ f->dg.origin = (pymod(sg * (a - f->abs_zero[i]), FW_TWO_PI) / N + turn * round(l->q / turn)) * (180.0 / M_PI);` | **emulator run only**: test_follow_diag_record.py (T2 now also) |
| C21 | C | firmware/g474/core/fw_boot.c:299 | a register never sent has asked = 0 instead of NaN: `- d->rd[s - 1].asked = d->rd[s - 1].answered = NAN;` `+ d->rd[s - 1].answered = NAN;` | ut_diag_record.c:77, :92 |
| C22 | C | firmware/g474/core/fw_boot.c:392 | a position read still out at the end taken for the register's request: `- if (fw_diag_rq(l) != RQ_NONE && !isnan(l->asked) && l->req_kind == fw_diag_rq(l)) d->rd[l->diag - 1].asked = l->asked;` `+ if (fw_diag_rq(l) != RQ_NONE && !isnan(l->asked)) d->rd[l->diag - 1].asked = l->asked;` | SURVIVED: new test T2 |
| C23 | C | firmware/g474/core/fw_boot.c:295 | command angle without the leg's sign: `- d->cmd = (f->cfg.sign[i] * l->target / f->cfg.ratio + l->c) * (180.0 / M_PI);` `+ d->cmd = (l->target / f->cfg.ratio + l->c) * (180.0 / M_PI);` | SURVIVED: new test T2 |
| C24 | C | firmware/g474/core/fw_app.h:60 | resend each 10 s instead of each second: `- #define FW_DIAG_AGAIN 10` `+ #define FW_DIAG_AGAIN 100` | SURVIVED: new test T2 |
| C25 | C | firmware/g474/core/fw_app.c:49 | a Stop ends the resend: `- bool faulted = a->core.state == FW_FAULT \|\| a->core.state == FW_STOPPED;` `+ bool faulted = a->core.state == FW_FAULT;` | ut_diag_record.c:169 |
| C26 | C | firmware/g474/core/fw_boot.c:395 | the diagnosis' end time never set: `- d->done = f->now;` (removed) | ut_diag_record.c:54, :59, :73 |
| C27 | C | firmware/g474/core/fw_steps.c:172 | a diagnosis cut at the cap said to be complete: `- if ((d->mask >> i & 1) && f->leg[i].hold_wait && f->now >= f->leg[i].hold_by) fw_diag_end(f, i, DE_CAP);` `+ if ((d->mask >> i & 1) && f->leg[i].hold_wait && f->now >= f->leg[i].hold_by) fw_diag_end(f, i, DE_COMPLETE);` | ut_follow_diag.c:142, :155; ut_diag_record.c:73 |
| C28 | C | firmware/g474/core/fw_boot.c:394 | hold code taken from the flag that is cleared before: `- d->hold = (uint8_t)hold;` `+ d->hold = (uint8_t)(l->hold_wait ? DH_HELD : hold);` | ut_diag_record.c:91 |
| C29 | C | firmware/g474/core/fw_app.c:96 | looked at every STATUS tick instead of every HEALTH: `diag_up(a, out);` moved out of the HEALTH block | ut_diag_record.c:166, :167, :169 |
| C30 | C | firmware/g474/core/fw_boot.c:316 | 0x35 angle without the leg's sign: `- f->dg.origin = (pymod(sg * (a - f->abs_zero[i]), FW_TWO_PI) / N + turn * floor(l->q / turn)) * (180.0 / M_PI);` `+ f->dg.origin = (pymod(a - f->abs_zero[i], FW_TWO_PI) / N + turn * floor(l->q / turn)) * (180.0 / M_PI);` | ut_turnpick.c:117 |
| C31 | C | firmware/g474/core/fw_boot.c:296 | read angle left in radians: `- d->read = l->q * (180.0 / M_PI);` `+ d->read = l->q;` | **emulator run only**: test_follow_diag_record.py (T2 now also) |
| R01 | Rust | rtcore/crates/sp2-daemon/src/serial_handshake.rs:244 | the daemon's match arm for the frame missing (falls into `_ => {}`): `- WireMsg::FollowDiag(d) => { ; let _ = ch ; .event_tx ; .push(IpcEvent::FollowDiag(Box::new((&*d).into()))); ; }` (removed) | **emulator run only**: test_follow_diag_record.py (T3 now also) |
| R02 | Rust | rtcore/crates/sp2-daemon/src/protocol/events.rs:168 | asked and answered exchanged in the event: `- asked: some(r.asked), ; answered: some(r.answered),` `+ asked: some(r.answered), ; answered: some(r.asked),` | sp2-daemon lib a_follow_diag_event_carries_every_register_and_null_for_what_never_happened |
| R03 | Rust | rtcore/crates/sp2-core/src/wire/diag.rs:63 | asked and answered exchanged in the decoder: the two `read_i64` lines for `asked` and `answered` in the other order | sp2-core wire_golden golden_frames_byte_for_byte |
| R04 | Rust | rtcore/crates/sp2-daemon/src/protocol/events.rs:170 | bytes in hex without the leading zero: `- data: r.data.iter().map(\|b\| format!("{b:02x}")).collect(),` `+ data: r.data.iter().map(\|b\| format!("{b:x}")).collect(),` | sp2-daemon lib a_follow_diag_event_carries_every_register_and_null_for_what_never_happened |
| R05 | Rust | rtcore/crates/sp2-daemon/src/serial_io.rs:656 | an unknown or bad frame breaks the connected link: `- for msg in feed_counted(dec, &buf[..n], &ch.stats, &mut counted) {` `+ let bad_before = dec.bad; ; let msgs = feed_counted(dec, &buf[..n], &ch.stats, &mut counted); ; if dec.bad > bad_before { ; let why = format!("bad frame: {}", dec.last_error); ; fail_pending(&mut st.pending, &mut ch.event_tx, &why); ; return Ended::Lost(why); ; } ; for msg in msgs {` | existing test only, not one of the branch's: test_rtclient_link_counts.py::test_the_daemon_counts_what_the_board_sent_and_saw_and_the_close_writes_them (T3 now also) |
| R06 | Rust | rtcore/crates/sp2-core/src/wire/mod.rs:59 | a bad frame throws away the rest of the read: `+ self.buf.clear(); ; break;` | sp2-core a_frame_type_this_host_does_not_know_costs_that_frame_alone |
| R07 | Rust | rtcore/crates/sp2-core/src/wire/diag.rs:50 | end and hold exchanged in the decoder: `- let (leg, end, hold) = (p[at], p[at + 1], p[at + 2]);` `+ let (leg, hold, end) = (p[at], p[at + 1], p[at + 2]);` | sp2-core wire_golden golden_frames_byte_for_byte |
| R08 | Rust | rtcore/crates/sp2-core/src/wire/diag.rs:52 | leg bound off by one: `- if usize::from(leg) >= LEGS {` `+ if usize::from(leg) > LEGS {` | sp2-core a_follow_diagnosis_that_cannot_be_is_dropped |
| R09 | Rust | rtcore/crates/sp2-core/src/wire/diag.rs:66 | a length over 6 clamped instead of refused: `- let data = r[at + 1..].get(..len).ok_or_else(\|\| { ; WireError::new(format!("follow diagnosis: {len} bytes of a register")) ; })?;` `+ let data = &r[at + 1..][..len.min(DATA)];` | sp2-core a_follow_diagnosis_that_cannot_be_is_dropped |
| R10 | Rust | rtcore/crates/sp2-daemon/src/protocol/events.rs:152 | a NaN passed as a number in the event: `- let some = \|v: f64\| v.is_finite().then_some(v);` `+ let some = \|v: f64\| Some(v);` | SURVIVED: equivalent |
| R11 | Rust | rtcore/crates/sp2-core/src/wire/diag.rs:42 | a frame longer than its count accepted: `- if p.len() < HEAD \|\| p.len() != HEAD + READ * usize::from(p[HEAD - 1]) {` `+ if p.len() < HEAD \|\| p.len() < HEAD + READ * usize::from(p[HEAD - 1]) {` | sp2-core a_follow_diagnosis_that_cannot_be_is_dropped |
| R12 | Rust | rtcore/crates/sp2-daemon/src/protocol/events.rs:160 | command and read exchanged in the event: `- command: some(d.command), ; read: some(d.read),` `+ command: some(d.read), ; read: some(d.command),` | sp2-daemon lib a_follow_diag_event_carries_every_register_and_null_for_what_never_happened |
| R13 | Rust | rtcore/crates/sp2-daemon/src/serial_handshake/probe.rs:127 | an unknown or bad frame fails the handshake: `- for msg in dec.feed(&buf[..n]) {` `+ let bad_before = dec.bad; ; let msgs = dec.feed(&buf[..n]); ; if dec.bad > bad_before { ; return Err(format!("bad frame: {}", dec.last_error)); ; } ; for msg in msgs {` | SURVIVED: new test T3 |
| P01 | Python | host/link/linkwatch.py:197 | duplicate rows on a resend (the last one never remembered): `- self.last_diag = (m.n, m.t)` (removed) | test_linkwatch.py::test_the_same_diagnosis_sent_again_is_one_row_and_the_next_one_is_another |
| P02 | Python | host/link/linkwatch.py:195 | dedupe on n alone: `- if (m.n, m.t) != self.last_diag:` `+ if self.last_diag is None or m.n != self.last_diag[0]:` | test_linkwatch.py::test_the_same_diagnosis_sent_again_is_one_row_and_the_next_one_is_another |
| P03 | Python | host/rtclient/machine.py:1050 | the event not routed: `- "follow_diag": self._health.on_diag,` (removed) | **emulator run only**: test_follow_diag_record.py (T5 now also) |
| P04 | Python | host/link/linkwatch.py:87 | a timeout logged as an answer: `- if math.isfinite(r.answered): ; return "answered"` `+ if math.isfinite(r.answered) or _name(DIAG_ENDS, m.end) == "cap": ; return "answered"` | test_linkwatch.py::test_a_follow_diagnosis_is_a_row_with_every_register_its_status_and_its_times |
| P05 | Python | host/link/linkwatch.py:99 | asked and answered exchanged in the row: `- "asked_ms": _finite(r.asked - m.t, 1e3), ; "answered_ms": _finite(r.answered - m.t, 1e3),` `+ "asked_ms": _finite(r.answered - m.t, 1e3), ; "answered_ms": _finite(r.asked - m.t, 1e3),` | test_linkwatch.py::test_a_follow_diagnosis_is_a_row_with_every_register_its_status_and_its_times |
| P06 | Python | host/link/linkwatch.py:108 | bytes read little-endian: `- count = int.from_bytes(r.data, "big", signed=signed) if status == "answered" else math.nan` `+ count = int.from_bytes(r.data, "little", signed=signed) if status == "answered" else math.nan` | test_linkwatch.py::test_a_follow_diagnosis_is_a_row_with_every_register_its_status_and_its_times |
| P07 | Python | host/base/linkvocab.py:61 | end code names shifted by one: `- DIAG_ENDS = tuple(n for n, _ in enum("fw_core.h", "DE_NONE", "DE_"))  # FollowDiag.end: the code is the index` `+ DIAG_ENDS = tuple(n for n, _ in enum("fw_core.h", "DE_NONE", "DE_"))[1:]  # FollowDiag.end: the code is the index` | test_linkwatch.py::test_a_follow_diagnosis_is_a_row_with_every_register_its_status_and_its_times |
| P08 | Python | host/link/linkwatch.py:81 | the first code a newer board adds raises instead of being named: `- return names[code] if code < len(names) else f"code {code}"` `+ return names[code] if code <= len(names) else f"code {code}"` | SURVIVED: new test T1 |
| P09 | Python | host/link/linkwatch.py:119 | the fault's time rounded to 1 ms: `- "fault_s": _finite(m.t, digits=6),` `+ "fault_s": _finite(m.t),` | SURVIVED: new test T1 |
| P10 | Python | host/link/linkwatch.py:171 | a reconnect forgets the logged diagnosis: a second row: `- self.last = self.last_key = None` `+ self.last = self.last_key = self.last_diag = None` | SURVIVED: new test T1 |
| P11 | Python | host/link/linkwatch.py:196 | remembered as logged before it is logged: `self.last_diag = ...` moved before `self.log.add(...)` | SURVIVED: new test T1 |
| P12 | Python | host/link/linkwatch.py:70 | speed read unsigned: `- 0x32: ("motor rpm", 1, True),` `+ 0x32: ("motor rpm", 1, False),` | test_linkwatch.py::test_a_speed_is_signed_and_a_status_byte_is_not |
| P13 | Python | host/link/wirediag.py:46 | the padding taken as data in the Python codec: `- reads.append(DiagRead(code, from_us(asked), from_us(answered), data[:k]))` `+ reads.append(DiagRead(code, from_us(asked), from_us(answered), data))` | test_wire_golden_frames.py [followdiag] |
| P14 | Python | host/link/linkwatch.py:120 | the end on the board's clock, not from the fault: `- "done_ms": _finite(m.done - m.t, 1e3),` `+ "done_ms": _finite(m.done, 1e3),` | test_linkwatch.py::test_a_follow_diagnosis_is_a_row_with_every_register_its_status_and_its_times |
| P15 | Python | host/link/wirediag.py:40 | a frame longer than its count accepted (Python codec): `- if leg >= N or len(body) != count * _READ.size:` `+ if leg >= N or len(body) < count * _READ.size:` | test_wire.py::test_a_follow_diagnosis_with_a_leg_a_length_or_a_count_that_cannot_be_is_dropped |

### Equivalent, with the reason

- **C15:** `fw_diag_end` is reached only while the hold still waits, in FAULT and not braked, and there the start value is always overwritten (READ). A trap on the opposite condition was never hit (RAN).
- **C18:** `can42d_parse` refuses a reply of more than 8 bytes, so at most 6 data bytes arrive, the size of the array (READ). A trap was never hit (RAN).
- **R10:** the event leaves only as JSON, where a NaN is written as `null`, like a `None`. The event test passes on the mutant (RAN).

### Survivors, with a new test

| Mutant | What goes unnoticed today | Test | On the branch | On the mutant |
|---|---|---|---|---|
| C22 | a position read still out at the fault is taken for the register's request | T2 | 371776 checks, 0 failed | `ut_diag_record.c:127` fails |
| C23 | the command angle has the wrong sign on a mirrored leg | T2 | same run | `:137` fails |
| C24 | the resend comes every 10 s, not every second | T2 | same run | `:207` fails |
| R13 | a frame the daemon does not know fails the handshake, so a newer board never connects | T3 | 2 passed | `the link never came up` |
| P08 | the first end or hold code a newer board adds raises | T1 | 22 passed | 1 failed |
| P09 | the fault's time in the row is rounded to 1 ms | T1 | same run | 1 failed |
| P10 | a reconnect logs the same diagnosis twice | T1 | same run | 1 failed |
| P11 | a row that could not be written is never written on the resend | T1 | same run | 1 failed |

## Patches

Unified diffs against a1e3f081f; each passes `git apply --check` alone, and F1 and T1-T5 also apply together in this order. **F1 and F1b fail until A1 is fixed.** T1-T5 pass on the branch as it is.

### F1: regression test for A1, C

```diff
diff --git a/firmware/g474/test/ut_diag_record.c b/firmware/g474/test/ut_diag_record.c
index e867e83..cb84e07 100644
--- a/firmware/g474/test/ut_diag_record.c
+++ b/firmware/g474/test/ut_diag_record.c
@@ -183,6 +183,28 @@ static void a_diagnosis_whose_fault_was_left_before_it_went_up_goes_up_once(void
     CHECK(healths(2 * FW_DIAG_AGAIN) == 0);
 }
 
+/* a CONFIG of another wiring (here: another working current) starts the core over (fw_config.c): the next diagnosis goes up like any other */
+static void a_diagnosis_after_a_config_goes_up_like_any_other(void) {
+    static const uint8_t addr[FW_N] = {1, 2, 3, 4, 5, 6};
+    static const int8_t sign[FW_N] = {1, 1, 1, 1, 1, 1};
+    static const int16_t turns[FW_N];
+    uint16_t current[FW_N] = {1000, 1000, 1000, 1000, 1000, 1000};
+    ua_start(FW_RESET_POWER, false);
+    fw_t *f = &r.a.core;
+    CHECK(fw_config(f, f->now, addr, sign, turns, current));
+    for (int k = 0; k < 2; k++) {
+        f->state = FW_ON;
+        fw_fail_defer(f, "leg 2: a test cause", LEG);
+        fw_diag_end(f, LEG, DE_COMPLETE);
+        CHECK(healths(1) == 1);
+        f->state = FW_OFF; /* released, and nothing left to carry out */
+        f->ndue = f->nctl = 0;
+        CHECK(healths(1) == 0);
+        current[0]++;
+        CHECK(fw_config(f, f->now, addr, sign, turns, current));
+    }
+}
+
 void ut_diag_record(void) {
     every_register_is_kept_with_its_bytes_and_its_times();
     an_unanswered_register_is_told_from_one_that_was_never_sent();
@@ -191,4 +213,5 @@ void ut_diag_record(void) {
     the_app_sends_a_diagnosis_when_it_is_over_and_the_port_takes_it();
     the_app_sends_it_again_once_a_second_while_the_fault_stands();
     a_diagnosis_whose_fault_was_left_before_it_went_up_goes_up_once();
+    a_diagnosis_after_a_config_goes_up_like_any_other();
 }
```

### F1b: the same on the emulated machine, hub to link log (about 2 minutes)

```diff
diff --git a/tests/test_follow_diag_two_faults.py b/tests/test_follow_diag_two_faults.py
new file mode 100644
index 0000000..1fafba1
--- /dev/null
+++ b/tests/test_follow_diag_two_faults.py
@@ -0,0 +1,59 @@
+"""Two follow faults in one run of the emulated machine: each diagnosis reaches the link log (#1866), also when a CONFIG of another working
+current went to the released board between them (firmware/g474/core/fw_config.c starts the core over for it)."""
+
+import json
+from dataclasses import replace
+
+import pytest
+
+from host.served.realsession import Session
+from host.session import machsel
+from host.session.host import Hold
+from tests import test_follow_diag_record as record
+from tests.emufix import powered
+
+
+def _release(s: Session) -> None:
+    """The hung drive taken back and every drive released (asked again while a shaft still runs, as tests/test_emu_hang.py does)."""
+    assert s.emulator is not None
+    s.emulator.command(f"fault {record.LEG} frozen_f5 off")
+    with s.runner.lock:
+        s.host.mode = Hold(s.host.setpoint)
+    for _ in range(10):
+        try:
+            s.drive_power("release")
+        except ValueError:
+            pass
+        s.clock.sleep(0.5)
+        if s.status().state == "off" and set(s.status().drives) == {"off"}:
+            return
+    raise AssertionError(s.status())
+
+
+@pytest.mark.parametrize("config", [False, True], ids=["released", "released and configured"])
+def test_the_second_fault_has_its_row_too(tmp_path, monkeypatch, config):
+    log = tmp_path / "link.jsonl"
+    s = Session.open(
+        machsel.parse("emu"),
+        scale=record.SCALE,
+        log_path=str(log),
+        emu=powered({"booted": True, "seed": 5}),
+        prepare=False,
+    )
+    try:
+        assert "does not follow F5" in record._hang(s)
+        _release(s)
+        if config:
+            c = s.machine.calib
+            s.machine.set_calib(replace(c, current_ma=tuple(int(x) - 100 for x in c.current_ma)))
+        s.clock.sleep(4.0)
+        assert s.wait("off", 30), s.status()
+        s.clock.sleep(1.0)
+        wait = s.wait
+        monkeypatch.setattr(s, "wait", lambda state, t: wait("off" if state == "stopped" else state, t))
+        assert "does not follow F5" in record._hang(s)
+        s.clock.sleep(2.5)  # past two resends
+    finally:
+        s.close()
+    rows = [json.loads(line) for line in log.read_text().splitlines()]
+    assert len([r for r in rows if r["kind"] == "follow_diag"]) == 2
```

### T1: catches P08, P09, P10, P11

```diff
diff --git a/tests/test_linkwatch.py b/tests/test_linkwatch.py
index 6cd1e3a..820116b 100644
--- a/tests/test_linkwatch.py
+++ b/tests/test_linkwatch.py
@@ -8,6 +8,7 @@ from pathlib import Path
 from host.link import wire
 from host.base.clock import Clock
 from host.base.eventlog import EventLog
+from host.base.linkvocab import DIAG_ENDS, DIAG_HOLDS
 from host.link.linkwatch import BASELINE, SNAP_GAP, TAIL_S, TREND_S, LinkWatch, row
 
 
@@ -212,6 +213,16 @@ def test_a_code_from_a_newer_board_is_kept_as_its_number():
     assert (e["end"], e["hold"], e["reads"][0]["value"]) == ("code 9", "code 7", -2.25)
 
 
+def test_the_first_code_past_the_host_s_names_is_a_number_too():
+    n, k = len(DIAG_ENDS), len(DIAG_HOLDS)  # (a new one goes last in fw_core.h: the next board's is exactly this)
+    e = _diag(end=n, hold=k)
+    assert (e["end"], e["hold"]) == (f"code {n}", f"code {k}")
+
+
+def test_the_fault_s_time_keeps_its_microseconds():
+    assert _diag(t=12.345678)["fault_s"] == 12.345678  # (the number STATUS `now` is compared with)
+
+
 def test_a_speed_is_signed_and_a_status_byte_is_not():
     reads = [
         {"code": code, "asked": 12.5, "answered": 12.5, "data": data} for code, data in ((0x32, "fff9"), (0x34, "ff"))
@@ -232,6 +243,30 @@ def test_the_same_diagnosis_sent_again_is_one_row_and_the_next_one_is_another():
     assert [(e["n"], e["fault_s"]) for e in log.events("follow_diag")] == [(2, 12.5), (3, 12.5), (3, 99.0)]
 
 
+def test_a_diagnosis_sent_again_after_a_reconnect_is_still_one_row():
+    _, log, _, w = watch()
+    w.on_diag(DIAG)
+    w.connected()  # the fault stands: the board sends it to the new connection too
+    w.on_diag(DIAG)
+    assert len(log.events("follow_diag")) == 1
+
+
+def test_a_diagnosis_whose_row_could_not_be_written_is_written_when_it_comes_again(monkeypatch):
+    _, log, _, w = watch()
+    add = log.add
+
+    def full_disk(kind, **kw):
+        if kind == "follow_diag":
+            raise OSError("no space left")
+        return add(kind, **kw)
+
+    monkeypatch.setattr(log, "add", full_disk)
+    w.on_diag(DIAG)
+    monkeypatch.setattr(log, "add", add)
+    w.on_diag(DIAG)
+    assert len(log.events("follow_diag")) == 1 and log.events("linkwatch_error")[0]["where"] == "on_diag"
+
+
 def test_a_diagnosis_that_cannot_be_read_is_an_error_row_not_an_exception():
     _, log, _, w = watch()
     w.on_diag({k: v for k, v in DIAG.items() if k != "reads"})
```

### T2: catches C22, C23, C24, and C07, C20, C31 without the emulator

```diff
diff --git a/firmware/g474/test/ut_diag_record.c b/firmware/g474/test/ut_diag_record.c
index e867e83..1716d5e 100644
--- a/firmware/g474/test/ut_diag_record.c
+++ b/firmware/g474/test/ut_diag_record.c
@@ -111,6 +111,50 @@ static void a_leg_whose_read_was_old_at_the_fault_is_said_to_keep_its_command(vo
     CHECK(d->end == DE_CAP && d->hold == DH_READ_TOO_OLD);
 }
 
+/* a position read still out at the fault is not the diagnosis' first register: nothing was asked, whatever is out when the cap comes */
+static void a_position_read_still_out_at_the_fault_is_not_a_register_asked(void) {
+    fault(NULL, 0);
+    const fw_diagrec *d = &w.f.dg;
+    const fw_leg *l = &w.f.leg[LEG];
+    ud_run(&w, &b, w.now + FW_DIAG_CAP + 0.01);
+    b.d[LEG].hold31 = true;
+    w.f.state = FW_ON; /* the next fault, on the same boot */
+    for (int k = 0; k < 60 && (isnan(l->asked) || l->req_kind != RQ_POS); k++) ud_run(&w, &b, w.now + 1e-3);
+    CHECK(!isnan(l->asked) && l->req_kind == RQ_POS);
+    fw_fail_defer(&w.f, "leg 2: a test cause", LEG);
+    ud_run(&w, &b, w.now + FW_DIAG_CAP + 0.01);
+    CHECK(d->n == 2 && d->end == DE_CAP);
+    for (int k = 0; k < DG_END - 1; k++) CHECK(isnan(d->rd[k].asked) && !answered(&d->rd[k]));
+}
+
+/* the command is a crank angle: the same one for a drive that turns the other way (its F5 target is of the other sign) */
+static void the_command_is_a_crank_angle_whichever_way_the_drive_turns(void) {
+    fault(NULL, 0);
+    double was = w.f.dg.cmd;
+    w.f.cfg.sign[LEG] = -w.f.cfg.sign[LEG];
+    w.f.leg[LEG].target = -w.f.leg[LEG].target;
+    fw_diag_open(&w.f, LEG);
+    CHECK(was > 1.0 && fabs(w.f.dg.cmd - was) < 1e-9);
+}
+
+/* what the scripted drive cannot show (it answers in the instant it is asked, and stands at 0): a reply keeps its own two times, the read angle is in degrees, and
+ * 0x35's angle is in the whole turn the leg is in, not in the nearest one */
+static void a_reply_keeps_its_two_times_and_the_turn_the_leg_is_in(void) {
+    fault(NULL, 0);
+    const fw_diagrec *d = &w.f.dg;
+    fw_leg *l = &w.f.leg[LEG];
+    double turn = 360.0 / w.f.cfg.ratio, at = 1.8 * turn; /* past the half of its turn */
+    l->q = at * (M_PI / 180.0);
+    fw_diag_open(&w.f, LEG);
+    CHECK(fabs(d->read - at) < 1e-9);
+    fw_reply err = {.code = 0x39, .dlc = 6, .crc_ok = true}, abs = {.code = 0x35, .dlc = 8, .crc_ok = true, .val = llround(0.8 * FW_ABS_AXIS)};
+    l->ask_t = w.now + 0.001;
+    fw_boot_done(&w.f, LEG, RQ_ERR, &err, w.now + 0.002);
+    fw_boot_done(&w.f, LEG, RQ_DORIGIN, &abs, w.now + 0.003);
+    CHECK(d->rd[0].asked == w.now + 0.001 && d->rd[0].answered == w.now + 0.002);
+    CHECK(fabs(d->origin - at) < 0.01);
+}
+
 /* ---- the sending ---- */
 static int fdiags(void) { /* the FDIAG frames written since the last call, each one checked against the record */
     uint8_t want[FW_WIRE_OUT];
@@ -160,6 +204,7 @@ static void the_app_sends_a_diagnosis_when_it_is_over_and_the_port_takes_it(void
 }
 
 static void the_app_sends_it_again_once_a_second_while_the_fault_stands(void) {
+    CHECK(fabs(FW_DIAG_AGAIN * FW_HEALTH_TICKS * FW_TICK - 1.0) < 1e-9); /* (the second itself: the counts below are in the constant's own units) */
     ua_start(FW_RESET_POWER, false);
     r.a.core.state = FW_FAULT;
     record(1, DE_CAP);
@@ -188,6 +233,9 @@ void ut_diag_record(void) {
     an_unanswered_register_is_told_from_one_that_was_never_sent();
     what_cut_it_short_and_what_became_of_the_leg();
     a_leg_whose_read_was_old_at_the_fault_is_said_to_keep_its_command();
+    a_position_read_still_out_at_the_fault_is_not_a_register_asked();
+    the_command_is_a_crank_angle_whichever_way_the_drive_turns();
+    a_reply_keeps_its_two_times_and_the_turn_the_leg_is_in();
     the_app_sends_a_diagnosis_when_it_is_over_and_the_port_takes_it();
     the_app_sends_it_again_once_a_second_while_the_fault_stands();
     a_diagnosis_whose_fault_was_left_before_it_went_up_goes_up_once();
```

### T3: catches R13, and R01 and R05 at the daemon's own level

```diff
diff --git a/rtcore/crates/sp2-daemon/tests/daemon_e2e/harness/board.rs b/rtcore/crates/sp2-daemon/tests/daemon_e2e/harness/board.rs
index 2e714b3..6271e16 100644
--- a/rtcore/crates/sp2-daemon/tests/daemon_e2e/harness/board.rs
+++ b/rtcore/crates/sp2-daemon/tests/daemon_e2e/harness/board.rs
@@ -21,7 +21,7 @@ pub(crate) enum Saw {
 /// A G474 stand-in for the binary's pty: streams STATUS in `state` (its drives on iff On), answers POWER, and counts the TARGETs it
 /// reads (`targets`). Its clock is its own wall, or the link time of `clock` when the daemon is given one (an emulator's board). While
 /// `quiet` is Some, it sends HEALTH every 10th STATUS with that host-quiet flag (1: the board holds after a host silence, so the daemon
-/// writes no TARGET until it is 0).
+/// writes no TARGET until it is 0). `extra` goes before each STATUS, in the same write: frames a test wants on the link.
 #[allow(clippy::too_many_arguments)]
 pub(crate) fn spawn_status_board(
     master_fd: RawFd,
@@ -33,6 +33,7 @@ pub(crate) fn spawn_status_board(
     clock: Option<ClockFile>,
     quiet: Arc<Mutex<Option<u8>>>,
     saw: Arc<Mutex<Vec<Saw>>>,
+    extra: Vec<u8>,
 ) -> thread::JoinHandle<()> {
     thread::spawn(move || {
         let origin = Instant::now();
@@ -109,6 +110,7 @@ pub(crate) fn spawn_status_board(
                 qok: QOK_ALL,
             }))
             .unwrap();
+            let st = [extra.as_slice(), st.as_slice()].concat();
             unsafe {
                 libc::write(master_fd, st.as_ptr().cast(), st.len());
             }
diff --git a/rtcore/crates/sp2-daemon/tests/daemon_e2e/lifecycle.rs b/rtcore/crates/sp2-daemon/tests/daemon_e2e/lifecycle.rs
index d8794eb..bb9fef6 100644
--- a/rtcore/crates/sp2-daemon/tests/daemon_e2e/lifecycle.rs
+++ b/rtcore/crates/sp2-daemon/tests/daemon_e2e/lifecycle.rs
@@ -51,13 +51,13 @@ enum How {
 
 impl BoardDaemon {
     fn start(name: &str, state: BoardState, link: Option<(f64, f64)>) -> Self {
-        Self::start_owned(name, state, link, How::Alone)
+        Self::start_owned(name, state, link, How::Alone, Vec::new())
     }
 
     /// The daemon started by a shell the test can kill, as a host that dies leaves it (#1393): the shell runs it in the background in
     /// a process group of its own, says its pid and waits.
     fn start_under_a_shell(name: &str, state: BoardState) -> (Self, libc::pid_t) {
-        let mut d = Self::start_owned(name, state, None, How::UnderAShell);
+        let mut d = Self::start_owned(name, state, None, How::UnderAShell, Vec::new());
         let mut out = d.child.stdout.take().unwrap();
         let mut line = Vec::new();
         let mut byte = [0u8; 1];
@@ -70,7 +70,12 @@ impl BoardDaemon {
 
     /// The daemon with its stderr a pipe the test reads, so the test can take it away (`lose_stderr`) as a dead hub does (#1393, #1523).
     fn start_with_stderr(name: &str, state: BoardState) -> Self {
-        Self::start_owned(name, state, None, How::StderrKept)
+        Self::start_owned(name, state, None, How::StderrKept, Vec::new())
+    }
+
+    /// The daemon on a board that also sends the frames of `extra`, before each STATUS.
+    fn start_with_frames(name: &str, state: BoardState, extra: Vec<u8>) -> Self {
+        Self::start_owned(name, state, None, How::Alone, extra)
     }
 
     /// The hub's death as the daemon sees it on stderr: the pipe's read end gone, so its next line is EPIPE (Rust ignores SIGPIPE).
@@ -82,7 +87,13 @@ impl BoardDaemon {
         );
     }
 
-    fn start_owned(name: &str, state: BoardState, link: Option<(f64, f64)>, how: How) -> Self {
+    fn start_owned(
+        name: &str,
+        state: BoardState,
+        link: Option<(f64, f64)>,
+        how: How,
+        extra: Vec<u8>,
+    ) -> Self {
         let q0 = symmetric_ik().solve(&ZERO_POSE, None, None).unwrap();
         let want_crc = SerialConfig {
             device: String::new(),
@@ -120,6 +131,7 @@ impl BoardDaemon {
             clock.clone(),
             Arc::clone(&quiet),
             Arc::clone(&saw),
+            extra,
         );
         let mut args = vec![
             "--sock".to_string(),
@@ -309,6 +321,61 @@ fn a_daemon_whose_stderr_is_gone_serves_the_next_client() {
     d.finish();
 }
 
+/// #1866: a board newer than the daemon sends frames it does not know (FDIAG to a daemon from before it). The link comes up over them
+/// (`BoardDaemon::start_owned`) and stays up, and the board is driven all along: such a frame costs itself alone, never the link.
+#[test]
+fn a_frame_the_daemon_does_not_know_never_costs_the_link() {
+    let _turn = daemon_turn();
+    let unknown = frame(0xFE, &[1, 2, 3]).unwrap();
+    let mut d = BoardDaemon::start_with_frames("newer", BoardState::On, unknown);
+    let before = d.targets();
+    let events = events_for(&mut d.stream, Duration::from_secs(1));
+    let after = d.targets();
+    d.finish();
+    assert!(
+        after > before + 100,
+        "the board was not driven: {before} TARGETs, then {after}"
+    );
+    assert!(
+        !events
+            .iter()
+            .any(|ev| matches!(ev, IpcEvent::LinkState { up: false, .. })),
+        "the link went down over a frame the daemon does not know: {events:?}"
+    );
+}
+
+/// #1866: what the board read at a follow fault is told to the client, whole.
+#[test]
+fn a_follow_diagnosis_of_the_board_reaches_the_client() {
+    let _turn = daemon_turn();
+    let diag = FollowDiag {
+        n: 3,
+        leg: 5,
+        end: 1,
+        hold: 1,
+        t: 1.0,
+        done: 1.0625,
+        command: 2.0,
+        read: 1.5,
+        origin: 1.5,
+        reads: vec![DiagRead {
+            code: 0x32,
+            asked: 1.0,
+            answered: 1.0,
+            data: vec![0xFF, 0xF9],
+        }],
+    };
+    let bytes = encode(&WireMsg::FollowDiag(Box::new(diag))).unwrap();
+    let mut d = BoardDaemon::start_with_frames("diag", BoardState::Off, bytes);
+    let events = events_for(&mut d.stream, Duration::from_millis(300));
+    d.finish();
+    assert!(
+        events.iter().any(|ev| matches!(ev, IpcEvent::FollowDiag(e)
+            if e.n == 3 && e.leg == 5 && e.reads.len() == 1 && e.reads[0].data == "fff9")),
+        "no follow_diag event: {events:?}"
+    );
+}
+
 /// The daemon's link reader is paused as a whole process (SIGSTOP for 300 ms).
 /// The pause must reach the host as one `thread_stall` of the real link, not
 /// vanish because the next drain stamps the port as fresh (#1272). The board is
```

### T4: the flaky emulator test (B1)

```diff
diff --git a/tests/test_follow_diag_record.py b/tests/test_follow_diag_record.py
index bd55c95..f81a154 100644
--- a/tests/test_follow_diag_record.py
+++ b/tests/test_follow_diag_record.py
@@ -85,5 +85,6 @@ def test_every_register_read_at_a_follow_fault_is_in_the_link_log(tmp_path):
     assert abs(d["read_deg"] - q) < 0.1 and abs(origin["value"] - q) < 0.1, (d, q)  # the drive stands where it hung
     # the command swings about it (its exact value: firmware/g474/test/ut_diag_record.c)
     assert abs(d["command_deg"] - d["read_deg"]) < 2.0, d
-    # (0x90 is unsupported on the emulated drive: host/emu/world.py _config_read)
-    assert [r["raw"] for r in rest] == ["0000", "00", "00", "ffff"], d
+    # (the drive stands, and 0x32 rounds to 1 rpm: 0 or 1 is read; 0x90 is unsupported on the emulated drive, host/emu/world.py _config_read)
+    speed, *still = rest
+    assert abs(speed["value"]) <= 2 and [r["raw"] for r in still] == ["00", "00", "ffff"], d
```

### T5: catches P03 without the emulator

```diff
diff --git a/tests/test_rtclient_events.py b/tests/test_rtclient_events.py
index 5a3904b..b588f08 100644
--- a/tests/test_rtclient_events.py
+++ b/tests/test_rtclient_events.py
@@ -1,6 +1,7 @@
 """host/rtclient/machine.py: the daemon's steady-CONFIG outcomes (`config_reply`) and any event this host does not know are logged,
 never dropped (#1278, rule 13)."""
 
+import json
 from pathlib import Path
 from types import SimpleNamespace
 from typing import Any, cast
@@ -61,6 +62,12 @@ def test_an_aux_line_without_a_seq_is_logged_as_malformed_and_never_fed_to_the_l
     assert fed == []
 
 
+def test_a_follow_diagnosis_reaches_the_link_log():
+    log, m = _machine()
+    m.handle_event(json.loads((Path(__file__).parent / "fixtures" / "ipc_follow_diag_event.json").read_text()))
+    assert [(e["n"], e["leg"]) for e in log.events("follow_diag")] == [(2, 4)] and not log.events("rt_event_unknown")
+
+
 def test_a_steady_config_outcome_is_logged_with_its_seq_and_text():
     log, m = _machine()
     m.handle_event({"event": "config_reply", "seq": 7, "ok": True, "text": "config ok"})
```

---

# Could not be checked

- **The real board.** No ARM compiler here, so the tests' host build was used. Not measured: size and stack from the real compiler, time in the 800 Hz loop and in the interrupts, real USB transfer times, real drives. Whether a hung drive answers 0x39 at all is unknown here.
- **Mixed versions end to end.** Only the old decoders were run against the new frame. A whole old hub with the new daemon, or the reverse, was only read.
- **The rest of the pytest suite.** Only the files named above were run. The tests that fail here unmutated tell nothing about the branch.
- **The refactor commit** was compared line by line but got no mutants of its own.
- **The flake rate** comes from 33 runs on one shared machine.
- **The built files** the emulator uses are the published copy, whose timing file is out of date for this branch.
