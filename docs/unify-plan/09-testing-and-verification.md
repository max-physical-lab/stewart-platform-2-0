# 09 統一計畫（P0 到 P5）的驗證、安全與上線

> **整合勘誤（2026-11-28，優先於本章其餘內容；見 [00-README](00-README.md)）**：本章只保留測試策略（§A）與待重驗清單（§D）；原 §B、§C 移到 10 與 00-README（00-R26）。引用 ID 時加檔案前綴（`09-V4`、`10-C2`）。

> 本檔是唯讀規劃產物：沒有改任何程式、沒有跑測試或建置、git 狀態不變；felix 上只下過唯讀指令（`ps`、`cat`、`launchctl list`、`ls`）。
> 輸入：02 到 08 各份設計；本檔把它們的驗證面、風險面、順序面合成一份，並補上衝突裁決。
> 證據標記：`path:line` ＝ 本次重新讀過的現況；`felix …` ＝ 本次在 felix 實跑的唯讀指令；`〔03 F14〕` 這類 ＝ 引自對應設計文件，**本次未重驗**（落地前由該步驟的 worker 先重驗，見第 D 節）。

---

## 0. 本次重新驗證的事實

| # | 事實 | 證據 |
|---|---|---|
| V1 | 合併閘 `npm run lint` 依序跑：ruff → tsc → **baseline_guard**（`.basedpyright/baseline.json` 必須是空的）→ closure-guard → basedpyright（只查相對 merge-base 改動的 `.py`；`--all` 才查全部）。原設計漏列 baseline 這一步。 | `tools/lint.sh:33-50`；`tools/baseline_guard.py:6-9` |
| V2 | closure-guard 的字面寫「約 155 檔」，設計實測 `closure()` 為 159 檔〔03 F14〕。字面在兩處寫死，會隨 import 增減而失真。 | `tools/lint.sh:18`；`tools/closure-guard.py:2`；roots 在 `tools/closure-guard.py:19`（`ROOTS` 元組；`:22` 是 `def git`） |
| V3 | `source/closure.py` 自己也在被簽章的 closure 內，**不准改**；closure-guard 只借它的 `_direct`。所以「`--count`」只能加在 `tools/closure-guard.py`，不能碰 `source/closure.py`。 | `tools/closure-guard.py:15-19` |
| V4 | `test:changed` ＝ 全部 node 測試 ＋ 距離 ≤ 1 的 pytest（預設 `-m 'not slow'`）；沒有全套。選檔靠測試檔內的 `SELECTED_BY`。 | `tools/test-changed.sh:2-12`；`pyproject.toml:43`；`tests/test_fwsend_pin.py:15` |
| V5 | pytest 三個 marker：`slow`（只有全套跑）、`golden`（依平台，缺 golden **失敗不跳過**）、`timing`（只認 oscar 時鐘，不上雲）。 | `pyproject.toml:44-47` |
| V6 | `tools/run.sh` 從 oscar 發出預設送 felix、felix 滿就在 felix 排隊、不回 oscar；dirty tree 以快照 commit 送；**呼叫端環境變數不轉發**（要 `env FOO=1 cmd`）；`--dry` 只印去處。 | `tools/run.sh:14-25` |
| V7 | 軌跡雜湊 `vision.simhash` 現在**只有 Balance**（一個 seeded、powered 的 `Live`，跑 2 s），只有 `--camera` 旗標，沒有 `--mode`。`host.perfab` 比兩個 checkout 的每 session 結尾 digest 與速度。 | `vision/simhash.py:1-8,51-52`；`host/perfab.py:1-14` |
| V8 | 「real 路徑不得載入 mujoco／coal」的守衛現在只管 4 個模組。 | `tests/test_real_no_sim_imports.py:10` |
| V9 | `tests/test_repo_rules.py` 的 300 行規則只掃 `.py .js .mjs .c .h`（**不含 `.sh`**）；`OVER` 現在是空 dict，語意是「只准縮、不准長」。現有最大的 `.sh` 是 `tools/cloud-lib.sh` 296 行，所以把 `.sh` 納入現在不會失敗。 | `tests/test_repo_rules.py:23,42`；`git ls-files '*.sh' \| xargs wc -l` |
| V10 | 熱檔現況行數：`host/served/reallive.py` 288、`host/served/realsession.py` 269、`web/control/main.js` **300（已在上限）**、`host/live.py` **300（已在上限）**、`ident/calfile.py` 211、`vision/camd.py` 217、`host/served/realcmd.py` 97、`host/served/realframe.py` 81。`host/verbs.py`、`host/paths.py`、`host/safety/powerrules.py`、`deploy/`、`tests/test_single_source.py` **都還不存在**。 | `wc -l`、`ls`（本次） |
| V11 | emu 測試台在：`tests/realws.py:51 emu_server(booted=…)`；安全測試 `tests/test_real_safety.py`（10 個測試）、`test_link_*`、`test_g474c_*`（C 核心 co-sim）都在。 | `tests/realws.py:51`；`grep -c` ；`ls tests` |
| V12 | F5 速度：C 韌體 `FW_F5_RPM = 3000`，Python 模型是 2500（歷史上為了追 F5 卡死試過 2500）。這是 P2 影子要誠實標示的「未建模差」。 | `firmware/g474/core/fw_cfg.h:116`；Python 側 `tests/test_rpm_cap.py:25`（`F5_RPM_MAX == 2500`，本次核對） |
| V13 | 硬體規則（引自 1.0）：42D 進 bus-off **不會自己恢復**，只能斷再上 24 V；馬達 power-cycle 後控制器必須重開機；高傾角絕不斷電（1.0 實砸：pitch 23°，z140 → z75）；用完＝home → 降落位 → 斷電；燒韌體前先降落。 | `docs/hardware/lessons-from-1.0.md:12-13,52-53` |
| V14 | 實機啟動規則：第一步動作 ±2° 曲柄、1 s、手放在電源上；順序 `status` → `power enable` → `mode hold` → `power stop` → `power enable`；console 在傾角 > 5° 或姿態未知時**拒絕 release**；`CONFIG` 只在 `off`/`booting` 被接受，通電中的 G474 握著另一個 CRC 時 host 不連。 | `docs/bringup.md:18,127,147` |
| V15 | 現行 `calib` 的 gate：`real:` 拒絕 placeholder／identity，除非 `meta.signed_off` 是**布林 true**（`"yes"` 被拒）。這是 P0 DV5 要「刻意翻轉」的測試。 | `tests/test_calib.py:100-109`；`docs/bringup.md:127` |
| V16 | `CalFile` 的 `measured` 處理：`sorted({*meta.get("measured", []), *keys})`。felix 現存檔的 `meta.measured` 是布林 `false`，迭代布林會丟 `TypeError`，所以 P0.2 要在匯入時正規化。 | `ident/calfile.py:175-179`；felix 實查：`~/tmp/sp2/calibration.current.json` 內 `"measured": false`（`grep -o`，本次） |
| V17 | **felix 即時狀態（本次 2026-11-28 實查；pid 逐一以 `ps -axo` 核對，全部在場）**：<br>• legs daemon pid 18708（`~/tmp/sp2/z-wt/.venv`，`--machine real:/dev/cu.usbmodem11301 --bind 100.118.39.104 --port 8740`，已跑約 11 h）<br>• camd pid 94302（`board-wt`）、camsrv pid 65180（主 repo venv）、skiplanding pid 93979（`board-wt`）<br>• **stamp-day 的 `stages.py run assets` lane（pid 39508／42291，建 HEAD `3ba6e417`）已跑約 1 h 40 min（再查 `ps` etime 01:40:01，pid 42291 的 `tools/stages.py run assets`）仍未結束**<br>• `launchctl list` 只有 `com.stewart2.twin`（pid 52436，**last exit 1**）<br>• G474：`state=fault`、`drives=off,off,off,off,off,off`、六條腿全是「no reply 3× 150 ms」；`fw=0xB191721E`、`cfg=0xA2CE028C expect=0xA2CE028C` | felix：`ps -axo pid,etime,command`、`cat ~/tmp/sp2/ctl/status.txt`、`launchctl list` |
| V18 | `com.butler.stewart`（1.0 的服務）不在 felix 的 `launchctl list`，所以沒載入；U10 只是清潔工作，不擋任何事。 | felix `launchctl list \| grep -E "stewart\|sp2"` |
| V19 | 現行入口文件已寫明：8740 是 `host.legs.daemon`，felix 自 2026-11-28 起從 `~/tmp/sp2/z-wt`（bench-108）跑它，以 `lg start` 啟動；更新流程是 fetch／merge → `lg quit` → `nohup lg start`。 | `docs/entrypoints.md:25,51` |

