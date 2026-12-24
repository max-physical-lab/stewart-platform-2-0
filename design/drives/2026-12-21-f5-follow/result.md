# #341 offline analysis: F5 frames and replies around "drive does not follow F5"

Script: `host/analysis/followfault.py` (`scan`, `window`, `enables`, `plan`, `tape`; run with `uv run --frozen python -m host.analysis.followfault <cmd> -h`). Data only; every number below is reproducible from the files in the last section.

## What is recorded, what is not

- The raw link log is the USB wire host to G474 (`host/link/wire.py`), not the CAN bus. It holds Down TARGET (6 crank rad, ~800 Hz) and POWER, Up STATUS (per-leg q from the last 0x31 read, G474 stamp, `tgt` applied count, fault text) and HEALTH (10 Hz counters, tec/rec per bus, per-leg asks/misses/skips/slips/giveups).
- **Not recorded anywhere (tape, link log, event log): F5 frames, F5 replies/status byte, raw 0x31 payload bytes, any 0x39/0x32/0x34/0x90 read before the fault.** Only the converted q, and the firmware's `same` counter (identical 0x31 payloads in a row) inside the fault text.
- The F5 status byte (0 run fail / 1 starting / 2 complete / 3 end limit) cannot exist in the data: `fw_boot.c` provisions the drives with `8C 00 00` (reply off), so F5 is not answered at all. F5 rate per leg is inferred from `fw_cfg.h` (FW_PATTERN 3, FW_F5N 1, tick 0.995 ms: ~1 F5 per 3 drive ticks, ~270-330/s per leg; reads ~120/s per leg), not measured.
- The post-fault diagnosis cannot discriminate since 7204f4dd2 (12-14, #953): `fw_fail` sends a hold F5 at the read position before reading 0x35/0x39/0x32, so "command" equals the read and the 0x39 error is ~0 by construction. Before 12-14 the commands were held and 0x39 showed the lag (12-05: -1.24 deg).

## Q3: 12-20 event, leg 1 (CAN ID 2, FDCAN2), link `link-20261220-081351`, raw seg 3

Raw time = jsonl time - 2.2127 s. Enable 1115.7796, `on` 1115.8312, fault 1117.9387. The tape (`real-real-sn-0050001E413450162030304E-auto-1220-163232`) agrees: move at t=1.114 s, fault 2.052 s, leg 1 read -0.159 deg, target -1.718 deg. Replaying the firmware check on the recording fires at 1117.920.

Table: `window link-20261220-081351.jsonl 1115.70 1118.00 --leg 1 --ref 1117.00`. The TARGET counts and the HEALTH counters are over the whole window. The rows marked (ref) count from 1117.00, after the Enable and before the target moves, to 1118.00. Counted from the window's start they take in the Enable (without `--ref`, leg 1: read travel -0.203 deg, 89 changes, gaps 10.0 / 19.2 / 62.6 ms, longest run 14).

| Check (window 1115.70..1118.00, N=1686 TARGET, 23 HEALTH) | leg 1 | other legs |
|---|---|---|
| TARGETs written vs applied (`tgt`) | 1686 / 1686 (no TARGET lost) | same |
| fresh reads, median / p99 / max gap (ref) | 9.8 / 16.9 / 38.7 ms (max is after the fault) | 9.0-9.6 / 12.5-13.0 / 12.6-13.3 ms |
| read changes (ref) | 57 | 76-85 |
| longest identical-read run / last run (ref) | 9 / 2 (`same` = 0 at the fault) | 6-16 / 1-3 |
| asks / misses / giveups | 256 / 0 / 0 | 244-257 / 0 / 0 |
| skips / slips | 13 / 0 | 14-34 / 0-2 |
| target travel / read travel (deg) (ref) | -1.719 / -0.158 | 1.708..1.724 / 1.531..1.678 |

Bus-wide over the window: f5_deferred +21, f5_clipped 0, stray +6, bad_crc 0, tx_refused +3, tec/rec 0/0 on both buses. No error counter, miss or bus-off indication moved, on leg 1 or anywhere.

Leg 1 response: the target started at ~1117.10; same-sign twin legs (3, 5) followed from ~1117.29-1117.31. Leg 1 read first left rest at 1117.39 (target travel 0.169 deg, others 0.05-0.10), moved -0.13 deg in ~0.2 s (peak ~1.4 counts/ms), decelerated and rested at -0.158 deg by 1117.75. The target then ran on to -1.72 deg with the read flat to +-1 count (0.0014 deg). So the drive did follow F5 at first, then stopped following about 0.4 s after the first target change. The reads are live encoder values (they dither +-1 count), not a frozen cache.

## 12-13 event, leg 2 (`link-20261213-083133`, fw 0x97DEEA47)

First Enable after motor power-on. `on` 26.5615, fault 27.1625 ("reads within 0.11 deg for 538 ms, target moved 1.87 deg"). Leg 2's read stayed flat at -0.011 deg from the first target motion (no partial move). HEALTH over the window: f5_deferred +10, tx_refused +3, misses 0, tec/rec 0. Reads fresh. Same picture as 12-20 except the drive never moved.

## 12-05 event, leg 1 (`link-20261204-164411`, fw 0xADC0AC88, old check)

`on` 361.49, fault 370.58 ("read still for 7850 ms, target moved 1.3 deg"). Leg 1 followed the home move at 362.7-363.0 (read -2.249 of -2.325), rested ~7 s, then did not respond when the chirp started (~369.7) while the others did (lag +0.984 deg vs 0.1-0.15). HEALTH over 9.4 s: f5_deferred +618, tx_refused +216 (heavier than 12-20), misses 0, giveups 0, tec/rec 0. Target direction at the stall was positive (12-20: negative). Longest identical-read run 154 (at rest), last run 19.

The three events differ: 12-05 deaf after a good move and 7 s rest; 12-13 never responded; 12-20 responded 0.13 deg then stopped.

## Q4: Enables that went fine (`enables`: 12 Enables with >= 0.5 deg of target motion, 2 of them faulted)

Two runs of `enables`, on the logs named below; an Enable is named by the raw time of its `on`.

- Same session 12-20 (`link-20261220-081351`, raw segments 2-5; 1482.4 is in segment 5), speed-matched (target ~2.5 deg/s): Enable 1032.4 and 1482.4 followed fully, leg 1 breakaway 0.110 / 0.064 deg, lag 0.124 / 0.050 deg, read +1.482 / +1.513 of ~1.6 deg at +0.3 s. In those two Enables the largest lag on any leg is 0.133 deg. The faulting Enable 1115.8: leg 1 breakaway 0.169, lag 0.352, read +0.159 of 1.617 deg at +0.3 s; the other five legs 0.052-0.098 / 0.062-0.114 and +1.48..+1.56. The 0.352 deg lag is outside what the same drive showed at the same speed.
- Over the second batch (9 Enables: 12-20 `042653` 1100.8, `051058` 75.5 and 712.5, `053906` 269.9 and 853.2, `064603` 54.9, 156.2 and 631.2, and `link-20261204-164411` 361.5, the 12-05 fault Enable; speeds 0.4-28 deg/s; 12-20 `090529` and `link-20261213-083133` were in the run too and have no Enable with that much motion) leg 1 median breakaway 0.117 deg and lag 0.125 deg, in line with the other legs (0.100-0.131 / 0.102-0.153). Leg 1 is not a weaker follower in healthy Enables.
- Enable ack to first motion: STATUS shows `on` ~50 ms after POWER; the F5 stream at `on` is the hold at target 0 (fw `enabled_step`), invisible in the data. First target change after `on`: 1.27 s (12-20), 0.14 s (12-13), 1.2 s (12-05). Time to first motion was not tabulated for the healthy Enables.

## Q5: faults by leg, `scan` of 415 event logs (link-20261129-173200 .. link-20261221-055448)

353 Enables (`enabling` states), 346 stayed `on` >= 1 s, 17.1 h in `on`, 21 "does not follow" faults. Per-Enable rate with Clopper-Pearson 95%:

| leg (CAN ID, bus) | all faults | per Enable [95%] | `within` check only (253 Enables) |
|---|---|---|---|
| 0 (1, FDCAN2) | 3 | 0.0085 [0.0018, 0.0246] | 2 |
| 1 (2, FDCAN2) | 7 | 0.0198 [0.0080, 0.0404] | 2 |
| 2 (3, FDCAN2) | 3 | 0.0085 [0.0018, 0.0246] | 1 |
| 3 (4, FDCAN1) | 2 | 0.0057 [0.0007, 0.0203] | 0 |
| 4 (5, FDCAN1) | 2 | 0.0057 [0.0007, 0.0203] | 0 |
| 5 (6, FDCAN1) | 4 | 0.0113 [0.0031, 0.0288] | 1 |

- All legs: 0.0099 per leg-Enable [0.0062, 0.0151]; `within` check: 0.0040 [0.0015, 0.0086].
- Leg 1 has the most (7 of 21). Binomial P(>= 7 of 21 | p = 1/6) = 0.048, but P(some leg has >= 7 of 21) = 0.280. Bus split 13 (FDCAN2) vs 8 (FDCAN1). In the `within` subset leg 1 has 2 of 6 (p = 0.263; the 12-12 23:57 triple is the #755 starved-read incident, excluding it leaves 3 faults on legs 1, 2, 5). **Leg 1 over-representation is borderline in the full set and not supported by the post-12-05 set; n is too small to call it.**
- Fault dates (UTC): 15 on 11-30 .. 12-05 (old `still` check), then 12-11, 12-13 (x4), 12-20 (`within` check); the table in the script's `scan` output lists each with leg, firmware and seconds since `on`.
- Timing after `on`: the old-check faults came 5-758 s after `on`; the 12-11 (1.43 s), 12-13 08:32 (0.60 s) and 12-20 (2.11 s) faults came at the first motion after Enable. The log does not say whether every other Enable also had motion, so no per-motion-Enable rate is claimed.

## What the data rules in and out

Ruled out for 12-20 (and 12-13): stale or frozen 0x31 read cache; read starvation on that leg; CAN errors, bus-off, missed or given-up replies; lost TARGETs on the USB link; a global F5 deferral spike (+21 over 2.2 s, < 1 %).
Not ruled out (data cannot separate them): the drive acting on F5 then rejecting or not executing it (status 0 would be invisible, replies are muted); the drive's motor output stage or protection stopping while the encoder still reports; mechanical jam or a load reaching a stop; a one-sided limit or enable state in the drive (0x34/0x90 are never read by the firmware). The 12-05 and 12-20 stalls were in opposite target directions, which argues weakly against a single-direction limit.

## Single bench measurement that isolates it

When the next stall occurs, before the hold F5, on the faulting leg only: read 0x3E (motor status), 0x39 (position error), 0x32 (speed), 0x34 (IO/limit state) and 0x90 (end-limit config), then send one F5 with F5 replies enabled (`8C 01 00`) on that leg and log the status byte. Failing that, enable F5 replies on one drive permanently on the bench so the status byte is recorded for every F5.

## Bugs / gaps found (not filed)

- `fw_fail` holds with F5 at the read position before the diagnosis reads (since 7204f4dd2), so the diagnosis text cannot tell whether the drive followed. 
- The firmware never reads 0x34 or 0x90.
- `~/sp2-state/leg341.py` imports the removed `host.link.linklog`.

## Files (SHA-256, copies verified against felix/offload)

- tape `real-real-sn-0050001E413450162030304E-auto-1220-163232.tape.mcap` e6f6cb297f3330c3143201b5a9d6b2205381c44b684b7baef66f1c9cc18b7455
- `link-20261220-081351.jsonl` 563bd03617c014e8f51448385572b20d2ebd77897cc7ed98ca23de059b0c5841; `.raw.2.gz` 096e918e6e6049b04ce827d45d585fb562a98dc2c4682848bb642ff9d091e2bb; `.raw.3.gz` 99d85b8a728105e9d2805db2f8cd5f64a9f0e32262ad1426aff6f6c5403668ae; `.raw.4.gz` 11ab39c234769bbea22c7444230c5a88b0eefc13cdbae3ad2952e30fe39dfc00; `.raw.5.gz` c84eae3f77e298912f5c1b4312f69ed3d953b8fba26a71654d0cb1c84ac24d55
- `link-20261213-083133.jsonl` 980e3b3d5d1a271801852a0fdcfc5dd15e3898c3a077a44e35a1efbf3df8a81d; `.raw.0.gz` ba34d42e3b5f3d201caabb31940eeb6135fd16909c827c560866f266e35ef27f; `.raw.1.gz` 9d96958c77b02f580aa99be16516b04fb67375e13f8c265cab9f60f8804300e7
- `link-20261204-164411.jsonl` 130452c26ac1d8bde1a19c78aa2c4d86301bc90f260e554a5dc0620a7fc975f6; `.raw.0.gz` 2d2632ef60e2936264a84e01583d8a927cd2c5e1b190fd3d39395cca3a8856f8; `.raw.1.gz` c9b1a8ebca366040df459c6e5b3cc02527dffe664bb33bb553cb19d74eb525a3; `.raw.2.gz` 3b2cd988a5960f610a08e59881a7eb2c6b4613c8cc0d916350cbfa075ea6cdc2
- Q4's second batch, no SHA-256 taken: `link-20261220-042653.jsonl`, `-051058`, `-053906`, `-064603`, `-090529`, with their raw segments
- Sources: `~/sp2-state/tapes/`, `~/sp2-state/links/` and felix `/Volumes/SSD-OFFLOAD/sp2-state/links/` (offload holds all raw segments).
