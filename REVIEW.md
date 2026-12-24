# Second look: `cloud/move-job` at 4aa5252a1 (the fixes for the findings below)

## Verdict: ship, once the merge conflict with `main` is resolved

`tests/test_rtrun_traj_refused.py` conflicts with `main` at 3cee10b0c. By the fix session's report both sides added a test at the same place: keep both, then rerun the affected tests on the merged code.

| Finding below | State | Checked |
|---|---|---|
| 1. Swapped session leaves a job `running` | fixed | emulator: `ended`/`stale` with the reason, after `sim reset` and after `demote` |
| 2. Release or `mode idle` during the intent's save | fixed | emulator: nothing sent in 8 of 8 trials, job `not_sent` |
| 3. `not_found` hides an unread file | fixed | stub: the answer says the earlier rows were not read, and why |
| 4. Two guard tests red | fixed | both pass |
| 5. No reason in the outcome | fixed | emulator: stall trip, mute leg, reboot, motor power off, park. Read only: trajectory refused by the daemon |
| 7. Outcomes lost | fixed | hub process ended by TERM mid-Move; stub: a row refused once by a full disk is saved with the next one, in order |
| 9. One bad byte hides all history | fixed | stub |
| 10. Smaller gaps | client `job`, docs and the `LIST_N` comment fixed; the rest is as it was | read; stub |
| 6 and 8. Growth, shared state directory | left alone on purpose (fix session's report) | - |

A Stop during a slow journal write still held in 6 ms, with nothing sent, in 4 of 4 trials.

**New, both low:**
- `host/served/jobs.py` `_save`: rows are written strictly in order, so a row that can never be written (not valid JSON) would refuse every later Move until the hub restarts. Ran (stub), forced; I found no real way to produce such a row. Leaving that one row out and logging it would close this.
- `host/cal/calhist.py` `read_log`: a damaged line is now skipped without a word, so a lookup of the job it held says plain `not_found` (ran, stub). The count of skipped lines belongs in the answer.

**Tests:**
- Lint gate: every step passed.
- Affected files without the emulator (485): 6063 passed, 8 failed. I found no failure caused by the fixes.
  - Six also fail without this branch: `test_agentbench_coverage`, `test_client_runs`, `test_delivery_version`, `test_deploy_scripts`, `test_g474c_app` (2).
  - `test_park_hub` is unstable: 3 of 6 runs failed on the `main` this branch is based on (cffc29e08).
  - `test_move_verdict` failed 2 of 30 runs here and 0 of 28 there, at the first Enable ("the platform is moving"), before any Move exists and on a path the fixes do not touch. Probably chance; not proven.
- Acceptance tests and the branch's own emulator tests, without root's file override: 13 passed, 1 failed. `test_move_jobs_emu.py` sends its second Move while the plate still settles, a race the mutants review describes (its finding 9).
- 54 other affected emulator files: not rerun here. The fix session reports that it ran all its affected files.

**Still worth doing:** the mutants review asks for tests of Stop, Release and the watchdog with a slow or failing journal, and of a park's intent. Judging by the names of the added tests, most of these are still missing.

**Not checked:** real hardware, macOS disks, a real USB unplug.

---

# Review of `move-job` (6d9c5f8e1, 972961dc0), base 3071d8a7c

Independent, hostile read of the Move-job journal and the `job` verb. Nothing on the branch was changed. Line numbers are at 972961dc0.

## Verdict: ship after these fixes

- **Before landing: findings 1 to 4.** Finding 1 breaks a promise the commit makes, 2 sends motion after a Release, 3 gives a false `not_found`, and 4 is two red tests the ship gate would run.
- **Finding 5 is cheap** and belongs with them. Findings 6 to 10 can be follow-ups if someone decides so on purpose.
- **The core of the design held.** I could not get a Move to the drives without an intent on disk, and I could not delay or block a Stop.

"Ran (emulator)" means the served emulated machine through the web socket. "Ran (stub)" means the branch's own unit-test stubs. "Read" means not executed.

## Findings, most severe first

### 1. High: a Move whose session is swapped out reads `running` until the hub restarts
`host/served/realhold.py:97`

- **Sequence:** a Move is under way, then `sim reset` arrives. `RealLive.demote` swaps the session and closes the old one, but nothing replaces the old session's `host.mode`.
- **What happens:** line 97 skips a job while `s.host.mode is go`, and on the dead session that stays true. No outcome row is ever written. The open entry also keeps the dead session in memory, and every watchdog pass (20 a second) takes its lock.
- **Should happen:** `ended`, `stale`, "the session it ran on was replaced", as the code below line 97 intends and the commit text says.
- **Why the tests miss it:** `tests/test_move_jobs.py:283` sets `old.host.mode = Hold(...)` by hand, which `demote` does not do.
- **Checked:** ran (emulator), `sim reset`: 3 s after the new session was adopted, still `running` with only the `intent` row. Ran (emulator), `live.demote(...)` called directly mid-Move, the call `Unplug` makes when a port disappears: the same. Ran (stub): the same after 50 passes.
- **Not known:** on a real unplug the watchdog may hold first, because the machine leaves `on`; that would write a proper end (read).
- **Fix direction:** do not ask the old session's mode; test only `current.host.mode is go`. On the stub this gives `ended`/`stale`. Drop the hand-set line from the test.

### 2. High: a Release or `mode idle` sent while the intent is being saved no longer cancels the Move
`host/served/realmove.py:185-187`

- **Sequence:** the Move is certified and `jobs.intent` waits for the disk (up to 1 s). A Release arrives; `inboxage` calls `watch.cancel("superseded by ...")`. The intent then lands.
- **What happens:** nothing reads `watch.stopped` between the end of certification and `drive`, and `drive` checks only the Stop count. The Move is installed and its trajectory goes to the drives after the Release was sent. The Release then runs and ends it.
- **Should happen:** the Move is refused as superseded, as it is when the Release arrives during certification.
- **Is it new?** The gap existed before, but was a few instructions long. The branch puts a disk wait of up to 1 s inside it. On a healthy disk it stays very short.
- **Checked:** ran (emulator) with the append delayed 0.6 s and the command sent 0.2 s into it. Release: a trajectory was sent afterwards in 4 of 4 trials. `mode idle`: 3 of 4. The plate moved 0.01 mm at most, because the second command ran straight after.
- **A Stop is not affected:** ran (emulator), append delayed 0.8 s, 4 of 4: hold in after 6 ms, nothing sent, job `not_sent`.
- **Fix direction:** after `intent` returns, if `watch.stopped`, refuse the job with `watch.why` and do not install.

### 3. Medium: `not_found` for a job that is on disk, without saying the file was not read
`host/served/jobs.py:283-288`

- **Sequence:** the hub has restarted and given at least one job. Someone looks up an earlier job while the file's read fails or takes longer than 2 s.
- **What happens:** `unread` is mentioned only if there are no jobs at all. The answer is "no job X in the job journal ..., which holds 1 jobs since <today>". The job is in the file.
- **Should happen:** the answer says that the earlier rows were not read, and why, so nobody concludes that the Move never existed.
- **Checked:** ran (stub) with a slow read. Findings 6 and 9 are two ordinary ways to get there.

### 4. Medium: the branch turns two existing guard tests red
`tests/test_data_verbs_free.py:9`, `tests/test_crank_install_choke.py:12`

- `test_the_data_rows_are_these_and_no_verb_that_moves_the_machine_is_one`: the new `("job", None)` row is missing from that file's `DATA` list.
- `test_python_never_writes_the_trim_freeze`: it lists the functions allowed to call `drive`. The branch moved that call from `realmove.start` to `realmove._install`, and the list still says `start`.
- **Checked:** both failed in each of two runs here and pass at the merge base. `tools/ship.sh` selects both for this diff, so it would refuse the push.

### 5. Medium: an outcome row often does not say why the Move ended
`host/served/realhold.py:54` and `:100`

`locked` knows its reason (`why`) but does not pass it to `_job_ended`, and the watchdog's pass passes none. For the stall trip the pages were told the reason; the journal, which is what a second client reads later, was not. All of these have no `why`:

| What ended the Move | Row | Checked |
|---|---|---|
| Stall trip (pages were told "leg 2: stall trip (0x9D)") | `short`, `stopped: false` | ran (emulator) |
| A leg goes mute, or the board reboots | `stale` | ran (emulator) |
| Motor power off | `short` | ran (emulator) |
| Power release | `short`, `judged: watchdog` | ran (emulator) |
| Trajectory refused by the daemon (`rtrun.py:378`), so never run | `short`, `judged: watchdog` | read |

A drive fault and a Move that stopped slightly out of tolerance therefore look the same. The last row is the worst: `short` for a Move that never started.

### 6. Medium: the journal grows without limit and lookups slow down with it
`host/served/jobs.py:254-265`

Nothing prunes `jobs.jsonl`. The whole file is parsed at the first lookup and kept in memory for the life of the process. Measured here, at about 0.67 kB a job:

| Jobs in the file | Size | First lookup | Later lookups |
|---|---|---|---|
| 20,000 | 13.4 MB | 478 ms | 56 ms |
| 100,000 | 66.9 MB | over 2 s: `not_found ... unread` | 354 ms each |

- The 100,000 case added 488 MB of memory at its peak.
- With 20,000 jobs from this run, a lookup holds the journal's lock for 10 ms. `ended` takes that lock under the runner's lock.
- This is slow to arrive in normal use, but nothing stops it. REAL records may not be deleted (`CLAUDE.md` §5), so the answer is to rotate the file or read only its tail, not to prune.

### 7. Medium: outcomes are lost at an orderly shutdown and after one failed write
`host/served/realend.py` (journal not touched); `host/served/jobs.py:93-101`

- **Shutdown mid-Move:** the hub ends the motion itself but writes no outcome. Ran (hub process, TERM mid-Move): the file holds only `intent`, and the job reads `unknown` after the restart. `unknown` is allowed for a killed hub; here the hub knew.
- **Shutdown just after an end:** nothing flushes the writer, which is a daemon thread. Ran in a bare process that exits at once: outcome lost in 5 of 5 exits, even with a normal disk. The real hub takes longer to close, so its window is smaller; I did not measure it.
- **One failed write:** an outcome that meets a full disk once is never retried, even when later rows are saved. Ran (stub): `ended` with `unsaved` until the restart, `unknown` after it.

### 8. Low: hubs that share a state directory share the journal
`host/served/jobs.py:171`

- The path is plain `state_dir()/jobs.jsonl`. Other per-machine files go through `own_file`, and the rows do not name the machine. The docstring (`:16`) relies on "one hub writes the file"; I found nothing that enforces it.
- **Checked:** ran (stub), two journals on one file: hub A's running job reads `unknown` at hub B, and still does after it ended, because B reads the file once.
- Deployed SIM and REAL have separate state directories (`docs/entrypoints.md`), so this concerns development hubs.

### 9. Low: one undecodable byte hides all earlier history
`host/cal/calhist.py`, `read_log`

- A single invalid UTF-8 byte raises `UnicodeDecodeError` for the whole file, at every lookup. A bad JSON line is skipped; a bad byte is not.
- **Checked:** ran (stub). Together with finding 3 the user gets a plain `not_found`. NUL bytes at the tail are handled.

### 10. Low: smaller gaps
- `host/client/api.py:338`: the Python client drops the refusal's `job`, so a script cannot look up the Move that was refused (read).
- If the hub dies after a late intent landed but before its `refused` row, a Move whose sender was told "nothing was sent" reads `unknown` (ran, stub).
- Four lookups while the file's read hangs fill the four-thread read pool, and other reads wait up to 2 s (ran, stub: 1.99 s). Stop and Release are not affected.
- While an intent waits for the disk, `job --list` already shows that Move as `running` (ran, stub).
- On macOS `os.fsync` does not force the drive's own cache out, so "on disk" may not survive a power cut. The folder is not synced when the file is first created (read).
- `docs/architecture.md` lists where each record is written ("事件去處"); `jobs.jsonl` and the `job` verb are in no document (read).
- `jobs.py:44` calls `LIST_N` "the verb row's default"; the row has no default (read).

## Outside this branch
- `tests/test_rtrun_host_died.py` is unstable: 1 failure in 6 runs at the merge base.
- `tests/test_agentbench_coverage.py::test_every_agent_verb_is_placed_exactly_once` is red at the merge base too: `rec.auto` is missing from `evals/agentbench/coverage.py`.

## Tried, and it held
- **Intent before motion:** `realmove.start` is the only place that builds a Go, and it installs only after the append and fsync return. An unusable journal refuses the Move by name, and nothing is dispatched.
- **Stop:** no disk access and no lock held across one. Works with the journal's write hung (finding 2).
- **Release with a hung lookup:** ran at once (0.00 s and 0.02 s).
- **Locks:** always runner, then journal; I found no path in the other order (read).
- **Restart:** lookups after a restart send nothing. The id prefix is new at each process start.
- **Torn tail:** repaired by the next append; a torn line is left out of reads.
- **Ends that do get an outcome row:** arrival, Stop, park, park stopped half-way, fault, motor off, Release (what the row leaves out: finding 5).
- **Duplication:** the journal reuses `calhist.append_log`. I found no existing recorder that already does this job.
- **Merge:** clean with `origin/main` as fetched (6 commits ahead).

## Tests run (Linux container, no jobdesk, Python through `uv run`)
| What | Result |
|---|---|
| `test_move_jobs.py`, `test_verbs.py` | 43 passed |
| `test_move_jobs_emu.py`, `test_move_job_control_emu.py` | 2 and 1 passed |
| Acceptance `test_move_job_emu.py` | 7 of 7 passed. Item 4 fails when run as root, because root can write a read-only file; it passes without that privilege |
| 397 affected Python files, emulator files apart | 5151 passed, 9 failed (below) |
| 36 affected emulator files | 148 passed, 1 failed (`test_emu_stall`, below) |
| Four `control_*` node tests | 28 passed |
| `ruff check`, `ruff format --check` on the changed files | clean |

The 10 failures:
- **2 are the branch's:** finding 4.
- **5 fail at the merge base too:** `test_agentbench_coverage` (above), `test_deploy_scripts` (no `zsh` here), `test_affected`, `test_client_runs` and `test_delivery_version`. I did not look into the causes of the last three.
- **1 is unstable on both sides:** `test_rtrun_host_died` run alone, failed 1 in 6 at the merge base and 1 in 6 on the branch; it also failed in both larger branch runs, under load ("closed IPC socket" where it expects "exited unexpectedly").
- **1 is a timing check that this container misses on both sides:** `test_emu_stall` wants the emulator less than 2.0 s behind. Run alone, it missed that on the branch in 2 of 3 runs (2.5 s, 3.4 s) and at the merge base in 2 of 3 (2.5 s both times).
- **1 was my own doing:** `test_calib` met a probe file I was removing; it passes on a rerun.

## Not checked
- Real hardware, a real USB unplug, a guard trip mid-Move.
- macOS disk behaviour, and how a real disk that is slow or full behaves (I delayed or failed the append in code).
- `sim kind` mid-Move: it uses the same `demote` as finding 1 (read only).
- Rust tests: the branch does not touch `rtcore`. Mutants: the other session's.