**本次核對的「計畫新增」清單（repo 現不存在，全部為新建，不是既有檔）**：`tests/test_single_source.py`、`tests/test_crankrig_emu.py`、`tests/test_playground_emu.py`、`tests/test_sim_lease.py`、`tests/test_calstore.py`、`tests/test_calsign.py`、`tests/test_legs_calstore.py`、`tests/test_rezero_reconcile.py`、`tests/test_ident_latency.py`、`tests/test_simhash.py`、`tests/test_entrypoints.py`、`tests/test_paths.py`、`tests/test_server_check.py`、`tests/test_deploy_*.py`、`tests/test_real_modes_emu.py`、`tests/fixtures/playground_msgs.json`、`tests/test_bench_jog_guard.py`、`tests/test_bench_stop_all.py`；`tests/test_host_save_keeps_every_bringup_section`（P0.1，無此函式）。`tests/test_legs_protocol.py` 存在但**無** `test_legs_protocol` 函式。計畫新增模組：`host/shadow/`、`host/crankrig/`、`host/verbs.py`、`host/verbtable.py`、`host/routetable.py`、`host/paths.py`、`host/safety/powerrules.py`、`host/tapes/tape.py`、`host/tapes/tapestat.py`、`host/calverbs.py`、`host/safety/modegate.py`、`host/served/realrig.py`、`host/served/realstops.py`、`host/served/realdrive.py`、`host/safety/powerview.py`、`vision/camproxy.py`；計畫新增入口：`deploy/`、`deploy/endpoints.json`、`deploy-felix.sh`、`/api/deploy`、`host.server --check`、`host.server --rig`、`--stage-max`、`--camera emu`（現況只有 `sim|usb:|video:`，見 `host/server.py:125`）、`npm run shadowfloor`、`calcli`、`calimport`、`closure-guard.py --count`。**現存、已核對**：`host/legs/gap.py`、`host/legs/runstat.py`、`host/legs/frf.py`、`tests/test_ident_skipwatch.py`（`ident.skiplanding`）、`tests/test_legs_record.py`、`tests/test_closure_guard.py`、`tests/test_rpm_cap.py`。
**由 V17 推出（未驗證的推論）**：六條腿都不回應，24 V 驅動電源很可能是關的。若是，依 V13，cutover 時第一次通電的順序必須是「使用者開 24 V → 在 `off` 狀態下 reset 或重新 CONFIG G474 → 才允許任何 Enable」。這一點在 H1a 閘裡寫死（B1 節），推論本身要在 cutover 當天用 `status` 實證，不可預設為真。

**由 V17 推出的排程後果**：stamp-day lane 還在跑，P1.10（平台 rig）、P4.2c、P2 的 floor 都依賴它產出的 108.6 mm 資產。**不另開第二個 build**，等它綠。

---

## A. 測試與驗證策略

### A1. 驗證分層

