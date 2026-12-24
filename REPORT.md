**batch-1226 tools: four issues fixed (#1943, #1946, #1890, #1925), two need no commit (#1909 is on main already; #1853 has no patched release). Lint green; 335 of 336 reached test files green, the red one is red on the base too (#1957).**

Branch `cloud/batch-1226-tools`, four commits. `train-1225` landed on main while I worked (same tree as main 78ab059f6), so the branch sits on `origin/main`.

| issue | commit | cause | what holds it now |
|---|---|---|---|
| #1943 | 349fe6f77 | going down cleared the lease, not the store's power; the link counts as up again before the hello | `tests/control_reconnect_power.test.mjs`, on the page's own `build()` |
| #1946 | f979e68f3 | the CLI picks a handler by message type, so pause and resume went to the one that waits for a run's end | `tests/test_client_hub.py` (2 tests) |
| #1890 | 04f8f320f | `park --after` took the lease, and the idle park's own move gives way to any holder | `tests/test_keeper_winddown.py` on the emulated machine; `test_queued_lease.py`, `test_client_hub.py` |
| #1925 | cd0e8f072 | no import or string leads from a test to the Rust or the C | `tests/test_affected.py`, `tests/test_cloudgreen.py` |
| #1909 | none | fixed by "The timeout order test reads LINK_STALL_S from the file that holds it" (a2062848c on the train); the file passes, 3 tests | |
| #1853 | none | Pillow 13.0.0 is still the newest on PyPI and 13.1.0 is not out; the note of 12-24 on the issue stands | |

| check | result |
|---|---|
| `npm run lint` | rc 0 |
| `source.cloudgreen run`, 1 shard, base = the train | 336 files, 4812 tests, 335 files green; `test_deploy_scripts` and `test_fw_flash_cut` skip one test each here |
| node tests (`tests/*.test.mjs`) | 1356 passed, 0 failed |
| the new tests on the old code | red, but for the three #1925 cases that must select nothing on either |
| planted faults | 18 of 18 caught |

**#1946 on a live emulated hub**, the client that ran the routine killed: pause, a second pause and resume each answered in under 2 s.

**#1890, what I decided.** The verb table's `park` row has a new field, `unled`: with `after` the command takes no lease. Who may say it is almost unchanged: a page that leads, or another's bench hold, still refuses it. New: a lapsed lease no longer does, and stays with its holder. The CLI claims only while another page's lease is live (then no idle park is moving), so it still waits that lease out.

**What the jobdesk repo would need.** Nothing for this fault, as long as its release runs a `host.client` that has this commit and a hub that has it too; both halves are needed. One gap stays: a `park --after 20` that lands before the keeper's `--after 0` has started the park (the watchdog looks every 50 ms) turns the 0 into 20 s. jobdesk should say nothing when the task's own keeper ended normally, or read `host.park` first.

**#1925, what I decided.** `BUILDS` in `source/affected.py` names both builds, their sources, and the modules a test runs them through. I measured that list with a hook that records each start, on every file that reaches those modules at any distance and is not selected by name alone (742 of 858 files):
- 117 files started the real daemon; a Rust change selects all of them.
- Every file seen running the C core is selected by a C change. Four more only load the library (`test_calnext`, `test_ident_homing`, `test_montecarlo_camera`, `test_tracking`: no firmware call) and `test_imports` imports every module; those are not selected.
- 32b3033a2 selected 21 files, now 217, with the two that were red. 84 of the selected files start no daemon; together they took about 9.5 min of process time.
- `cloudgreen` no longer drops every verdict on a Rust or C change; it reads the same graph.

**Differs from the brief**
- `cloudgreen` ran with `--base origin/train-1225`: against main of that hour the branch reached all 858 files, the train's own included.
- The issue suggested distance 1 for a test that opens a session. I count a build as the module it is run through, as packages are counted, so the usual depth 2 applies.

**Not verified**
- Nothing ran on REAL, and jobdesk's own release was not run; a second client on the emulated hub stood in for it.
- `test_realpowerup_emu.py` holds only timing tests and was not run.
- A new test helper that starts the daemon some other way must be added to `BUILDS` by hand; a test only checks that the listed modules exist.
- `test_ident_validate` was still running without a firmware call after 110 s; I left it selected.
- `test_lane_place` (#1957) failed here in every run, base included, not only under load as its title says.

**Planted faults for a reviewer** (#1890 is the one that touches when the machine keeps power)

| fault | caught by |
|---|---|
| the row's `unled` dropped; `gives_lease` always true; `RealLive.command` returns True | `test_saying_how_long_the_hold_waits_takes_no_lease` |
| `leads` lets the wait past a live lease, or refuses it over a lapsed one | `test_the_wait_is_refused_while_another_page_leads_and_leaves_a_lapsed_lease_as_it_is` |
| `run_refusal` runs the wait under another page's live lease | `test_a_command_that_only_ends_something_does_not_reach_into_another_pages_lease` |
| the CLI always claims, or never does | `test_the_wait_of_the_idle_park_is_said_without_a_claim_unless_a_page_leads` |
| pause returns at once, or when progress moves; resume returns at once | `test_a_script_pause_returns_once_the_script_stands_and_a_resume_once_it_moves` |
| `builds` not used in `select`; a build counted one step farther | `test_a_change_to_the_daemon_or_the_c_core_selects_the_tests_that_run_it` |