| 層 | 內容 | 在哪 | 成本 | 誰觸發 |
|---|---|---|---|---|
| T0 靜態 | `npm run lint`（ruff、tsc、baseline_guard、closure-guard、basedpyright；**closure-guard 必須回報 0 個 closure 檔被動到**）、`tests/test_repo_rules.py`（300 行） | oscar（輕） | 秒 | 每個 commit |
| T1 純函式 | 不載入模擬堆疊的 pytest；node 測試（`sh tools/node-test.sh`） | pytest 經 `test:changed` 在 felix；node 在 oscar | < 10 s | 每個 commit |
| T2 emu 整合 | `realws.emu_server`（C 核心 emulator ＋ plant ＋ 故障注入） | felix lane：`sh tools/run.sh -m <GB> <n> …` | 20–120 s／檔 | `test:changed`（距離 ≤ 1）；階段末跑 A4 的命名套件 |
| T3 scratch hub 浸泡 | felix 的 scratch 埠起一個 emu `host.server`，由 `host.client` 與使用者瀏覽器同時操作 | felix | 分鐘 | 每個硬體閘之前 |
| T4 擬真度 | key parity、影子雜訊底、離線重播、注入校正誤差後的復原 | felix lane | 分鐘 | P2／P3／P5 驗收 |
| T5 硬體 | B1 的 H 閘 | felix ＋使用者在場 | — | 使用者 |

**鐵則**：任何步驟要進 T5，必須先在**即將部署的那個 sha** 上通過它的 T2 套件與一次 T3 浸泡。

### A2. 合併閘（每個 commit）

每個 `P#.#` 恰為一個 commit，立刻 `git push`（CLAUDE.md 鐵律 8）。閘本身不變：

1. `npm run lint`，且 closure-guard 回報 0 個 closure 檔被觸碰。
2. `npm run test:changed`。
3. `tests/test_repo_rules.py`（300 行；P4.5 起也掃 `.sh`）。

不跑全套 `npm test`（CLAUDE.md 鐵律 8）。在閘之上，每步再加以下門檻，**新命中一律修掉、不塞 baseline**（`tools/baseline_guard.py:1-2,9`）：

| 代號 | 規則 |
|---|---|
| G+1 hash | 宣稱「行為不變」的步驟必須附 A6 的雜湊比對，兩個 digest 寫進 commit message |
| G+2 real 路徑 | 新增在 real 路徑上的模組，**在讓它通過的同一個 commit** 加進 `tests/test_real_no_sim_imports.py:10` 的 `MODULES`（V8）。P2、P3、P5 各自列出自己的 |
| G+3 單一真相 | `tests/test_single_source.py`（A3.0）的 `KNOWN` 不得新增；每步要移除它排定移除的項目 |
| G+4 宣告的行為變更 | 刻意改行為的步驟，commit message 要寫出變更並列出翻轉的測試；不做雜湊比對。已知案例：P1.1 sim release 守衛、P1.3 sim release 改為 lease 管、P1.4 無模式移動、P0.4 DV5（沒有 `signed_off` 的舊檔被拒）、P4.3c `command()` 保留最後一筆樣本 |

### A3. 每條工作線的測試

#### A3.0 橫切測試（新增；對應目標 6「單一真相」）

| 測試 | 斷言 | 落地 |
|---|---|---|
| `tests/test_single_source.py` | 每個「真相來源」表（02）的列各一條 AST／grep 規則：<br>• `TURN =` 只有 1 處<br>• `^MODES =` 只在 `modereg`<br>• `ACTIONS = ("enable"` 只在 `wiremsg`<br>• `web/` 沒有 `const CAN`<br>• `calibration_sha` 只定義一處<br>• `th_q`／`theta_of` 一處<br>• `0.75 *` 一處<br>• `lambda sp: plan_path` 一處<br>• `KFSpec()` 一處<br>• `FIRST_SCALE`／`RUNG =` 一處<br>• felix／oscar 的 IP 字面值只在 `deploy/endpoints.json`<br>`KNOWN = {規則: "removed by P#.#"}` **只准縮**，寫法同 `tests/test_repo_rules.py:23,46-50` 的 `OVER`（「長了、縮了都要改數字，回到門檻下就刪條目」） | M0 第一個 commit，`KNOWN` 先收錄所有現存重複 |
| `tests/test_verbs_parity.py` | 測試名與斷言以 12 §6 為準：`host/verbtable.py` 的 `VERBS` 每列有 `cli`，或 `cli=None` 時有 `cli_why`；CLI 範例來回一致；每條 HTTP 路由在 `ROUTES`；每個 hint 可解析；`add_parser(` 只在 `host/client/cli.py`（`data-verb` 的 DOM 檢查在 `tests/control_verbs.test.mjs`） | P1.2／P1.3／P1.4／P1.5b（12 §6）；新列自動涵蓋 |
| `tests/fixtures/playground_msgs.json` | 一份訊息清單，同時給 node 測試與 `test_playground_emu.py` 用（GUI 與 agent 不會分岔）；P3.8 加 `cal.*`、P5.5 加 `mode{secs…}` | P1.6 |
| `tests/test_entrypoints.py` | 監聽埠與序列埠 owner 的登記 ＝ `deploy/endpoints.json`；文件裡寫的路徑都存在 | P4.5 |

**步驟 V-1：建立 `tests/test_single_source.py`**（＝10-X1；步驟卡以 10 §10.1 為準，本節保留測試內容。規則來源是 02 §5 真相表＋ 12 目錄＋ 00-README，不只 02）

- 檔案：新增 `tests/test_single_source.py`（≤ 300 行；規則用表格驅動，每條規則一個小函式或一個 `RULES` 列）。
- 函式：`RULES: dict[str, Rule]`（`Rule = (pattern|ast_check, allowed_files)`）、`KNOWN: dict[str, str]`、`def _hits(rule)`、`def test_every_rule_holds_except_known()`、`def test_known_only_shrinks()`（照 `tests/test_repo_rules.py:46-50` 的三段式：新增失敗、修好卻沒刪條目失敗、數字變了失敗）。
- 行為：用 `git ls-files` 取檔（照 `tests/test_repo_rules.py:32-34` 的 `tracked()` 寫法）；`SELECTED_BY = ("*.py", "*.js", "*.mjs")`（和 `tests/test_repo_rules.py:19` 同一個理由：整個 repo 任何一檔改動都該選到它）。
- 測試：`test_every_rule_holds_except_known`、`test_known_only_shrinks`、`test_each_rule_has_a_known_owner_step`（`KNOWN` 的值必須符合 `^removed by P\d\.\d+` ）。
- 驗收：M0 結束時 `KNOWN` 條目數 ＝ 02 的「removed_copies」欄總數（寫進 commit message）；之後每個 phase 結束，條目數單調不增，最後 P5.9 時 `KNOWN == {}`。
- commit 邊界：單獨一個 commit，不改任何其他檔。
- 回滾：`git revert`（純新增測試）。

#### A3.1 P0：校正完整性（03）

- **新增**：
  - `test_calstore.py`：8 個測試（03 §4 P0.1），含兩行程 flock 測試（100 次寫入）與 `ForeignWrite` 情形
  - `test_ident_calstore.py`：4 個
  - `test_rezero_reconcile.py`：4 個 CRC 分支，加 `hold_enable`
  - `test_calsign.py`：7 個，加 3 個幾何測試
  - `test_legs_calstore.py`：5 個
  - `test_calimport.py`：3 個
  - `test_measured_bool_normalised`（本次補上的缺口）：felix 的 `meta.measured` 是布林 `false`，`ident/calfile.py:176` 會對它做 `{*…}` 展開而丟錯（V16）。
- **修改**：
  - `tests/test_calib.py:100-109`：刻意翻轉（DV5；沒有 `signed_off` 的舊檔被拒、`"yes"` 仍被拒）
  - `tests/test_calib.py:115-128`（`test_save_is_atomic_…`）：檔案列表現在會多出 `.lock`、`.history`
  - `tests/test_calib.py:9`（`GOOD` fixture；原寫 72-84 是 gate 測試本體）：fixture 加 `signed_off`
  - `tests/test_ident_hostcalib.py:89-105`
  - `tests/test_rezero.py`：rev +2、加 rollback 測試
  - `tests/test_g474c_app.py:22`：`TURN` 改 import 單一來源（目前在這裡 `TURN = 2 * np.pi / 16` 又定義一次，這就是 `test_single_source` 的 `TURN =` 規則要消掉的重複）
- **emu 套件 EA-P0**：`sh tools/run.sh -m 3 1 uv run pytest -q tests/test_rezero.py tests/test_rezero_reconcile.py tests/test_calstore.py tests/test_calsign.py tests/test_legs_calstore.py`（其中 `test_rezero_reconcile`、`test_calstore`、`test_calsign`、`test_legs_calstore` 為 A3.1 新增檔，落地前不存在，此指令現在跑不起來）；另手動跑一次 `test_legs_emu.py -m ''`（它是 slow）；再加 03 §6 的浸泡：20 次 trim（其中 10 次超出 `MAX_ZERO`）、5 次 zero、2 次 current 寫入。
  - 通過：rev 恰好增加「寫入次數」；非 host 的 key 逐位元組不變。
- **量測**：felix 上 `calstore.update` 的 p99 ≤ 40 ms（它在 200 Hz tick 之間執行，而 G474 在 250 ms 沒收到 host 訊息後就停機〔03 R1〕；40 ms 約是該預算的 16 %）。

#### A3.2 P1：一個 owner、一張 verb 表（04）

- **新增**：
  - `test_powerrules.py`：表格驅動，kind {sim, emu, real} × rig {platform, crank-level}；加 `test_state_sets_match_the_python_firmware_model`，把複製過來的狀態集合釘在**被簽章 closure 凍結**的 `fwpower` 上
  - `test_verbs.py`：衍生政策 ＝ 舊的字面集合 ＋ 已宣告的差異
  - `test_sim_lease.py`、`test_modegate.py`、`test_playground_emu.py`、`test_crankrig_emu.py`（11 個情境，slow）、`test_owner.py`
  - node：`control_lease`、`control_modebar`、`control_power`、`control_bench`
- **修改**：
  - `tests/test_real_live.py:45`（目前已過期）與 `:63-74`、`:78-91`（claim／lease 與 hello／frame key 對等）
  - `tests/test_page_contract.py:19-25,63-68`（`HELLO_NUMBERS`／`HELLO_PRESENT`）
  - `tests/test_real_safety.py`：加「certify 期間按 Stop 會作廢 start」（DV6）
  - `tests/test_realsession_safety.py`：runner 死亡、受保護的 `release_retry`、open 洩漏
  - `tests/test_link_hostsafety.py`：**先寫 Q2 的重現**（對一個 booting、drive 已 ON 的 G474 送 CONFIG）。它若失敗，就是**安全缺口**：立即回報使用者、並在 P1.1 修掉，不排進後面。
- **搬移**：`tests/test_legs_pure.py`、`tests/test_legs_record.py` 的 import 改為 `host.crankrig.*`。
- **刪除（P1.8）**：
  - `tests/test_legs_emu.py`、`tests/test_legs_signals.py`——它們在 `test_crankrig_emu.py` 的對應測試必須**先綠**
  - `tests/test_realsession_safety.py:79-140`（訊號覆蓋留在 `test_real_signals.py`）
  - `tests/test_link_hostsafety.py:246-258`（console 傳 leg／force 的測試，被 verbs 版取代）
  - `tests/test_real_move.py:50-56`（`/zmove.html` 頁面測試）改成 Z 工具測試
- **EA-P1**（E2）：
  - `sh tools/run.sh 2 uv run pytest -q tests/test_real_{live,server,safety,client,move,signals}.py tests/test_playground_emu.py tests/test_sim_lease.py`（後兩者為 P1 新增，現不存在）
  - `sh tools/run.sh 2 uv run pytest -q -m '' tests/test_crankrig_emu.py`（P1 新增，現不存在）
  - **flake 檢查**：`test_real_client` 在同一個 lane 內連跑 10 次，10 次都過。
- **EA-P1-soak**（E3）：
  - felix 上起 scratch hub：`host.server 8739 <tailnet> --machine emu --rig platform`（`--rig` 現不存在於 `host/server.py`，P1 新增），再來 `--rig crank-level`。
  - P1.10 的步驟 9–12 透過 `host.client` 播 3 遍，使用者同時操作 playground。
  - 通過：(1) 沒有非預期拒絕；(2) agent 在背景分頁接管 ≤ 6 s；(3) legs 迴圈 p99 ≤ 7.5 ms、60 s 內 overrun ≤ 1 %；(4) frame 建構 p99 增加 ≤ 0.2 ms（`SP2_LOCAL=1 sh tools/rtf.sh`，felix 安靜時量；先等 V17 的 stamp lane 結束）。

#### A3.3 P2：影子孿生（05）

- **新增**：
  - 純函式：`test_shadow_wiretap`、`test_link_tap`、`test_shadow_speed`（釘 `FW_F5_RPM = 3000`，`firmware/g474/core/fw_cfg.h:116`）、`test_shadow_events`、`test_shadow_metrics`、`test_tapestat`
  - `test_shadow_engine.py`（lane n=2）：含 `test_sign_of_zero`、「同一台機器的殘差 < 1e-4 rad」
  - `test_shadow_emu.py`（lane n=3；floor 測試帶 `timing`）：
    - 零假設殘差在 floor 內；**floor 資產缺失 ＝ 失敗**
    - 粗糙 plant 高於門檻
    - 故障 `trip`、`frozen_f5`、`mute` 各自在 1.0 link-s 內進 drift 或 lost
    - rezero 不產生假 drift
    - `off` 後 tap 卸除
  - `test_shadow_replay.py`、`test_realrun_recent.py`
  - node：`control_ghost` 第二個實例、`control_legbars`、`control_phone`、`control_shadow`
- **修改**：`tests/test_real_scripts.py:116-119`（`extra.sent` 改由 `Recorder` 取，`meta.wire` 為新）。
- **golden**：`host.legs.gap` 在 fixture 上的輸出，**在 P2.4a 之前先抓**；搬移後必須逐位元組相同。
- **G+2**：P2 新增的 real 路徑模組（`host.shadow.wiretap` 等）在讓它們通過 import 守衛的 commit 加進 `MODULES`。
- **EA-P2**：上述套件 ＋ `npm run shadowfloor`（P2 新增 script，`package.json` 現無；寫 `web/assets/shadow_floor.json`）＋ 成本 A/B：
  - ABAB、4×120 s、emu、scale 1.0
  - 開影子後 tick p99 增加 ≤ 10 %；只開 tap 時 ≤ 2 %
  - `coverage ≥ 0.8`
  - 子行程 RSS 用 `/usr/bin/time -l` 量，量到的值才是 `-m`（坑：`lane-underdeclared`）

#### A3.4 P3：校正與視覺（06）

- **新增**：
  - `test_camd.py`（7 個）、`test_camd_uds.py`、`test_camproxy.py`
  - `test_remote_sensor.py`（5 個）
  - `test_visionimport.py`：匯入只回報；yaw −120.4° 的檔案 `twin_suspect` 為真；來源 sha 不變
  - `test_calverbs_emu.py`（8 個）、`test_calverbs_pure.py`
  - `test_boardrec_emu.py`（3 個加 e2e）
  - `test_skiprule.py`（4 個）、`test_skipmonitor_emu.py`（4 個）
  - `test_applied.py`（5 個）、`tests/test_ident_latency.py::test_estimate_uses_trim`（新增檔，現不存在）
  - node：`control_calibrate`、`control_calibrate_stream`
- **搬移**：camd 的測試從 `test_ident_boardcal.py` 搬到 `test_camd.py`；兩個 skiplanding 測試搬到 `test_skiprule.py` 與 `test_skipmonitor.py`。
- **刪除**：`tests/test_ident_boardcal.py` 的 `test_the_zero_commands_carry_legsd_sign`（存在，已核對）。
- **行為保持**：
  - `test_selfcal_finds_the_zero_with_nothing_trusted` 的容差不放寬：z < 0.1°、rms < 0.1 px、sd < 0.05°（`tests/test_ident_boardcal.py:52-61`）
  - `Anchor` 抽出後 `tests/test_vision_sensor.py` 一字不改仍綠
- **EA-P3 關鍵 e2e**：`test_board_flow_recovers_injected_zero_error`：
  - 注入 δ = [+1.2, −0.8, 0.5, 0, −1.5, 0.9]°
  - 依序跑 `cal board-record` → `cal fit selfcal` → `cal zero --source board`
  - 通過：還原誤差 ≤ δ ± 0.05°；apply 之後讀回值與 emu 真值差 ≤ 0.1°
- **EA-P3 手動 emu**：06 §P3.5 的步驟，**只經 `host.client`** 走完。
- **G+2**：`vision.camproxy`（若在 hub 行程內）與 `host.calverbs` 進 `MODULES`。

#### A3.5 P4：紀錄、部署、文件（07）

- **新增**：
  - `test_paths.py`：含 `test_no_felix_literal_in_code`（現況 9 處，目標 0）
  - `test_server_check.py`：第一個測試 monkeypatch `SerialTransport`，一旦被建構就丟錯，藉此證明 `--check` 不會開序列埠
  - `test_deploy_info.py`、`test_deploy_gate.py`
  - `test_deploy_scripts.py`：含靜態測試——real 分支裡 gate 呼叫在每個 `kickstart` 之前
  - `test_tape.py`（從 `test_legs_record.py` 搬來）加 4 個
  - `test_ident_from_tape.py`（逐位元來回，`equal_nan`）、`test_tape_export.py`、`test_sp2migrate.py`、`test_entrypoints.py`、`test_bench_jog_guard.py`、`test_bench_stop_all.py`
  - hw-console：原子寫、兩個 index 寫入者、index 內 schema 錯誤的條目、`?vs=` 保留在 URL
  - node：`replay_kinds`、`replay_compare`
- **逐位元組檢查**：
  - `tests/test_legs_record.py::test_run_writer_lines_are_byte_identical_to_the_old_format` 保留
  - `document(Run.from_tape(tape))` ＝ 已存檔的 doc
  - `test_legs_protocol` 的 FRF 仍逐位元相同
- **EA-P4**：emu 錄製來回 `host.client run excite --record emu-p4-check`：兩個檔都寫出；tape ＝ Run；3 次錄製後 tick p99 增加 ≤ 1 %。
- **遷移驗收**（在 felix、cutover 之後）：163 份 tape、102 份 link 檔、1 份 zero 檔、`mismatches == 0`、`tape.read` 拋 0 個例外。

#### A3.6 P5：實機上的模式（08）

- **新增**：
  - `test_modectx`、`test_realsensor`、`test_real_camera_fault_emu`、`test_emucam`
  - `test_modegate`（8 列，含 felix 那份扁平校正檔、曲柄 108.6 對 68.8）、`test_ladder`（5 個；emu 證據永遠不開真實階段）、`test_modeframe`、`test_aims`
  - `test_real_modes_emu`：6 個情境，S1 與 S2 在 emu
  - `test_offtick_wall`：`_call` 在 1 ms 內返回；過期、陳舊、worker 死亡三種
  - `test_real_catch_emu`、`test_real_return_emu`、`test_real_rally_emu`、`test_hold_export`
  - node：`preflight.test.mjs`，斷言模組內**沒有規則常數**
- **搬移**：`tests/test_real_emu.py:81-92` 的 Balance 檢查（保持→上行鏈路掉→安全停止）搬到 `test_real_modes_emu.py`，數字不變：1 mm、0.3°。
- **刪除**：`{type:record}` 相關測試（D13）。
- **相對驗收**（先量 sim 基準）：
  - Catch（emu）：接住數 ≥ sim − 1／5 次投擲
  - Return：≥ 3 次擊球落在 300 mm 內
  - Rally：連續 ≥ 3 次（emu）

### A4. 命名的 emu 驗收套件（每個里程碑前跑）

指令一律從 oscar 以 `sh tools/run.sh [-m GB] n …` 發出，會被放到 felix（V6）。`-m` 用量到的 RSS：第一次跑用 `/usr/bin/time -l` 量，**不猜**。

| 套件 | 內容 | 是誰的閘 |
|---|---|---|
| EA-P0 | A3.1 ＋ 20 次 trim 浸泡 | M1（P0 合併） |
| EA-P1 | E2 檔案 ＋ `test_crankrig_emu` 以 `-m ''` | M2 |
| EA-P1-soak | E3，每個 rig 3 遍 runbook | P1.10 |
| EA-RC | **候選發佈**：在 `deploy-felix.sh real <sha>` 要部署的**那個 sha**上跑 EA-P0、EA-P1、EA-P1-soak；`host.server --check --machine real:/dev/null` 必須回報預期的問題（`host/server.py` 現無 `--check`，P4 新增）；`/api/deploy` 有回應（現無此路由，P4 新增） | 每一次 real 部署 |
| EA-P2 | A3.3 ＋ floor ＋ 成本 A/B | P2.9 |
| EA-P3 | A3.4 ＋ e2e ＋ emu FakeCamd skip-apply ＋ 「點 Calibrate 跑一輪」重現 CLI 的 store 修訂序列 | P3.10 |
| EA-P4 | 紀錄來回、`deploy-felix.sh sim` 連跑兩次（第二次 ≤ 5 分鐘）、備份 dry run（第二遍 0 個檔） | P4.2c／d、P4.4 |
| EA-P5-Sk | 階段 k：對應的 `test_real_*_emu` ＋ 手動 `host.client mode …` 於 `--machine emu --camera emu`、playground 在看；頁面與 client 顯示相同的 `readiness.rev` | H-Sk |

**scratch 埠**：8711 與 8739 在 `deploy/endpoints.json` 保留為 `scratch1`、`scratch2`（P4.1a，07 §8.2）。現在 8711（07 P4.3d）與 8739（04 E3）都是臨時挑的。

### A5. sim 對 real 的擬真度檢查

| ID | 檢查 | 方法 | 通過 |
|---|---|---|---|
| FD-1 | wire key 對等 | `tests/test_real_live.py:78-91` 與 `test_page_contract`：sim 與 real 的 frame／hello 只差已宣告的集合；`wire.check(hello, frame, robot) == []` 兩邊皆是 | 完全相同 |
| FD-2 | 規則對等 | `test_powerrules`：同一個 `View` 在 sim 與 emu 給出同一個代碼（只存在於單邊的代碼除外） | 完全相同 |
| FD-3 | 指令對等 | 同一份訊息 fixture（A3.0）餵 sim 與 emu | 結果相同 |
| FD-4 | 韌體鏡像對 C 核心 | 既有 `test_g474c_cosim.py`；P2 把 F5 速度差（Python 2500 對 C 3000 RPM，V12）與 `FW_SLEW` 記為具名的未建模項 | floor 是 `separable`：粗糙殘差 ≥ 2× 門檻；否則**回報使用者，不調參** |
| FD-5 | 影子零假設 floor | P2.4c 的 `floor.py`；門檻 ＝ 3 × floor 的 p95 | 量到並寫進資產 |
| FD-6 | 離線重播真實紀錄 | P2.7 於 felix 平台 rig 的原始 log；crank-level 的 log 要 P2.8（U-P2-1） | 即時與離線視窗 rms 差 ≤ 10 % |
| FD-7 | 校正復原 | EA-P3 e2e；P3.9 延遲 trim；未 trim 的偏差寫進 `docs/simulation.md` | δ ± 0.05° |
| FD-8 | 幾何 | P0.6 `check_geom`：校正蓋章 crank 108.6、rig 是 68.8 時被拒。oscar 的 `web/assets/rig.json` 現在是 68.8〔03 F18〕 | 被拒 |
| FD-9 | 證據分離 | `ladder.emu.json` 對 `ladder.json`（P5.4） | emu 證據永不開真實階段 |

### A6. 重構「沒有改變任何東西」的檢查

兩個 checkout（base 與 head）在**同一台機器（felix）**上各跑：`sh tools/run.sh -m 1 1 uv run python -m vision.simhash [--mode M]`。hex 相同才算通過，兩個 digest 寫進 commit message。

**把 P5.0（`simhash --mode balance|catch|return|rally`）提前到 M0。** P1.4、P2.3、P3.3、P5.1 都需要整個模式的 digest，而現有工具只覆蓋 Balance（V7）。`balance` 路徑必須逐位元重現舊 digest。

**步驟 V-2：`vision/simhash.py --mode`**（＝10-X2＝P5.0）

- 檔案：改 `vision/simhash.py`（現 59 行；引數解析在 `vision/simhash.py:51-52`，只有 `--camera`）。加 `--mode`，預設 `balance`。
- 行為：每個模式用同一個 seeded、powered 的 `Live`，進該模式、跑固定秒數、digest 涵蓋每個相機 frame 的 `(t, ready, px, d_px)` 與結尾的 cranks、球位。`balance` 路徑的位元組序與現行完全相同。
- 測試：`tests/test_simhash.py`（若不存在則新增）：`test_balance_digest_is_the_recorded_golden`（`golden` marker，缺 golden 失敗不跳過，V5）、`test_modes_have_different_digests`、`test_same_mode_twice_is_equal`。
- 驗收：在 M0 的 head 與 base 上，`--mode balance` 的 digest ＝ 提前前的舊 digest；四個模式的基準 digest 錄進 commit message，後續步驟拿它比。
- commit 邊界：單獨一個 commit。
- 回滾：`git revert`。

| 步驟 | 宣稱 | 檢查 |
|---|---|---|
| P0.1 | `calib.save` 後非 host 的 key 不被動 | 正規化子文件逐位元組相同（`test_host_save_keeps_every_bringup_section`） |
| P1.2 | 衍生政策 ＝ 舊政策 | 字面集合快照 ＋ DELIBERATE 差異清單 |
| P1.4 | `Motion.plan` 接縫不改 `move()` | simhash 4 個模式 ＋ `host.perfab <base>` 結尾 digest 相同 |
| P1.7 | `minjerk` → `plan.min_jerk(u)[0]` | 固定指令下 legs 執行的軌跡位元組相同（`test_legs_pure`） |
| P2.2 | 移除 `sent_log` | emu 腳本上 `extra.sent` 等於舊值 |
| P2.4a、P4.3c | `runstat` → `tapestat` | gap golden 逐位元組相同；`runstat.stat is tapestat.stat` |
| P3.1 | `Still` 改成 q | selfcal 數字相同 |
| P3.3 | 抽出 `Anchor` | `tests/test_vision_sensor.py` 不改 |
| P4.3b、P4.3d | tape writer、`from_tape` | 位元組相等、逐位元來回 |
| P5.1 | `ModeContext`／`automodes.build(ctx)` | 4 個 simhash digest ＝ P5.0 的；一個 glide lambda；一個 `KFSpec()` |
| 任何碰 `space/` 的改動 | 計畫內沒有 | `space.wallab`；若會改變 `motion_space.json`，`SEARCH` 加一再跑 `npm run space`（CLAUDE.md 坑列） |

### A7. 審查 agent

遵守專案規則（CLAUDE.md 鐵律 8 的 `phased` 審查、memory「model-tiering」：只用 Sonnet 或 Haiku）。

| Agent | 模型 | 觸發 | 範圍 | 產出 |
|---|---|---|---|---|
| 安全審查 | Sonnet | 合併任何碰到 `powerrules`、`powerview`、`realcmd`、`reallive`／`realdrive`／`realstops`、`realrun`、`rezero`、`realmachine`、`calstore`、`calsign`、`deploygate`、`deploy-felix.sh`、`offtick` wall、`realsensor`、`boardrec`、`skipmonitor` 的 diff 之後 | 該 diff，加上重讀引用的不變式：<br>• Stop 免費、永不排隊<br>• Release 永不由 watchdog 發出<br>• 除 enable 外每個電源動作結束於 Hold<br>• 跳變守衛 2° 與 3°<br>• 動作前先 certify<br>• CONFIG 只在 off 或 booting | 發現清單；往前修的任務 |
| 機械審查 | Haiku | 改名、路徑字面值替換、測試搬家、文件 | grep 舊名稱 0 筆命中；搬走的測試在新位置通過 | pass／fail |
| 重複稽核 | Haiku | 每個 phase 結束 | 以報告模式跑 `test_single_source.py`；grep 02 的 removed_copies 欄 | 剩下的重複及其所屬步驟 |
| 獨立驗證 | 組織者 session（不是 worker） | 每個 H 閘之前 | 在部署 sha 上重跑 EA 套件；從 log 讀驗收數字，**不信 worker 的摘要** | 給使用者的 go／no-go 表 |

**關於模型**：本次規劃工作流的 1／2／7（Opus／Sonnet／Haiku）比例只適用於「規劃」。落地時以專案規則（只用 Sonnet 或 Haiku）為準，除非使用者在聊天中明說改。審查 agent 在合併後背景派出，問題往前修、不回滾、不阻塞（鐵律 8）。

### A8. 什麼在哪裡跑

| 工作 | 位置 |
|---|---|
| ruff、tsc、basedpyright、closure-guard、git、編輯、小型 node 測試 | oscar（輕） |
| 所有 pytest、emu 套件、`simhash`、`perfab`（`SP2_LOCAL=1` 計時只在安靜的 felix）、floor、重播、`npm run assets`、韌體建置 | felix，經 `sh tools/run.sh`（`test:changed` 已如此） |
| scratch emu hub、影子子行程、real hub、camd、部署、遷移、備份 | 只在 felix |
| 絕不在 oscar | 任何 `host.server --machine real|emu`；任何載入 MuJoCo 的 lane（除非 `SP2_HEAVY_HERE=1`） |

**排序註記**：felix 上 stamp-day assets lane（V17）建的是 108.6 mm 資產，P1.10（平台 rig）、P4.2c、P2 floor 都要它。**等它綠，不要開第二個 build。**

---

## B. 風險、安全與回滾（已移出本章）

> 本章只保留**測試策略**（§A）與待重驗清單（§D）（00-R26）。原 §B 與 §C 與 10 幾乎逐字重複，已刪除，改指向唯一版本：

| 原節 | 唯一版本 |
|---|---|
| B1 硬體安全閘 | 10 §3（另見 13 §A5 `agentArm`：把「agent 不在場不驅動」從自律變成系統閘） |
| B2 felix 切換順序 | 10 §4（runbook）、04 P1.10（步驟卡） |
| B3 資料遷移風險 | 10 §9 |
| B4 工作線之間的衝突裁決 | 10 §7（10-C1…10-C15），其後由 00-README §5（00-R1…00-R28）補正；兩者衝突時 00 優先 |
| B5 各階段回滾 | 10 §5 |
| B6 只有使用者能決定的事 | 10 §11（含新增 U15、U16） |
| C1 里程碑、C2 相依圖、C3 熱檔、C4 關鍵路徑 | 00-README §7（已依 00-R13、00-R20 更新）；10 §8 為原始推導 |

## D. 落地前的待重驗清單與本次發現

**本次實測與設計文字不一致或需補強的地方**

| # | 內容 | 處置 |
|---|---|---|
| D1 | 合併閘比設計描述多一步 `baseline_guard`（V1） | A1／A2 已納入；新增型別錯誤不准入 baseline |
| D2 | `web/control/main.js`、`host/live.py` 都在 300 行上限（V10） | C3 注意事項：先搬出再加 |
| D3 | `tests/test_g474c_app.py:22` 重複定義 `TURN`（V 項：A3.1） | 屬 `test_single_source` 的 `KNOWN` 起始條目，P0 移除 |
| D4 | closure 大小字面值寫死「~155」於 `tools/lint.sh:18`、`tools/closure-guard.py:2`；`source/closure.py` 不可改（V2、V3） | 步驟 V-3 |
| D5 | `.sh` 不在 300 行規則內（V9），而 P4 會新增多支 deploy 腳本 | 步驟 V-4 |
| D6 | felix 的 `com.stewart2.twin` 最後離開碼是 1（V17） | 不擋任何步驟，但 P4.2c 切換前要 `launchctl print` 看原因，記入該步驟的 commit message |

**步驟 V-3：closure 大小不再寫死**（＝10-X3）

- 檔案：改 `tools/closure-guard.py`（加 `--count`）、改 `tools/lint.sh:18` 的註解、改 `tools/closure-guard.py:2` 的 docstring。**不碰 `source/closure.py`**（V3）。
- 函式：`tools/closure-guard.py` 的 `main(argv)`（`tools/closure-guard.py:67`）加 `--count` 分支：印 `len(closure(ROOT, ROOTS))` 後 exit 0。
- 行為：文字改成「約 N 檔：以 `uv run python tools/closure-guard.py --count` 為準」；不再寫整數。
- 測試：`tests/test_closure_guard.py`（若已有則加）`test_count_prints_the_closure_size`：輸出是整數且 ≥ 155；`test_count_does_not_touch_the_tree`（前後 `git status --porcelain` 相同）。
- 驗收：`--count` 在現行 HEAD 印出數字，與設計實測的 159 差 ≤ 2（差異記入 commit message）；`npm run lint` 的 closure-guard 步驟照常通過、回報 0 個被觸碰。
- commit 邊界：單獨一個 commit；因為 `tools/closure-guard.py` 與 `tools/lint.sh` 不在 closure 內，不需要 stamp day。落地時先用 `uv run python tools/closure-guard.py` 確認這兩個檔沒被列入。
- 回滾：`git revert`。

**步驟 V-4：300 行規則涵蓋 `.sh`**（只在本章；10 無對應）

- 檔案：改 `tests/test_repo_rules.py:42` 的 `suffixes` 元組（加 `".sh"`），並同步改該測試對「git ls-files 每種後綴都至少找到一個檔」的斷言（`tests/test_repo_rules.py:44`）。
- 行為：`tools/*.sh`、新增的 `deploy/*.sh` 都納入；現況最大 296 行（V9）故不需 `OVER` 條目。
- 測試：既有 `tests/test_repo_rules.py::test_files_are_at_most_300_lines`（`:41`；原寫的名稱不存在）自動涵蓋；另加 `test_sh_files_are_checked`（造一個 301 行的暫存 `.sh` 於 `tmp_path` 的 monkeypatch 樹，證明會被抓）。
- 驗收：`npm run test:changed` 綠；`tools/cloud-lib.sh`（296）不被誤報。
- commit 邊界：P4.5（與 deploy 腳本落地同期）；若 deploy 腳本先落地，則 V-4 提前到第一支新 `.sh` 的 commit 之前。
- 回滾：`git revert`。

**落地前每個 worker 要先重驗的〔引用〕項目**（本次未重驗，逐項以 `path:line` 補證據後再動手）：03 F14／F18／R1／H0–H4、04 §1／DV2／DV5／DV6／Q2／E2／E3、05 F1／F4／F6、06 V8／F6／F9、07 F4／F7／偏差 7／偏差 11、08 D12／D13、hwc `wire.py:39,89-91`、以及 felix 上 `meta.measured` 為布林的檔案內容。這些目前只在設計文件裡有 `path:line`。

---

## E. 文件地圖

| 檔案 | 內容 |
|---|---|
| `docs/unify-plan/00-README.md` | 索引、優先序、整合裁決（00-R*）、執行順序 |
| `docs/unify-plan/02-architecture.md` | 目標架構與真相來源表（§9 已 superseded；`test_single_source` 的規則來源之一，另見 12） |
| `docs/unify-plan/12-verb-catalog.md` | 唯一的動詞與路由目錄（`test_verbs*`、`control_verbs` 的規則來源） |
| `docs/unify-plan/13-addenda-new-steps.md` | 增補步驟卡、bring-up 錄製對照、stamp-day 待辦 |
| `docs/unify-plan/03-p0-calibration-integrity.md` | P0 校正 store |
| `docs/unify-plan/04-p1-one-owner-one-verb-table.md` | P1 單一 owner、verb 表、cutover |
| `docs/unify-plan/05-p2-shadow-twin.md` | P2 影子孿生 |
| `docs/unify-plan/06-p3-calibration-and-vision.md` | P3 校正與視覺 |
| `docs/unify-plan/07-p4-records-deploy-docs.md` | P4 紀錄、部署、文件 |
| `docs/unify-plan/08-p5-modes-on-real.md` | P5 模式上實機 |
| `docs/hardware/lessons-from-1.0.md`、`docs/bringup.md` | 硬體規則的原文（V13、V14） |
