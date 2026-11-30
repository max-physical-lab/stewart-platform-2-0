# 04 P1：一個擁有者行程、一張動詞表

> **整合勘誤（2026-11-28，優先於本章其餘內容；見 [00-README](00-README.md)）**：本章已就地修正：動詞目錄移到 12（00-R4）；`cal.*` 改為最終 schema `calrun.{zero.apply,trim,current}`、`calrun.zero.apply` 是唯一呼叫 `rezero` 的入口（00-R2）；P1.4 直接產出 08 §4.3 的 `hello.readiness`、`needs` 只用 08 的 code、刪 `ext`、刪 `record` 動詞（00-R3、00-R27）；CLI 由目錄自動產生、`--hub` 預設 `dev`（00-R5、00-R8）；P1.6 要求 `data-verb`（00-R7）；P1.5 禁止重錄 golden（00-R29）；P1.8 停用而非移植 8740 消費者（00-R19）；P1.10 用 `~/deploy/real`、`env/real.env`、`SP2_MACHINE=real:sn:…`（00-R18、00-R21）；rig 名 `crank-level`、`host/crankrig/crankmap.py`、`host/safety/modegate.py`、`verbs.message_types()`（00-R22、00-R23）。新增卡 P1.0、P1.5b、P1.9b、P1.11、P1.12、P1.13 在 13 §A。

> 工作流 P1：把 `host.legs.daemon`、`lg`、legs 頁、zmove、`realconsole` 全部折進 `host.server`；`host.client` 與頁面同權；felix 實機從舊的 legs daemon 切到新的擁有者。
> 基準：oscar `main` = `3ba6e417`。證據寫成 `路徑:行`；felix 上的事實寫成當時跑的唯讀指令。`hwc/` 指 `.venv/lib/python3.13/site-packages/hwc/`。
> 本章作者重新讀過每一個會左右設計的程式位置，並在 felix 唯讀查證（ps、lsof、cat、git，沒有啟動、停止或碰任何東西）。設計稿與程式不一致之處集中在 §5，**一律以程式為準**。
> 本階段代碼唯讀：只寫本檔，沒有改任何 repo 檔案、沒有跑測試或建置。

---

## 1. 目標

| # | 目標 | 可量測的終點 |
|---|---|---|
| G1 | **一個擁有者**：`/dev/cu.usbmodem*` 只由 `host.server --machine real:<dev>`（`RealLive`）持有 | felix 上 `lsof /dev/cu.usbmodem11301` 只列出 `host.server`；`git grep -nE "legs\.daemon|zmove|realconsole|run_real|:8740|ctl/status.txt" -- ':!docs' ':!tests/test_frozen_consumers*' ':!tests/test_bench_jog_guard.py'`（兩個排除檔只為斷言「不存在」或當拒絕樣本，2026-11-29） 為空 |
| G2 | **一張動詞表**：`host/verbs.py` 派生 `POLICY`、`REAL_POLICY`、`KINDS`、`hello.verbs`、`host.client` 子命令、頁面按鈕的存在條件 | `tests/test_verbs.py` 全綠；`git grep -n 'ACTIONS = ("enable"' host` 只剩 `wiremsg.py` |
| G3 | **一套安全規則**：`host/safety/powerrules.py`（純函式）被 sim、emu、real 與腿台架共用；頁面只畫主機算好的 `power_can` | `git grep -n '_release_guard\|"not while the pose is unknown' host` 只剩 `powerrules.py`；`const CAN` 從 `web/` 消失 |
| G4 | **一套租約模型**：`host/leasing.py`，sim 與 real 共用 | 在 emu 上：第一個頁面的指令被收下；第二頁在 5 s 內被拒且訊息點名第一頁；5.0 s 無聲後第二頁 `claim` 成功（端到端 < 6 s） |
| G5 | **`host.client` 與頁面同權**：頁面有的動詞 client 都有，且 `power stop` 永不先 claim | `tests/test_real_client.py` 10/10 連跑全綠；`--hub dev\|sim\|real` 可用、預設 `dev`（12 §5）；`tests/test_verbs_parity.py` 綠 |
| G6 | **felix 切換**：舊 daemon（pid 18708）停掉，`com.stewart2.real` 接手，消費者（camd、boardrun、skipwatch、skiplanding）改指新擁有者 | §16 的 H1–H5 全部通過；舊 `lg`／`z-wt` 保留到 P4.5（7 天穩定後） |

## 2. 範圍／不做

**範圍（本章做）**

1. `powerrules`／`powerview`（P1.1），`verbs`（P1.2），`leasing` 與 `host/client/` 套件（P1.3），模式詞彙與 readiness（P1.4），hello／frame 新欄位（P1.5），playground 操作每一種 kind（P1.6）。
2. crank-level rig 折進 hub（`host/crankrig/`、`--rig`）與 Bench 工具頁（P1.7）。
3. 刪除舊入口並把消費者改指 hub（P1.8）；`serial.owner` 擁有者檔（P1.9）；felix 切換（P1.10）。

**不做**

| 項目 | 屬於 |
|---|---|
| `calstore`（校準唯一寫入者）本身、`rig_sha`／`crank_mm` 戳記 | P0（本章只消費） |
| 影子孿生、Compare 視窗 | P2 |
| `cal.status\|history\|signoff\|restore\|zero.apply\|step.run`、camd 相機擁有權（`camsrv.py` 刪除）、視覺校準流程 | P3（本章只建 `calrun.zero.apply`（僅 `source:"manual"`）、`calrun.trim`、`calrun.current` 三列，最終 schema 見 12 §3.5；00-R2） |
| `deploy/endpoints.json`、`core/paths.py`、launchd 範本、`deploy/install.sh`、tape 格式、舊 `lg`／`legsd*`／`z-wt`／`ctl` 的刪除、文件總改寫 | P4（本章只消費；P1.8 只修正指到已刪入口的幾行字） |
| Balance／Catch／Return／Rally 在真機上跑 | P5（本章只放 `modereg.needs` 與 `readiness` 的框） |
| 改 `hwc/1` schema | 凍結。本章全是「加新 key」；唯一可能的 hwc 程式改動是 U2 的 `Lease.hand`，要先在 hw-console 做 |
| 改 155（實測 159）檔簽章 closure 的任何檔案 | 禁止；§10 |
| 改韌體 | 不做 |
| agent 自行對實機下指令 | 禁止（max-physical-lab 規則「agent 不碰實機」；U12） |

## 3. 前置依賴

| 依賴 | 內容 | 擋住哪些步驟 | 未到時的退路 |
|---|---|---|---|
| P0.5 `host/cal/calstore.py` | trim、zero、current 的持久化走 `calstore.update(actor, reason, fn)`；`trim_pending` | **P1.7 硬依賴** | 無（不繞過；P1.7 等 P0） |
| P0.6 `rig_sha`／`crank_mm` 戳記、P0 的 `calibration.rev`／`legacy` | hello `machineInfo.calibration` | P1.5（可退）、P1.10 | P1.5 先讀 `calib.meta`（`host/cal/calib.py:13,24`）：path、sha256、`signed_off`；`rev` 與 `legacy` 為 `null` |
| P0.7 `tools/calimport.py` | felix 切換時把 `calibration.current.json` 匯入 `~/sp2-state/calibration.json` | P1.10 步驟 5 | 手動 `cp`＋sha256 比對（§16） |
| P4.1 `core/paths.py`、`deploy/endpoints.json` | `--hub real\|sim` 的端點；`serial.owner` 路徑 | P1.3、P1.9、P1.8 的 `LEGSD`／`CAMD` 字面值 | **無須退路**：P4.1a 排在 M0（00-README §7），先於 P1.3；`--hub dev|sim|real|emu:<port>|URL` 從一開始就讀 `deploy/endpoints.json`（12 §5），`serial.owner` 放 `paths.run_dir()`（07 §8.1） |
| P4.2 `com.stewart2.sim`／`com.stewart2.real` launchd 與 `deploy/install.sh` | felix 切換 | **P1.10 硬依賴**；並且 `com.stewart2.sim` 已服務 main ≥ 24 h | 無 |
| felix 的 stamp-day lane（`npm run assets`，pid 39508；`web/assets/rig.json` 在 oscar 的 checkout 是 crank 68.8、`cad/hardware.json:2` 是 108.6） | **若 felix 切換時裝了平台**：資產與 `motion_space.json` 必須是 crank 108.6 | P1.10（platform rig） | 若 rig 是 crank-level 則不需 108.6，但 hello 仍要有 `motion_space.json`（見 D13） |
| hw-console（U2＝是，已定 2026-11-28） | additive 的 `Lease.hand(page)` | P1.3b（必做） | — |
| 使用者在場 | U1 時間窗、U13 實機 rig、U12 agent 權限 | P1.10 | — |

建議順序：P1.1 → P1.2 → P1.3 → P1.4 → P1.5 → P1.6 → P1.7（等 P0）→ P1.8 → P1.9 → P1.10。P1.9 與 P1.1–P1.6 沒有程式相依，可提前，但 P1.10 需要它。

## 4. 完成定義

全部成立才算 P1 完成（每項都有指令可查）：

1. §8 十個步驟都已 commit 並 `git push`；每步的合併閘 `npm run lint`（ruff、tsc、**closure-guard 顯示「0 in it」**、basedpyright）與 `npm run test:changed` 綠。
2. `git grep -nE "legs\.daemon|zmove|realconsole|run_real|:8740|ctl/status.txt" -- ':!docs' ':!tests/test_frozen_consumers*' ':!tests/test_bench_jog_guard.py'`（兩個排除檔只為斷言「不存在」或當拒絕樣本，2026-11-29） 為空；`ls host/legs/{daemon,page,ops,engine,run,safety,looptime}.py web/zmove*` 全不存在。
3. emu 驗收 E3 連跑 3 次，除預期的拒絕外沒有任何拒絕；隱藏的頁籤讓 agent 在 ≤ 6.0 s 內 `claim` 成功。
4. legs 迴圈在 felix 上 p99 週期 ≤ 7.5 ms、60 s 內 overruns ≤ 1 %（`looptime.OVERRUN` 定義：週期 > 1.5 × 1/200 s）。
5. felix 上 `com.stewart2.real` 是 `/dev/cu.usbmodem*` 的唯一持有者；`serial.owner` 檔名指它；`host.client --hub real hello` 回 `kind: real`、正確的 `machineInfo.rig`。
6. camd 的 `legs_status` 刪除；boardrun、skipwatch、skiplanding 的網路路徑刪除、入口改為 `SystemExit("disabled until P3.6 (U14)")`（10-C5、00-R19）；沒有任何程式再碰 `:8740` 或 `status.txt`。
7. §16 的 H1–H5 由使用者在場完成並記錄；舊 daemon 的回退指令已演練過一次說明（不必真的演練實機）。
8. `docs/entrypoints.md`、`CLAUDE.md:44` 中指向已刪入口的列已修正（其餘文件改寫屬 P4.6）。

## 5. 與設計稿的差異

### 5.1 設計稿本身相對任務簡報（binding brief）的差異（本章採設計稿）

| # | 簡報 | 設計稿／本章 | 理由與證據 |
|---|---|---|---|
| DV1 | crank-level 只略過 tilt 規則 | 略過 **pose_unknown 與 tilt**；仍保留 qok、讀值年齡（由每條腿的 `Status.t`）、state、host_dead、tripped | 平台沒裝時 FK 無意義，`Host.lost` 會一直有值，`Session.power("enable")` 會永遠被拒（`realsession.py:108-109`）；舊引擎就是因此繞過它（`host/legs/engine.py:129`） |
| DV2 | 切換目標 `--rig crank-level` | 目標 rig＝**實體當下裝了什麼**，由使用者事實決定；證據顯示**平台已裝上**，故目標是 `--rig platform`，boardrun 改成走經認證的 `move` | `host/cal/boardrun.py:1-12`（平台在 legsd 上過一串姿態；「releasing anywhere else is how the legs burst apart on 2026-11-27」；「legsd checks no plate collision」）；`vision/camd.py:99`（`mode == "plate"`） |
| DV3（已被 10-C2／00-R2 取代：名稱改 `calrun.trim{leg,deg}`、`calrun.zero.apply{source,legs,truth_deg,expect_rev}`、`calrun.current{ma:[6]}`） | `legs.*` 含 trim、zero、current；P3.4 再加 `calrun.trim`、`calrun.current` | 動作名只取一次：`legs.start\|pause\|resume\|move` 是運動動詞（僅 crank-level）；`calrun.trim\|zero\|current` 是校準動詞（P1.7 建）；P3.4 在旁邊加其餘 `cal.*` | 否則 trim、current 會有兩個動詞名，正是使用者禁止的重複 |
| DV4（已被 10-C5／00-R19 取代：P1.8 不移植，只停用） | P3.7 才把 boardrun 改走 `host.client` | **提前到 P1.8**：8740 的消費者（camd `legs_status`、boardrun、skipwatch、skiplanding）在切換前先改指 hub | 停掉 pid 18708 會讓它們全部失效：camd 讀 `~/tmp/sp2/ctl/status.txt`（`vision/camd.py:44,52-58`），其餘打 `:8740/api/status`（`host/cal/boardrun.py:31,98`、`host/cal/skipwatch.py:51,176-182`、`ident/skiplanding.py:76`） |
| DV5 | 無 | **撤銷（2026-11-29）**：release 不限姿態，沒有 `not_at_pose0`；pose 0 只是建議的降落位，不是規則 | 使用者保證任何姿態 release 都靠摩擦 hold 住（2026-11-28，00-README 機構安全事實），master 2026-11-29 於 θ80 實測 hold；原依據的 11-27「release 爆裂」紀錄不實 |
| DV6 | 無 | 認證期間來的 Stop 使待啟動的 Go／Run 作廢，**即使之後又 Enable** | `RealLive.drive(since)` 只檢查 `require_on`、租約、setpoint（`reallive.py:139-149`）；Stop 再 Enable 不改 setpoint，Stop 之前認證完的計畫會在 Stop 之後裝上（`realmove.py:50-54`、`realscripts.py:133-145`） |
| DV7 | 要修 ctl 的 `move` 與畸形行的 bug | **不修**：ctl 入口整個刪除（P1.8），bug 隨之消失 | `ops.py:147-149,176-195`；`daemon.py:94-102` |
| DV8 | E-stop 依狀態啟用（`power.js:98`） | **E-stop 永遠可按**；主機端從不拒絕 Stop，韌體可能回「not while off」 | 業界 E-stop 慣例，且少一條頁面規則 |
| DV9 | 頁面對 Move、Script 不送 mode | 真機上 `mode move`、`mode script` 被接受為「Hold 加一個標籤」，頁面在 sim 與 real 行為相同 | 現況 `realcmd.py:72-74` 拒絕 idle 以外一切，而 hello 卻宣告 move、script（`realframe.py:25`）→ Move 卡永遠到不了（`main.js:152` 的 `m === 'move'` 分支） |

### 5.2 本章讀碼新發現（設計稿沒寫或與程式不符；以程式為準）

| # | 發現 | 證據 | 本章處置 |
|---|---|---|---|
| D1 | `Policy.drives`、`coalesced`、`with_action`、`refusal_action` 是**以 type 為單位**（只有 `urgent`、`free`、`pausing` 是 `(type, action)`）。設計稿表裡 `calrun.current` 沒有 `drives`、`calrun.trim` 有，無法表達 | `hwc/serve/policy.py:20-34`；`hwc/serve/inbox.py:48-50`（`_kind(e[1])[0] in pol.drives`） | `Verb.drives`／`coalesced`／`route_by_action` 在同一 type 內必須一致；`verbs.py` 載入時 assert，`tests/test_verbs.py::test_type_level_flags_are_uniform` 守住。`cal` 整型別 `drives=True`（Stop 會丟棄佇列中的 `calrun.current`，無害且更保守） |
| D2 | sim 的 wire 黃金測試會被新欄位打破：`FRAME_ADDED`、`HELLO_ADDED` 要加列；`set(frames[0]) == {...}` 要加 `driver`、`lease`、`power_can`；**`P50_BEFORE = 1900` 允許 ±1 %**，設計稿的 `power_can`（含訊息文字）每個 60 Hz 的 sim 幀會多數百位元組 | `tests/test_wire_golden.py:16,20,70,78,85`；`tests/wirescenario.py:27-39` | **`power_can` 在幀裡只放代碼**（允許＝`null`，不允許＝代碼字串；reboot 為 `{"legs":[…]}`），訊息文字放 hello 的 `powerWords`（靜態）。目標：中位數幀增量 ≤ 160 B。`P50_BEFORE` 改為新量測值，並新增 `P50_ADDED_MAX = 160` 斷言保留「資料搬動、不重複」的原意（見 P1.5） |
| D3 | `Session.mode` 的標籤 `"hold"` 被多個測試斷言；設計稿只列了 `realsession.py` 與 `reallive.py` 的行 | `tests/test_real_drive_guard.py:48,88`；`tests/test_real_move.py:36,44`；`tests/test_real_scripts.py:70,89,93`；`realsession.py:56,116,146,168`；`reallive.py:163` | P1.4 一併改測試（`"hold"` → `"idle"`） |
| D4 | `Session.set_mode("balance")` 與 `Session.report()` **有真實呼叫者**（`tests/test_real_emu.py:86,94`），不能當死碼；`realconsole` 只用 `report()`（`realconsole.py:41`）但測試還在用 | 同左 | P1.8 只刪 `serve`／`main`／`realconsole`；`_balance`、`way_home`、`report`、`set_mode("balance")` 保留。P1.4 的 readiness 擋在 `realcmd.mode`（頁面入口），**不擋** `Session.set_mode`（bring-up 測試入口） |
| D5 | `Host.q` 是**指令**（`h.q = ik.solve(ZERO, …)`、tick 寫回；`host.py:111,147,160`），不是讀值；release 的姿態判斷（`tilted`）必須看**編碼器讀值** | `host.py:249-253`（`reads()` 以 `self.enc.q` 做 FK） | `View.tilt` 取自 `reads()`（編碼器 FK），不取 `Host.q`；不建 `crank_max`（DV5 撤銷） |
| D6 | `Session` 在測試中被直接建構（`Session(StubMachine(), IDENTITY, Clock(), EventLog())`），設計稿的必填 `kind` 會一次打破 7 處建構 | `tests/test_realsession_safety.py:38,83,124,136`；`tests/test_link_qok.py:74` | 建構子改為 `kind: str = "real", rig: str = "platform"`（預設取最嚴格）；`open()` 傳 `spec.kind` |
| D7 | 預設 `release_retry(force=False)` 會打破 `release_retry` 的既有測試：stub 機器的 state 不在 `STATES["release"]` 內時，powerrules 先答 `state_not_allowed`，stub 的 `power` 呼叫次數變 0 | `tests/test_session_ready.py:94-157`（`refusing` stub；斷言 `r.calls == ["release"] * 3`） | P1.1 更新 `refusing`：`status()` 回報 `fault`（在 `STATES["release"]` 內）並傳 `force=True`；這些測試驗的是「G474 拒絕後重試」，不是守衛 |
| D8 | 主機端新增 state 檢查有一個競態窗：STATUS 週期內剛改變的狀態，主機以舊值拒絕（例如 Release 後立刻 Enable） | `realsession.py:98`（`machine.status()` 是最近一筆 STATUS） | 接受：保守方向、重試即可；§15 R10。Stop 永不在主機端拒絕 |
| D9 | 模式標籤的黏性：設計稿讓 `hold()` 一律回 `idle`，但 Go 跑完後 `_watch` 會呼叫 `hold()`（`reallive.py:265-266`），頁面（停在 Move 卡）會被框架 `mode: idle` 拉走；sim 的 Go 結束後模式仍是 `move`（`commands.py:57-61` 的 stopScript 也不改 `live.mode`） | `reallive.py:151-168,253-266`；`commands.py:57-61` | `RealLive.hold(why=None, keep_label=False)`：正常跑完（`_watch` 的 `over`）、`stopScript` 傳 `keep_label=True`；power 動作（release／stop／clear）、看門狗 `why`、`mode idle` 才把標籤歸 `idle`。測試 `test_mode_label_survives_a_finished_move` |
| D10 | 租約在 sim 的過渡：hub 的 `Lease.refuses` 讓「閒置 > 5 s 的持有者」被**任何**頁面的普通指令取代（`hwc/serve/lease.py:42`）；設計稿的 `leads`（只收 `holder in (None, page)`）若在 P1.3 就套到 sim，舊頁面（沒有 `claim` 發送器，`grep claim web/control` 只有 `drag.js`／`pointer.js` 的無關字）在多分頁情境會被擋 | `leasing` 設計；`web/control/*.js` 無 claim | `leasing.leads(..., strict=STRICT_TAKEOVER)`；P1.3 常數為 `False`（sim 維持現行「過期後普通指令可取代」），**P1.6 的 commit 把它翻成 `True`**。real 現況本來就嚴格（`realcmd.py:38`），不受影響 |
| D11 | `host/verbs.py` 目錄含 ~50 列，≤ 260 行很緊 | 目錄表（§7.4） | 拆成 `host/verbs.py`（型別與邏輯 ≤ 150 行）與 `host/verbtable.py`（資料列 ≤ 200 行）；`tests/test_verbs_imports_nothing_heavy` 兩檔皆驗 |
| D12 | `host/legs/` **不會整個消失**：`record.py`、`runstat.py`、`protocol.py`、`frf.py`、`gap.py`、`replay.py`、`__init__.py` 仍被 `engine`／`run`／測試／離線分析引用；`record` 搬到 tape 是 P4.3 | `engine.py:21`（`from . import ops, record, runstat`）、`run.py:21`、`frf.py:18`、`gap.py:17`、`replay.py:18` | P1.8 只刪設計稿列的七個檔；`host/crankrig/engine.py` 與 `run.py` 以 `from host.legs import record, runstat` 引用；`replay.py` 改走 `host.client`（P1.7） |
| D13 | crank-level 的 hello／frame 仍需要平台的 twin（`realframe.hello` → `live.session.ready()` → `twin_of`，`realframe.py:34`；`Session.open` 預設 `prepare=True`，`reallive.py:280`），舊 daemon 用 `prepare=False` 躲開（`daemon.py:168`） | 同左 | crank-level 也要求 `web/assets` 與 `motion_space.json` 存在（felix 的 `~/deploy/sp2-live` 本來就有，twin 在跑）；crank 不符時頁面把 3D 視圖灰掉（設計稿已寫 overlay）。列入 P1.10 前置檢查 |
| D14 | `test_real_live.py` 的斷言行：hello 斷言在 `:45`、讀寫租約測試在 `:63-74`、frame／hello 鍵集合斷言在 `:88-91`（設計稿寫 `:85-88`、`:80-90`） | `tests/test_real_live.py:45,63-75,88-91` | 本章採實測行號 |
| D15 | 鎖與快照：`Live` 的 `vars()` 會整包 cloudpickle，只有 `EXTERNAL` 內的名字被排除（`snapshot.py:56,184`）；`lease` 若不列入，pickled 的 hwc `Lease` 會被存進快照（雖然 build 之後會被覆寫） | `snapshot.py:56,174-184,263` | P1.3 把 `"lease"` 加入 `snapshot.EXTERNAL`（`snapshot.py` 在 closure 外，已實測），再加設計稿的 `test_restored_session_takes_the_hubs_lease` |
| D16 | `who` 的存放：hub 的 `Config.lease` 是 `field(init=False)`、由 `__post_init__` 建（`hwc/serve/app.py:78-81`），不能注入子類 | 同左 | `leasing.py` 內以 `weakref.WeakKeyDictionary[Lease, tuple[int, str]]` 存「頁面 → who」，不改 hwc、不汙染 `Live` 狀態 |
| D17 | 這個 repo 的 `lab` 腳本預設埠是 **8740**（`lab:15`），與 legs daemon 同埠；`bench/jog.py` 自己的 `--http` 預設已是 8745 | `lab:15`；`bench/jog.py` main 的 `--http` | P1.9 把 `lab` 預設埠改 8745（與 jog 一致） |
| D18 | sim 的 `admit` 在 `gate.paused` 時會先拒絕不在 `TAKEN` 的指令，`claim` 不在其中（`policy.py:80-83`） | 同左 | `claim` 在 `admit` 裡要**先於**暫停檢查處理（claim 不需要模擬時間）；`TAKEN` 由 verbs 的 `paused_ok` 派生，`claim` 也標 `paused_ok` |

## 6. 已驗證的現況事實（P1 要改的）

| 事實 | 證據 |
|---|---|
| hub 先查租約再交給 session，且在 session 回 True **之後**才取租約 | `hwc/serve/app.py:258-262` |
| `Lease.refuses`：自由指令放行；無持有者、持有者是自己、或持有者沉默超過 `LEASE = 5.0` s 放行；`take()` 只對非自由指令生效 | `hwc/serve/lease.py:17,37-51` |
| real 的 `leads()` ＝自由，或 `holder == page`；`holder is None` 時第一個指令被拒，隱含取租約永遠不發生 | `realcmd.py:36-38` |
| `claim` 在 real 是無作用的「claimed」（真值，hub 因此取租約）；sim 沒有分支，走到 `unknown command` | `realcmd.py:29-30`；`policy.py:49-50`；`commands.py:77-78` |
| `REAL_POLICY.free = {(power, stop)}`；sim 的 free＝stop、release、stopScript、ranges、sim.preview、sim.undisturb | `policy.py:35`；`policy.py:24-25` |
| `web/control` 沒有 `claim` 發送器；zmove 在 hello 時與每 1 s 送 claim | grep；`web/zmove/main.js:13,47,149` |
| `host.client` 在每個驅動動詞前 claim，**含 `power stop`** | `client.py:280-283`（`else: c.claim()` 在 power 分支之前） |
| `Session.power`：enable 只因 `h.lost` 被拒、不因 `runner.failed`；`_release_guard` 檢查姿態、qok、讀值年齡 ≤ 0.25 s、傾斜 ≤ 5°；`release_retry(force=True)` 是預設 | `realsession.py:103-157`；常數 `:43,45` |
| `Session.open` 在 `cls()` 之後失敗會洩漏 machine、emulator、log | `realsession.py:71-80` |
| `Session.set_mode` 連 hold 都要求 on；sim 的 `idle` 任何狀態都收 | `realsession.py:159-162`；`live.py:205-212` |
| sim power：只檢查 `h.lost` 的 enable，再直接 `machine.power(action)`；沒有 release 守衛，leg 與 force 被丟 | `commands.py:69-72` |
| legs 引擎：`runner.stop()` 後直接 `m.power` 做 enable／stop／release，1 s 重試 | `engine.py:35,128-158,219-240` |
| legs ops：`calib.save` 從 trim、current；每次 trim 寫 `zero-unbounded.json`；`current` 直接戳 `m.expect`／`m.cfg_sent` | `ops.py:92,97-98,121,123` |
| HTTP 請求 3 s 逾時但仍留在佇列 | `daemon.py:156-159`（`ANSWER_TIMEOUT`） |
| hwc `hello`／`frame` 接受任意額外頂層 key；`modes[]` 項目沒有 `additionalProperties: false` | `hwc/wire.py:33,43,48,61`；`hwc/schema/wire.schema.json`（modes items 只 require name、label） |
| hwc `Config.max_msg` 預設 64 KiB，可由消費者設定 | `hwc/serve/app.py:43,75` |
| closure 實測 159 檔，含 `fwpower`、`machine`、`host`、`hostfk`、`plan`、`rate`、`runner`、`modes`、`firmware`；P1 要改的其餘檔案（`commands`、`policy`、`realcmd`、`realsession`、`realframe`、`reallive`、`client`、`server`、`machsel`、`modereg`、`hostframe`、`report`、`live`、`snapshot`、`linkio`、`linksup`、`linkcore`、`realmachine`、`wire*`、`calib`、`rezero`、`legs/*`、`world`、`disturb`、`trial`、`launch`、`realmove`、`realscripts`）皆**不在** closure 內 | 本章以 `tools/closure-guard.py` 的 `closure(ROOT, ROOTS)` 唯讀實測（`PYTHONDONTWRITEBYTECODE=1`）：`159`，且上列檔案逐一查過 |
| `tests/test_real_live.py:45` 斷言 `modes == ['idle','script']`，但 `realframe.py:25` 回三個模式（`idle`、`move`、`script`），測試已過期 | 讀碼 |
| felix：pid 18708（包裝 18706）是 `host.legs.daemon --machine real:/dev/cu.usbmodem11301 --bind 100.118.39.104 --port 8740 --runs ~/tmp/sp2/runs --ctl ~/tmp/sp2/ctl`，從 `~/tmp/sp2/z-wt`（`004825d7`）跑，已運行 11 h；狀態 `fault`、六顆驅動全 off；`lsof` 顯示它持有 `/dev/cu.usbmodem11301`；**該建置沒有 SIGTERM 處理**（`grep SIGTERM\|terminating host/legs/daemon.py` 空；`lg quit` 走 `ops.Quit` → `session.close(stop=True)`）；skiplanding（pid 93979）與 camd（pid 94302，從 `~/tmp/sp2/board-wt`）在跑；launchd 只有 `com.stewart2.twin`（pid 52436） | `felix 'ps -p 18706,18708,93979,94302 …; cat ~/tmp/sp2/ctl/status.txt; lsof -n /dev/cu.usbmodem11301; launchctl list \| grep -i stewart; cd ~/tmp/sp2/z-wt && git log --oneline -1 && git merge-base --is-ancestor dd047e44 HEAD'`（結果 `NO_dd047e44`） |
| `lg` 腳本：`quit` 把一行寫進 `~/tmp/sp2/ctl/cmd`，等 1.5 s 後以 `pgrep` 回報；`start` 以 `nohup uv run --frozen … host.legs.daemon …` 啟動 | `felix 'sed -n 1,40p ~/tmp/sp2/bin/lg'` |
| 現況 camd、skiplanding 都靠 8740：camd 讀 `~/tmp/sp2/ctl/status.txt`，boardrun 打 `/api/status|stop|start|enable|release`（`:98,103,109,145,170`），skipwatch 打 `/api/status` 並 shell out 到 `lg zero` | `vision/camd.py:44,52-58`；`host/cal/boardrun.py:31,98-170`；`host/cal/skipwatch.py:51,176-182,212-235`；`ident/skiplanding.py:76,67` |
| `main.js` 正好 300 行（上限）；`real = !m.sim` 在 `:214`；`:66` 宣告；`:89` 進入 `gateFrom`；`:125` 的 `whyNot(g, { sim: true, … })` 是 Catch 卡的鎖 | `wc -l`；`main.js:66,89,125,214` |
| `status.js` 的 `WHY.real`／`gateFrom({…real})`／`whyNot({sim})` | `status.js:114-124` |
| `power.js` 的 `CAN`／`can()`；`stop.disabled = !can('stop', p)` | `power.js:10-17,98` |
| `web/control/refusals.js` 的 `ROUTE`（`:8-11`）與 `PROTO`（`:18`）；`web/control/win/phone.js:19` 的 `GROUPS` 另存一份視窗清單 | 讀碼 |

---

## 7. 目標設計（共用層）

### 7.1 P1 之後的行程拓撲

- `com.stewart2.sim`：`host.server 8730 <tailnet> --machine sim`，sim playground。**citation 校正（felix 唯讀查證）**：現況 `100.118.39.104:8730` 已被 `com.stewart2.twin`（pid 52462，plist `ProgramArguments` 含 `8730`，`~/Library/LaunchAgents/com.stewart2.twin.plist:26`；`docs/entrypoints.md:24` 記為 Playground）佔用，`com.stewart2.sim` 目前不存在（`launchctl list` 只見 twin）。P4.2 建立 sim 前須決定 sim 改埠或 twin 退役，否則綁埠失敗。
- `com.stewart2.real`：`host.server 8731 <tailnet> --machine $SP2_MACHINE --rig $SP2_RIG`（`SP2_MACHINE=real:sn:<USB serial>`，13 §A7；變數名以 07 §8.1 為準，00-R21）；**唯一**擁有 `/dev/cu.usbmodem*`，並寫 `serial.owner`。
- agent：`uv run python -m host.client --hub real|sim <動詞…>`。使用者：`http://100.118.39.104:8731/control.html`（sim 是 `:8730`）。
- `bench.jog` 只限 LAB：`127.0.0.1:8745`，`serial.owner` 指向活著的行程時拒絕啟動。

### 7.2 `host/safety/powerrules.py`（新增，純函式，≤ 200 行）

```python
STATES = {"enable": ("off","stopped"), "release": ("on","stopped","fault"),
          "clear": ("fault","off"), "reboot": ("off","fault")}          # stop：主機端永不拒絕
READS_MAX_AGE, RELEASE_TILT = 0.25, 5.0          # 自 realsession.py:43,45 搬來（DV5 的 RELEASE_POSE0_DEG 已撤銷）

@dataclass(frozen=True)
class View:                       # 一個瞬間，由 host/safety/powerview.py 建
    state: str; drives: tuple[str, ...]; clearable: bool; qok: int
    link_lost: str | None; pose_lost: str | None
    reads_age: float | None       # s，各腿最大；None＝讀值給不出姿態
    tilt: float | None            # deg，讀到的姿態的 max(|roll|,|pitch|)
    leg_age: tuple[float, ...] | None   # legs rig：每腿讀值年齡（Status.t）
    host_dead: str | None         # runner.failed 或 legs 迴圈失敗

@dataclass(frozen=True)
class Ctx:
    kind: str                     # "sim" | "emu" | "real"
    rig: str = "platform"         # "platform" | "crank-level"
    force: bool = False; leg: int | None = None

@dataclass(frozen=True)
class Verdict: ok: bool; code: str; message: str; hint: str = ""
class Refused(ValueError):        # 帶 .code；check() 丟出。ValueError 子類 → 既有 `except ValueError` 不變
    def __init__(self, v: Verdict): super().__init__(v.message); self.code = v.code

def verdict(action, view, ctx) -> Verdict
def check(action, view, ctx) -> None          # 丟 Refused
def can_all(view, ctx) -> dict[str, dict]     # 供 frame.power_can（含訊息；序列化時由 realframe/report 壓成代碼，見 §7.6）
```

規則，**依此順序**評估；每條有穩定代碼；訊息文字沿用現行來源（既有以子字串比對的測試因此不變）：

| 順序 | action | 規則 | code | 訊息來源／適用 |
|---|---|---|---|---|
| 1 | 任何 | 不在 `wire.ACTIONS`（`wiremsg.py:22`） | `unknown_action` | 全部（取代 `commands.py` 與 `fwpower.py:136-137` 的措辭） |
| 2 | 非 release | 帶了 `force` | `force_release_only` | 文字自 `realsession.py:106-107`（"force overrides the release guard only"） |
| 3 | reboot | kind 是 sim | `not_on_kind` | "the simulated machine's firmware model has no reboot"（`fwpower.py:136-137` 的現況是「power 'reboot': enable, release, stop or clear」） |
| 4 | enable | `host_dead` | `host_dead` | 新："the host's tick died (…): restart the server" |
| 5 | enable／release／clear／reboot | `state ∉ STATES[action]` | `state_not_allowed` | "{action}: not while {state}"（與 `fwpower.py:136` 一致） |
| 6 | enable | 有驅動 tripped | `tripped` | `fwpower.py:87` 的 "enable: legs … are tripped (0x3E): Clear first" |
| 7 | enable | `pose_lost`（platform rig） | `pose_unknown` | "not while the pose is unknown: …"（`realsession.py:108-109`；`commands.py:70-71`） |
| 8 | enable | `qok ≠ ALL`（emu／real，兩個 rig） | `qok_bad` | `realmachine.py:143-146` |
| 9 | release（無 force） | `link_lost` 或 `pose_lost`（platform），或 legs rig 某腿 q 非有限 | `pose_unknown` | `realsession.py:123-124`（"release: the platform's pose is unknown (…): it may be tilted and would fall. …"） |
| 10 | release（無 force） | `qok ≠ ALL`（emu／real） | `qok_bad` | `realsession.py:126-129` |
| 11 | release（無 force） | 讀不到姿態 | `reads_none` | `realsession.py:132-133`（"encoders give no pose"） |
| 12 | release（無 force） | 讀值年齡 > 0.25 s（legs rig：取各腿 `Status.t` 的最大年齡） | `reads_stale` | `realsession.py:135-136`（"… ms old"） |
| 13 | release（無 force） | 傾斜 > 5°（platform） | `tilted` | `realsession.py:137-139`（"tilted"） |
| 14 | （已撤銷） | — | — | DV5 撤銷：release 不限姿態 |
| 15 | clear | `not clearable` | `not_clearable` | `fwpower.py:133-134` 的概念 |
| 16 | reboot | leg 缺或超出 0–5（emu／real） | `needs_leg` | `realsession.py:112-113`（"power reboot needs a leg 0-5"） |
| 17 | stop | 無 | `ok` | 全部 |

`can_all(view, ctx)` 回 `{enable, release, clear, reboot: {ok, code, message, legs?: [i…]}, stop: {ok: True}}`。`reboot.legs` 是「現在可 reboot 的腿」，規則鏡像 `firmware/g474/core/fw_power.c:156-169`：**state ∈ {off, fault}、該腿 `qok` 位元為 0（角度未知）、該腿驅動 `off` 且未 enabled**。（V2 閘：寫入前重讀該 C 檔，若不同以 C 為準。）

`host/safety/powerview.py`（新增，≤ 80 行）是唯一的 View 建構器，Session、sim `commands`、`realframe`、`crankrig` 都呼叫：

```python
def view(host, machine, *, failed=None, lock=None, rig="platform") -> View
```

它讀 `machine.status()`、`getattr(machine, "lost", None)`、`getattr(machine, "qok", wire.QOK_ALL)`、`host.lost`，以及在 `lock` 下（`realsession.py:130-131` 今日就是這樣取）的 `host.reads(host.t, zeros)`（`tilt` 依 D5）。sim 沒有 `runner.lock`／`failed`，故 `lock=None`、`failed=getattr(runner, "failed", None)`。`RealMachineLike` Protocol 放在本檔（`machine.py` 在 closure，不能加欄位）。

### 7.3 狀態集合的 pin 測試

`STATES` 是 closure 內 `host/fwpower.py`（`:80-137` 的各 `if`）的**複本**；`tests/test_powerrules.py::test_state_sets_match_the_python_firmware_model` 對每個 `(state, action)` 驅動 `host.fwpower` 並斷言「`verdict.ok is False` 且 code 是 `state_not_allowed` ⇔ fwpower 丟 'not while'」，在不動 closure 的前提下鎖死複本。

### 7.4 `host/verbs.py` 與 `host/verbtable.py`（新增）

```python
SIM, EMU, REAL = "sim", "emu", "real"; ALL = frozenset({SIM, EMU, REAL}); MACHINE = frozenset({EMU, REAL})
PLATFORM, CRANK = "platform", "crank-level"; BOTH = frozenset({PLATFORM, CRANK})

@dataclass(frozen=True)
class Verb:
    type: str
    action: str | None = None
    kinds: frozenset[str] = ALL
    rigs: frozenset[str] = frozenset({PLATFORM})
    lease: str = "lease"          # "free"（每頁）| "lease"（持有者，或沒人持有）
    urgent: bool = False          # 繞過佇列（Inbox）
    drives: bool = False          # 被後來的 urgent 丟棄
    coalesced: bool = False
    paused_ok: bool = False       # sim 暫停時仍收
    pausing: bool = False
    route_by_action: bool = False # 拒絕訊息重複 `action`
    args: Mapping[str, str] = {}  # name -> "num"|"int"|"bool"|"str"|"pose"|"legs"|"traj"
    widget: str | None = None     # GUI 控制項 id，例如 "power.release"
    cli: str | None = None        # host.client 用法；None＝不暴露，此時 cli_why 必填（12 §1）
    cli_why: str = ""
    agent_arm: bool = False       # kind=real 時 agent 角色需武裝（P1.11，13 §A5）
    summary: str = ""

VERBS: tuple[Verb, ...]           # 在 verbtable.py（D11）
def find(msg) -> Verb | None
def allowed(v, kind, rig) -> str | None      # None，或 "not_on_kind: <它存在於哪>"
def policy_for(kind) -> Policy               # hwc Policy，派生
def taken(kind) -> set; def message_types() -> set[str]
def hello_verbs(kind, rig) -> list[dict]     # hello.verbs（依 kind 與 rig 過濾）
```

sim 的動作名搬進本表，`host/world.py:17`（`BALL_ACTIONS`）與 `host/disturb.py:46`（`ACTIONS`）改自此 import；`wire.ACTIONS`（`wiremsg.py:22`）仍是線路自己的；`realcmd.py:18` 刪除，power 列由 `wire.ACTIONS` 生成。

**目錄**：完整目錄（含 P2–P5 與 HTTP 路由）**只在 [`12-verb-catalog.md`](12-verb-catalog.md)**，本節不再列表（00-R4）。P1 建立的列：12 §3.1 的 `claim`、`claim.take`、`agent.*`、`readiness.get`；§3.2 全部；§3.3 全部（`mode` 的 secs/scale/record/base 欄位留給 P5.5）；§3.4 全部；§3.5 的 `legs.*` 與 `calrun.{zero.apply(source=manual),trim,current}`；§3.6 `fw.log`；§4 的 `/api/simulate` 改為 sim only。舊稿此處的 `record`、`calrun.trim{leg,delta}`、`cal.zero{legs,theta,turn}`、`calrun.current{ma,legs}` 列與 `send …` CLI 作廢。

**派生政策與現況的差異（每一項都是刻意的，由 `tests/test_verbs.py::test_derived_policy_equals_previous_except_listed` 以現況六個集合的字面快照＋下列 DELIBERATE 清單斷言）**

- real `free`：加 `(stopScript, None)`（`realcmd.py:3` 與 `scriptcard.js:27-28` 早就說 Stop 是每頁的）。
- sim `free`：去掉 `(power, release)`（Release 在每一種 kind 都是有守衛的動作；D3 of 設計稿）。**影響面**：`grep -n "release" tests/test_host_release.py tests/session.py` 的 sim 測試（`session.py:51`）走 `s._apply`，不經 admit，不受影響；若有經 hub 的 sim release 測試，先回 pose 0 再 release。
- real `drives`：去掉 `stream`（real 沒有）與 `record`（10-C4：`record` type 刪除）、加 `legs`、`calrun`（`cal` 是觀察 type，不 drives；12 §3.5）。
- `with_action`：加 `claim`、`legs`、`cal`、`calrun`、`agent`、`readiness`、`ladder`、`shadow`、`fw`（各在其擁有步驟加入）；real 的 `refusal_action`：加 `legs`、`cal`、`calrun`。
- `KINDS`：改為所有 type；存在但不在此 kind／rig 的 type 由 `allowed()` 以「not_on_kind: …（在 <處>）」拒絕，取代「unknown command」。

### 7.5 `host/leasing.py`（新增，≤ 100 行）

```python
LEASE_RENEW_S = LEASE / 5                       # 1.0 s，自 hwc.serve.lease.LEASE
STRICT_TAKEOVER = False                          # P1.3：False；P1.6 翻成 True（D10）
def admit_claim(live, msg, page) -> str          # "claimed"；存 who（≤ 40 字元）
def leads(live, msg, page, policy, strict=...) -> bool   # key in policy.free，或 holder in (None, page)；非 strict 時，持有者已沉默 > LEASE 也放行
def lease_frame(live) -> dict                    # {"holder","who","ttl"}；ttl = max(0, LEASE-(clock()-last))；無持有者或 live.lease is None 時為 None 值
```

`who` 存在 module 內的 `WeakKeyDictionary[Lease, tuple[int, str]]`（D16）。sim 的 `Live` 加 `self.lease = None`，由 `server.config()` 在 build 之後設定，與 `real_config` 的作法相同（`server.py:62-74`）。

規則：

1. 沒人持有租約時，任何頁面的第一個租約指令被收下，hub 隨即把租約給該頁。
2. 他人持有且活躍（其上一個被收下的指令 < 5 s）：hwc 以既有的字拒絕。
3. 接手已過期的租約：頁面必須送 `claim`（嚴格模式）；普通指令不接手。
4. `power stop` 與 `stopScript` 在每種 kind 都是自由的。
5. 頁面關閉時 `hub.leave` 把持有者設為 None（`hwc/serve/app.py:189-193`）。

### 7.6 線路新增（全部 additive，`hwc/1` 不變）

page → server：

```json
{"type":"claim","who":"agent:host.client"}
{"type":"claim","action":"take","who":"user:playground"}           // U2＝是（已定）；只收 role=gui
{"type":"power","action":"release","force":true,"hand_on_plate":true}
{"type":"move","target":[0,0,5,0,0,0],"speed":0.2,"dry":true}       // sim 新增 dry；兩種 kind 都 modeless
{"type":"legs","action":"start","mode":"traj","traj":[[…6]…],"dt":0.005,"peak":40,"gate":4,"cmd_sha1":"…"}
{"type":"legs","action":"move","legs":"all","theta":20,"peak":7}
{"type":"calrun","action":"trim","leg":2,"deg":0.5}
{"type":"calrun","action":"zero.apply","source":"manual","legs":[0,1],"truth_deg":[16,16,0,0,0,0],"expect_rev":7}
{"type":"calrun","action":"current","ma":[2000,2000,2000,2000,2000,2000]}
```

server → page，hello（sim 與 real 一樣）：

```json
"kind": "real",
"machine": "real:/dev/cu.usbmodem11301",
"machineInfo": {"spec":"…","kind":"real","rig":"platform","device":"/dev/…","build":"<git>",
                "calibration":{"path":"…","sha256":"…","signed_off":true,"legacy":true,"rev":null}},
"verbs": [{"type":"power","action":"release","lease":"lease","urgent":true,"args":{"force":"bool","hand_on_plate":"bool"},
           "widget":"power.release","cli":"power release","summary":"…"}],
"leaseRenewS": 1.0,
"powerWords": {"tilted":"the platform is tilted past 5°: it would fall", "…":"…"},        // D2：靜態訊息表
"modes": [{"name":"idle","label":"Idle","group":"Manual","summary":"…"}, …],                 // 只有詞彙，不帶 ready（10-C3）
"readiness": {"rev":1,"kind":"real","modes":{"idle":{"ok":true,"missing":[]}, …}}            // 格式唯一定義在 08 §4.3
```

sim 的 hello 也帶 `machine: "sim"`，使 `machine` 在所有 kind 都是字串。

server → page，frame（sim 與 real）：`driver`、`lease: {holder, who, ttl}`、`power_can`。**`power_can` 的幀內編碼（D2）**：

```json
"power_can": {"enable": "state_not_allowed", "release": null, "clear": "not_clearable", "reboot": {"legs": [2]}, "stop": null}
```

`null`＝可；字串＝不可及其代碼（頁面以 `hello.powerWords[code]` 顯示原因）；`reboot` 可用時給 `{"legs":[…]}`。完整訊息（含數字，例如「tilted 7.3°」）不放在幀裡；使用者按下被拒的動作時主機回的 refusal 本來就帶完整訊息。legs rig 的幀另加 `legs: {state, drives, task, theta[6], current[6], cfg_ok, loop:{…}, run:{n,phase,prog,dur,to,why,file,stat}}`；sim 的 `planned` 多一個欄位 `dry`。

### 7.7 檔案行數預算（鐵律 2：每檔 ≤ 300）

| 檔 | 預算 | 備註 |
|---|---|---|
| `host/safety/powerrules.py`／`powerview.py` | 200／80 | 新 |
| `host/verbs.py`／`verbtable.py` | 150／200 | D11 |
| `host/leasing.py`／`modegate.py`／`owner.py` | 100／80／100 | 新 |
| `host/client/api.py`／`cli.py` | 280／250 | 原 `client.py` 293 行，拆開 |
| `host/crankrig/{limits,run,engine,verbs,loop}.py` | 150／118／≤ 300／≤ 260／120 | `engine` 由 258 行刪掉 status_txt 等後仍 ≤ 300 |
| `host/served/realrig.py`／`host/served/realstops.py` | 120／100 | `reallive.py` 由 288 行降到 < 260 |
| `web/control/lease.js`／`modebar.js`／`machinepill.js` | 140／120／80 | 新 |
| `web/control/main.js` | ≤ 280 | 現為 300，P1.6 先拆再加 |
| `web/control/bench/{legs,ztool,gauge}.js` | 各 ≤ 250 | 新 |

---

## 8. 步驟（每步一個 commit，立刻 push）

**每一步共用的規則**

- 合併閘：`npm run lint`（ruff、tsc、closure-guard「0 in it」、basedpyright）＋ `npm run test:changed`（已經經 `tools/run.sh` 送 felix）。node 測試：`sh tools/node-test.sh tests/<檔>.test.mjs`。單跑重測試：`sh tools/run.sh 2 uv run pytest -q tests/<檔>.py`。每檔 ≤ 300 行；`tests/test_repo_rules.py:18-23` 會查。
- 每個 commit 立刻 `git push`；commit 訊息尾端附 `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`。
- 不跑 `ruff format`、不跑全套 `npm test`。行為不變的改寫另比軌跡雜湊（鐵律 8）。
- 新增的 `# noqa`／`# pyright: ignore` 必須帶理由。
- 動到 sim 的測試（P1.1、P1.4、P1.5）在 felix 以 `sh tools/run.sh` 跑，oscar 只跑純 Python 與 node 測試（鐵律「重運算在 felix」）。

### P1.1 powerrules 與 Session 安全修正

**新增**

- `host/safety/powerrules.py`、`host/safety/powerview.py`（§7.2）。

**修改**

- `host/served/realsession.py`
  - `Session.__init__(…, kind: str = "real", rig: str = "platform")`（D6）；`Session.open()` 傳 `spec.kind`（`:60-87`）。
  - `power(action, force=False, leg=None)`（`:103-116`）改為：`powerrules.check(action, powerview.view(self.host, self.machine, failed=self.runner.failed, lock=self.runner.lock, rig=self.rig), Ctx(self.kind, self.rig, force, leg))`，再 `self.machine.power(action, leg)`；`release`／`stop`／`clear` 之後 `self.mode = "idle"`（暫仍沿用現行語意，標籤改名在 P1.4）。
  - 刪除 `_release_guard`（`:118-139`）；`READS_MAX_AGE`、`RELEASE_TILT`（`:43,45`）改自 `powerrules` import 回來（`tests/test_realsession_safety.py:17` 從 `host.served.realsession` import `RELEASE_TILT`，保留這個名字）。
  - `release_retry(tries=6, wait=0.2, force: bool = False)`（`:141`）。
  - `open()`：`cls(…)`、`s._twin = twin`、`s.runner.start()`（`:78-80`）移進 try，失敗時 `machine.close(stop=True)`、`emulator.close()`、`log.close()`（修 `:71-80` 的洩漏）。
- `host/commands.py:69-72`：power 分支改為 `powerrules.check(act, powerview.view(h, live.runner.machine), Ctx("sim", force=msg.get("force") is True, leg=msg.get("leg")))`，再 `live.runner.machine.power(act)`。**sim 從此拒絕 real 會拒絕的**（release 守衛、force 規則、reboot `not_on_kind`）。
- `host/served/realmove.py:50-54`、`host/served/realscripts.py:133-145`：在認證**之前**取 `epoch = live._stop_epoch`，傳 `live.drive(…, since, epoch=epoch)`（DV6）。
- `host/served/reallive.py:135-149`：`drive(page, mode, recording=None, since=None, epoch=None)`；若 `epoch is not None and epoch != self._stop_epoch` 則丟 `ValueError("not run: a Stop came while it was certified")`（在 `runner.lock` 內與 `require_on` 同處檢查）。
- `bench/recover.py:37`、`bench/hang_hunt.py:41,80`：維持 `release_retry(force=True)`，每次前印一行警告：`force: the tilt guard is skipped; a hand on the plate`。
- **Q2（先寫測試）**：在 `tests/test_link_hostsafety.py`（既有 `:157,169` 測試旁）新增 `test_config_not_sent_to_booting_g474_with_drive_on`，用 `FakeG474(state="booting", drives=("on",…))`。**只有它失敗時**才在 `linksup.py:109` 與 `linkcore.py:208` 的 CONFIG 閘加 `and "on" not in st.drives`，並向使用者回報這是安全缺口（`CONFIG_STATES = ("off","booting")`，`linkcore.py:25`）。

**測試**

- 新 `tests/test_powerrules.py`（純、快），表格驅動，§7.2 表的每一列至少一例，`Ctx` kind ∈ {sim, emu, real} × rig ∈ {platform, crank-level}：
  - `test_stop_is_never_refused_here`
  - `test_legs_rig_skips_pose_and_tilt_only`
  - `test_state_sets_match_the_python_firmware_model`（§7.3）
  - `test_messages_keep_the_substrings_the_old_tests_match`（"encoders give no pose"、"ms old"、"tilted"、"pose is unknown"、"force overrides the release guard only"、"not while"、"needs a leg 0-5"）
  - `test_reboot_legs_follow_the_c_rule`（V2）
- `tests/test_realsession_safety.py` 新增：`test_enable_refused_after_runner_died`、`test_release_retry_default_is_guarded`、`test_open_failure_closes_machine_emulator_and_log`（monkeypatch `cls.__init__` 丟錯，斷言 `machine.close`、`emulator.close` 被呼叫）。`StubMachine`（`:20` 起）沿用，`Session(...)` 建構因預設 `kind="real"` 不需改。
- `tests/test_real_safety.py` 新增 `test_a_stop_during_certification_voids_the_start_even_after_reenable`：用既有 `SlowEnable` 與 `emu_server`（`tests/realws.py:78-92`、`:51-70`）；`_ask` 卡住 2 s（monkeypatch `realscripts.certified` 或 `_ask`，仿 `tests/test_real_drive_guard.py:21` 的 `slow`），在期間送 Stop 再 Enable，斷言沒有 Go／Run 被裝上並收到 refusal。
- `tests/test_session_ready.py:94-157`（D7）：`refusing` 的 `status()` 回 `fault`、呼叫 `release_retry(…, force=True)`；`test_release_retry_default_is_guarded` 補 force 預設。
- sim 副作用：跑 `test:changed` 的集合（`test_host_release`、`test_host_rest`、`test_host_live`、`tests/session.py` 的使用者）。`test_host_release.py:50-57` 的大 yaw release 仍過（傾斜只看 roll、pitch）。任何在傾斜時 release 的 sim 測試先回家，不默默 `force`。

**驗收**

- `tests/test_powerrules.py` 每列綠；`git grep -n '_release_guard\|"not while the pose is unknown' host` 只剩 `powerrules.py`。
- 同一個 `View` 在 sim 與 emu 給同一個 code，除了 kind 專屬碼（`not_on_kind`、`qok_bad`）。
- 既有 `test_real_*safety*`、`test_realsession_safety`、`test_link_*`、`test_session_ready` 保持綠。

**commit**：`powerrules: one rule set for power on sim, emu and real; Session safety fixes`，push。

**回退**：`git revert`。不涉及資料。

### P1.2 動詞表

**新增**：`host/verbs.py`、`host/verbtable.py`（§7.4、D11）。

**修改**

- `host/policy.py`：`POLICY = verbs.policy_for("sim")`、`REAL_POLICY = verbs.policy_for("real")`、`TAKEN = verbs.taken("sim")`、`KINDS = verbs.message_types()`；`CERTIFY_S`、`ACTED`、`refusal()` 保留（`:51-52,39-41`）。`admit()`（`:55-84`）在 KINDS 檢查之後加 `if (why := verbs.allowed(verbs.find(msg), "sim", "platform")): refuse(why)`。
- `host/served/realcmd.py`：刪 `ACTIONS`（`:18`）改用 `wire.ACTIONS`；`admit`（`:21-33`）呼叫 `verbs.allowed(v, live.spec.kind, live.rig_kind)`（`rig_kind` 由 P1.7 的 `realrig` 設定，P1.2 預設 `"platform"`）。
- `host/world.py:17`、`host/disturb.py:46`：改自 `verbs` import 動作 tuple。

**測試**（`tests/test_verbs.py`）

- `test_derived_policy_equals_previous_except_listed`：現況六個集合的字面快照＋ §7.4 的 DELIBERATE 清單。
- `test_type_level_flags_are_uniform`（D1）。
- `test_every_dispatched_kind_is_a_verb_and_back`：把 `tests/test_gate_kinds.py:11-19` 的 AST 走訪擴到 `realcmd.run`（`:64-86` 的 `kind == …`）與 legs／cal 派發。
- `test_hello_verbs_filtered_by_kind_and_rig`。
- `test_verbs_imports_nothing_heavy`：子行程 import `host.verbs`、`host.verbtable`、`host.safety.powerrules`，不得載入 mujoco、coal、numpy（`tests/test_real_no_sim_imports.py:14-18` 的樣式）。
- `tests/test_gate_kinds.py` 保留斷言，改自 `verbs.message_types()` import。

**驗收**：派生集合等於舊集合減去列出的差異；`git grep -n 'ACTIONS = ("enable"' host` 只剩 `wiremsg.py`。

**commit**：`verbs: one table derives the policies, KINDS and hello.verbs`。**回退**：revert。

### P1.3 一套租約模型與 `host/client/` 套件

**新增**

- `host/leasing.py`（§7.5）。
- `host/client/__init__.py`（重新匯出 `Client`、`Refused`、`main`、`RENEW` 以外的現有公開名；`tests/test_real_client.py:9` 與 `tests/test_real_scripts.py:10` 用 `from host import client as hc`、`hc.Client(url, timeout)`、`hc.Refused`，必須原樣可用）、`host/client/api.py`（≤ 280，原 `Client`）、`host/client/cli.py`（≤ 250）、`host/client/__main__.py`。`python -m host.client` 不變；原 `host/client.py` 刪除。

**修改**

- `host/served/realcmd.py:29-38`：claim 走 `leasing.admit_claim`，`leads` 走 `leasing.leads`；拒絕訊息：`"{type}: page #{holder} ({who}) has control: claim to take it when it lapses"`（取代「read-only until it claims」；`tests/test_real_client.py:31` 要同步改）。
- `host/policy.py admit`：`claim` 先於暫停檢查（D18）、同樣呼叫 `leasing`；non-leader 的租約動詞同上拒絕。
- `host/live.py`：`self.lease = None`（注意 `live.py` 已 300 行：先把任一純移動的小函式搬出去，P1.3 的 commit 內處理，行數不得 > 300）。
- `host/server.py config()`：`build=lambda emit: _with_lease(warming.build(keep, emit), cfg.lease)`，`_with_lease(live, lease)` 設 `live.lease = lease` 後回傳 live（`server.py:54-59`）。
- `host/snapshot.py:56`：`EXTERNAL` 加 `"lease"`（D15）。
- `host/report.py frame()`（`:208-246`）：加 `"driver": live.driver()`（sim 的 `Live` 加 `def driver(self): return self.lease.holder if self.lease else None`）、`"lease": leasing.lease_frame(live)`。
- `host/served/realframe.py:73`：`"lease": leasing.lease_frame(live)`。
- `host/server.py real_config()`：`Config(…, max_msg=4 * 2**20)`（`hwc/serve/app.py:75` 預設 64 KiB 容不下 `legs.start` 軌跡：60 s、DT 0.005 約 650 kB，`host/legs/record.py:27`）；`crankrig.crankmap` 的軌跡上限 60 000 樣本（P1.7）。
- `host/served/realcmd.power`（`:51-61`）：`force` 而沒有 `hand_on_plate is True` → 拒絕，code `needs_force_confirm`；`force` 來自非 `role: "gui"`（同源 `Origin`，與 13 §A5 `agentArm` 同一個判定）的連線 → 拒絕，code `force_human_only`（U3 已定）；sim 在 `commands.py` 做同樣檢查。
- Client：
  - `RENEW` 改讀 `hello["leaseRenewS"]`（缺時 1.0；`client.py:28`）。
  - `claim()` 送 `who`；`power("stop")` 與 `stop_script()` **永不 claim**；CLI 只對 `hello.verbs` 中 `lease == "lease"` 的動詞 claim（修 `client.py:280-283`）。
  - 新 API：`move(target, speed=1, dry=False) -> planned`（client 自己記下 `planned` 訊息）、`legs(action, **kw)`、`calrun(action, **kw)`、`take()`、`send(msg)`（Python API 的原始送出，供測試；**不是** CLI 子命令）。
  - CLI：**由 `host/client/cli.py` 遍歷 `VERBS`／`ROUTES` 自動產生**，每列的確切字串見 12 §3–§4（00-R5）；不得有手寫子命令模組，舊稿的通用 `send TYPE [ACTION] k=v…` 與 `take` 作廢（改 `claim --take`）。內建 `hello`、`frame`、`watch`、`wait`、`verbs`（印 `hello.verbs`）。`--hub dev|sim|real|emu:<port>|URL`，**預設 `dev`（127.0.0.1:8710，同現行 `client.py:43,249`），永遠不預設 real**；連上 kind=real 而指令列沒有字面 `--hub real` 時，租約動詞在 client 端拒絕；每個指令先在 stderr 印 `[REAL <device> rig=<rig> sha=<sha12>]`（12 §5）。`--timeout`；`_params` 的錯誤改成 usage error（修 `client.py:225-230`）；CLI 不產生 `--force`（`power.release` 的 `force`／`hand_on_plate` 標 `gui_only`，產生器跳過；U3 已定）。
- **P1.3b（U2＝是，已定 2026-11-28；必做）**：只收 `role: "gui"` 連線送的 `take`，agent 送被拒 `take_gui_only`；先在 hw-console 加 additive `Lease.hand(page)`（commit＋push），再 `uv lock --upgrade-package hwc`；`("claim","take")` 成為 free key，`leasing.admit_claim` 對 `action == "take"` 呼叫 `lease.hand(page)`。`hwc/1` schema 不動。

**測試**

- `tests/test_real_live.py`：重寫 `:63-75` 為 `test_first_command_takes_a_free_lease_and_another_page_is_refused`（頁 7 `power enable` 被收下；`lease.take(7, …)` 後頁 8 的 `mode` 被拒且訊息含「page #7」；頁 8 的 `power stop`、`stopScript` 收下）；新增 `test_stopscript_free_on_real`、`test_force_needs_hand_on_plate`。
- `tests/test_real_client.py`：`test_power_stop_does_not_claim`（A 持有；B `power stop` 放行且沒有 claim 被送出）、`test_claim_on_sim`（sim hub 回「claimed」且 `frame.driver == you`）；`:31` 的 `match="read-only until it claims"` 改新訊息；`:57-77` 的租約續租測試保留。
- 新 `tests/test_client_hub.py::test_client_never_defaults_to_real`、`tests/test_verbs_parity.py::{test_every_cli_round_trips,test_no_handwritten_subcommands,test_cli_none_has_reason}`（12 §6）。
- 新 `tests/test_sim_lease.py`（TestClient＋`make_app()` sim）：`test_sim_frame_carries_driver_and_lease`、`test_sim_takeover_needs_claim_after_lapse`（`STRICT_TAKEOVER` 為 True 時；用 `Lease(clock=…)` 假時鐘）、`test_restored_session_takes_the_hubs_lease`、`test_sim_claim_while_paused_is_taken`（D18）。
- 既有 `tests/test_wire_golden.py` 與 `tests/test_page_contract.py` 在 P1.5 才加欄位；P1.3 加了 `driver`／`lease` 兩個頂層 key 的 sim 幀會打破 `test_wire_golden.py:85` 與 `:16`，**故這兩處在 P1.3 就改**（`FRAME_ADDED` 加 `"driver"`、`"lease"`；集合斷言加兩 key），`P50` 在 P1.5 一併重設，過渡期 P1.3 內 `P50_BEFORE` 暫改為新量測值並註明。

**驗收**

- emu 上：未 claim 的頁面 `power enable` 被收下；第二頁 5 s 內被拒且訊息點名第一頁；5.0 s 無聲後第二頁 `claim` 成功（端到端 < 6 s）。
- `tests/test_real_client.py` 在同一個 lane 連跑 10/10 綠（flake 檢查）。
- `host/live.py` 仍 ≤ 300 行；`wc -l host/client/*.py` 各 ≤ 預算。

**commit**：`leasing: one lease model for sim and real; host.client becomes a package with every verb`（P1.3b 另一個 commit，hw-console 先）。**回退**：revert，舊 `host/client.py` 回來。

### P1.4 模式詞彙與 readiness

**修改**

- `host/modereg.py`：`ModeSpec(label, group, summary, homing=False, needs=())`；群組與摘要從 `web/control/main.js:173-179` 搬進來；`needs` 只用 08 §4.3 `missing[].code` 表的 code（00-R3）：balance `("camera","ball","tilt_cap")`、catch 與 return `("camera","ball","planner")`、rally `("camera","ball","planner")`（tennis 由 `ball` code 檢查）、其餘 `()`。**沒有 `ext`**：外部三相機只存在於研究模型（`docs/hardware/extcam.md`、`plant/extcam.py`），沒有硬體與擁有者，屬未來工作（00-R27）。
- 新 `host/safety/modegate.py`（≤ 120 行；名稱避開既有的 `host/ready.py`〔Session.open 的 await_ready〕，00-R23）：`report(live) -> dict` 產出 **08 §4.3 的 `readiness` 文件**（`rev`、`kind`、`modes:{name:{ok,stage,tier,scale,tiltCapDeg,missing:[{code,why,hint}]}}`），P1 只填 `ok`、`missing`，其餘欄位為 `null`（P5.4 填）；變動時廣播 `{type:"readiness", …}`，`readiness.get` 動詞重送（12 §3.1）。P1 規則：sim 每個模式 ready；emu／real 的 platform rig：idle、move、script ready，其餘 `missing = [{code:"stage_max", why:"P5: not on the real machine yet"}, *needs]`；crank-level：只有 idle ready，其餘 `[{code:"rig", why:"rig crank-level: no platform"}]`（`code` 只用 08 §4.3 的表，00-R3）。
- `host/served/realframe.py:25`：刪 `MODES`；`hello.modes` 來自 modereg 全八個，只帶 `{name,label,group,summary}`；`hello.readiness = modegate.report(live)`（10-C3）；`mode_of()`（`:28-29`）在 Hold 時回 `s.mode`（idle、move 或 script 標籤），Go／Run 在跑時回 move／script。
- `host/served/realsession.py:46`：刪 `MODES = ("hold","balance")`；`set_mode(name)`：idle 在任何狀態都收（同 sim `live.py:205-212`）；move／script 在 `require_on` 之後給「Hold＋標籤」；`"balance"` 維持原路徑（D4：不受 readiness 影響）；標籤 `hold` → `idle`（`:56,116,146,168`；`reallive.py:163`）。
- `host/served/reallive.py hold()`（`:151-168`）：新增 `keep_label` 參數（D9）；`_watch` 的 `over` 分支（`:265-266`）與 `realscripts.stop`（`:150-154`）傳 `keep_label=True`。
- `host/served/realcmd.py:72-76`：`mode` 檢查 `modegate`，不 ok 就帶 `missing` 拒絕；`idle`／`move`／`script` 收下並更新標籤，`live.hold(keep_label=True)`。
- `host/report.py:193`：`modes` 只帶 `{name,label,group,summary}`；sim hello 也帶 `readiness`（sim 全 ok）。
- `host/commands.py:40-52`：**modeless** move 與 script：若 `live.mode != "move"` 先 `live._set_mode("move", page)`（非 homing 模式同步完成，`live.py:228-232`）；script 同理。sim 的 `dry`：只規劃不裝上，發 `planned{dry:true}`。**V3 閘**：確認 `motion` 有純規劃縫；若沒有，在 `host/motion.py`（closure 外）加 `Motion.plan(start, target, speed, via)` 並讓 `move()` 呼叫它，**以軌跡雜湊比對確認行為不變**（鐵律 8）。
- 改名：`host/trial.py:29` `MODES` → `TRIAL_MODES`（加斷言它是 modereg 的子集）；`host/launch.py:40` → `LAUNCH_MODES`；更新匯入者（含 `tests/test_page_contract.py:93`）。
- 測試中的 `"hold"` → `"idle"`：`tests/test_real_drive_guard.py:48,88`、`tests/test_real_move.py:36,44`、`tests/test_real_scripts.py:70,89,93`（D3）。

**測試**

- `tests/test_real_live.py:45`：名稱 ＝ `list(modereg.MODES)`，且 `{n for n, m in hello["readiness"]["modes"].items() if m["ok"]} == {"idle","move","script"}`；新增 `test_mode_idle_while_off_is_taken`。
- 新 `tests/test_modegate.py`（含 `test_every_code_is_in_the_table`：每個 `missing[].code` 都在 08 §4.3 的表；`test_every_hint_parses` 見 12 §6）。
- `tests/test_host_*`：`test_move_without_mode_switch_enters_move`、`test_sim_dry_move_plans_and_drives_nothing`。
- `tests/test_real_move.py`：`test_mode_label_survives_a_finished_move`（D9）。
- `tests/test_page_contract.py:93`（`launch.MODES`）改名跟進。

**驗收**：`git grep -n '^MODES =' host` 只剩 `modereg.py`；`wire.check` 的 frame `mode` 在 `test_real_live` 的每個狀態都在 `hello.modes` 內。

**commit**：`modes: one vocabulary and readiness; move and script modeless on every kind`。**回退**：revert。

### P1.5 hello 與 frame 的新鍵

**修改**

- `host/hostframe.py`：新 `identity(kind, rig, spec, build, calib_path) -> dict` 回 `{kind, machine, machineInfo, verbs, leaseRenewS, powerWords}`，`report.hello`（`:189-194`）與 `realframe.hello`（`:32-46`）共用；`machineInfo.calibration` 在 P0 之前讀 `calib.meta`（§3）。
- `realframe.frame()`（`:49-76`）：在既有 `run.lock` 區塊內建 `pv = powerview.view(…)`，再 `power_can = powerrules.can_all(pv, ctx)`，以 §7.6 的代碼編碼寫進幀；`report.frame` 同法（sim 的 `ctx = Ctx("sim")`）。
- `tests/test_wire_golden.py`（D2）：`HELLO_ADDED` 加 `kind`、`machine`、`machineInfo`、`verbs`、`leaseRenewS`、`powerWords`；`:85` 的集合加 `power_can`；`P50_BEFORE` 改為新量測值，並新增 `P50_ADDED_MAX = 160`（新增位元組上限）斷言。`HELLO_ADDED` 另加 `readiness`。**禁止重錄黃金 hash**（00-R29）：`test_wire_golden` 在雜湊前就剝掉 `FRAME_ADDED`／`HELLO_ADDED`（`tests/test_wire_golden.py:14-20`），新增 key 只要加列；`tests/goldens/darwin-arm64-accelerate/` 與 `linux-aarch64-openblas/` 兩份必須**不變**，有變就是回歸（而且重錄 Linux golden 需要 Linux 機器，雲端預設不用）。

**測試**

- `tests/test_real_live.py:88-91`：`set(rf) ^ set(sf) == set()`（兩邊都有 driver、lease、power_can）、`set(rh) ^ set(sh) == {"ret","rally","sim"}`、`set(rf["host"]) - set(sf["host"]) == {"joints","link","tick","failed"}`。
- `tests/test_page_contract.py:21-24`：`HELLO_PRESENT` 加 `kind`、`machine`、`machineInfo.kind`、`machineInfo.rig`、`verbs`、`leaseRenewS`；`:63-68` 的 frame 區段加 `lease`、`power_can`。
- `test_power_can_matches_check`：對 200 個隨機 emu 幀，`power_can[a] is None ⇔ verdict(a).ok`。

**驗收**

- `wire.check(hello, frame, robot) == []`（sim 與 emu）。
- hello 增量 ≤ 8 kB；中位數幀增量 ≤ 160 B（D2）。
- 幀建構 p99 增加 ≤ 0.2 ms：在安靜的 felix 以 `SP2_LOCAL=1 sh tools/rtf.sh` 量測。

**commit**：`hello/frame: kind, machineInfo, verbs, power_can on sim and real`。**回退**：revert（黃金 hash 本來就不動）。

### P1.6 playground 操作每一種 kind

**新增**（`web/control/`；純邏輯與 DOM 分離，node 可測）

- `lease.js`（≤ 140）：`leaseView({driver, lease}, you, now) -> {text, tone, mine, free, canClaim, canTake}`；`makeLease({send, bar, visible})`：每 `leaseRenewS` 送 `claim`，**僅在 `mine && document.visibilityState==='visible'`**；晶片顯示「you drive」／「free: your first command takes control」／「#3 agent drives · Take control in 2.4 s」或「Take control」。
- `modebar.js`（≤ 120）：`modeList(hello) -> [[name,label,summary,group]]` 讀 `hello.modes`；`gate(readiness, name) -> {ok, missing}` 讀 `hello.readiness.modes`（及 `{type:'readiness'}` 廣播）；`lockModes(bar, hello, why)`；不 ok 的模式 disabled，title 逐字顯示主機的 `missing[].why`。
- `machinepill.js`（≤ 80）：`pill(hello, frame) -> {text, tone}`；狀態字 `REAL · connected`／`REAL · link down (why)`／`REAL · no device`／`EMU`／`SIM`（`frame.machine.link`，13 §A7）＋另一個 hub 的連結；設 `document.title = "[REAL] Stewart"` 並在頁頂畫 3 px 邊框（REAL 紅、EMU 琥珀、SIM 藍）。
- **每個可操作的控制項加 `data-verb="type.action"`**（值等於 12 的 `type.action`，元素 id 等於該列 `widget`）；這是 GUI 一半的對等掛鉤（06 P3.8、09 A3.0、10-X4 都依賴它，00-R7）。

**修改**

- `power.js`：刪 `CAN`、`can`（`:10-17`）；`frame(p, can)` 依 `frame.power_can` 上色；Release 二段式（第一次按顯示「Confirm release」3 s，第二次才送）；`power_can.release` 為守衛代碼（tilted、reads_stale、qok_bad、pose_unknown）時出現「Force…」連結，需勾「my hand is on the plate」＋二段式，送 `{force:true, hand_on_plate:true}`；**E-stop 永遠可按**（DV8；改 `:98`）；`power_can.reboot.legs` 每條腿一列。
- `status.js:112-127`：`gateFrom({up, paused, off, lead})`、`whyNot(g, {verb})`：因租約而不可用時說「Another page drives (#3 agent): Take control」；動詞存在與否由 `has(hello, type, action)` 決定；刪 `sim`／`real` 旗標與 `WHY.real`。
- `main.js`：刪 `modes` 字面（`:173-179`）與 `real` 旗標（`:66,214`）；接上 lease、modebar、machinepill；Pitcher、Disturb、Return、Rally 卡、Stream 藥丸、`ranges` 詢問只在 `hello.verbs` 有該動詞時建立（取代 `main.js:125` 與 `catch/pitcher.js`、`disturb/card.js`、`catch/view.js` 的 `sim == null` 鎖；它們對 `f.sim` 的資料存在檢查保留）；**先拆再加，目標 ≤ 280 行**。
- `bar.js`：`makeBar({modes: modeList(first)})` 與 `lockModes`；租約晶片與機器藥丸放進 bar 右側群組。
- `refusals.js:8-11,18`：ROUTE 加 `claim: 'lease'`、`ranges: 'target'`、`legs: 'legs'`、`calrun: 'legs'`、`cal: 'legs'`；PROTO 加 `claim|legs|cal|calrun`。
- `hostwords.js` 保留（它引用主機數字），其預設由既有 `test_the_pages_word_defaults_are_the_hosts`（`tests/test_page_contract.py:70-84`）鎖住。
- `host/leasing.py`：`STRICT_TAKEOVER = True`（D10）。

**測試**

- node：新 `tests/control_verbs.test.mjs`（掃 DOM：每列有 widget 者恰有 `data-verb` 元素、每個 `data-verb` 對得上一列；負向案例：注入假列必須失敗；12 §6）。
- node：新 `tests/control_lease.test.mjs`（每個晶片狀態、隱藏時續租停止、takeCountdown）、`tests/control_modebar.test.mjs`（不 ready 的模式 disabled 且帶 missing；名稱等於 `hello.modes`）、`tests/control_power.test.mjs`（二段式時序、force 只在守衛代碼出現、E-stop 永遠可按）。
- node 既有：`tests/control_cards.test.mjs:62-67` 刪掉 `can()` 斷言（規則已在 Python，由 `test_powerrules` 覆蓋）；`tests/power_window.test.mjs` 與 `tests/control_gate.test.mjs:16-35`（`gateFrom` 的 `real` 旗標、`WHY.real`）依新簽名更新。
- Python：新 `tests/test_playground_emu.py`：以 `tests/realws.py emu_server(booted=True)` 驅動頁面的**確切訊息**，訊息清單來自一份 JSON fixture（`tests/fixtures/playground_msgs.json`（10-X5 的同一份）），node 測試也讀同一份：claim → enable → `move`（dry）→ move → stopScript → stop → release（二段式在頁面端，主機只收到一次）；斷言每個結果與 hello 身分為 EMU。
- `tests/test_sim_lease.py::test_sim_takeover_needs_claim_after_lapse` 在此步轉為對嚴格模式斷言。

**UI 選項（口味；加粗為建議）**

| 面向 | A | B | C |
|---|---|---|---|
| 租約 UX | **沒人持有時隱含取得；他人持有時明確「Take control」；僅可見時續租** | 一律明確（沒按 Take control 前全部鎖住，即 zmove 的模型明文化） | 連線即自動 claim（zmove 現況），否決：開一個分頁就會從 agent 手上搶走控制 |
| Release | **3 s 內二段式；Force 藏在「手在板上」勾選後** | 長按 1.0 s | 彈出確認對話框 |
| 機器身分 | **bar 藥丸＋document title＋彩色頂邊** | 只在 REAL 時整條橫幅 | 3D 視圖浮水印 |

**驗收**

- `test_playground_emu` 10/10；node 三個新測試與被改的既有測試全綠。
- felix 上對 scratch 埠的 emu hub（§9 E3）：隱藏頁籤讓 agent 在 ≤ 6.0 s 內 `claim`。
- 依賴 P1.0 預拆（13 §A1）；`main.js` ≤ 280 行；`git grep -n "const CAN" web` 在 P1.8 後為空。

**commit**：`playground: lease chip, modes from hello, power from power_can, two-press release`。**回退**：revert（頁面靜態，重新載入即可）。

### P1.7 crank-level rig 與 Bench 工具

> 硬依賴 P0.5（calstore）。本步分兩個 commit：**7a 後端**、**7b 網頁**。

**新增 `host/crankrig/`**（每檔 ≤ 300；import 一律寫全名，`host.crankrig.verbs` ≠ `host.verbs`）

- `crankmap.py` ← `host/legs/safety.py`（名稱避開 `host/limits.py`、`space/limits.py`，00-R23），除下列外不變：`minjerk(u)` 改為 `host.plan.min_jerk(u)[0]`（`plan.py:50-53`，在 closure 內但只呼叫；u ∈ [0,1] 時夾制無作用）；legs 的 `MODES`（`safety.py:26`）改名 `RUN_SHAPES`；`MAX_TRAJ = 60_000` 樣本；`th_q`、`q_th` 成為**單一來源**（`host/cal/boardcal.py:48-50` 與 `host/cal/boardrun.py:61-63` 改 import）；新增 `theta_of_frame(frame) -> list[float]`（legs rig 取 `frame.legs.theta`，platform rig 由 `frame.host.q`（度）經 `q_th`）。
- `run.py` ← `host/legs/run.py`，不變（改 `from host.legs import record`，D12）。
- `engine.py` ← `host/legs/engine.py`：所有 power 呼叫走 `session.power`（`begin_enable`、`do_stop`）；`try_release` 與重試迴圈刪除（`:148-158,219-240`）——G474 的「confirm」拒絕直接回頁面，二段式的第二次才送；刪 `status_txt`、`status_seq`、`done`、`result`、`cid`（`:9,42,47,63-65,253-257`）；動詞丟 `ValueError`，不回 `{ok:false}`。
- `verbs.py` ← `host/legs/ops.py` 的邏輯，去掉 HTTP 與 ctl 兩個門：`legs.start`、`legs.pause`、`legs.resume`、`legs.move`（run 或 ramp 進行中拒絕）、`calrun.trim{leg,deg}`、`calrun.zero.apply{source:"manual",legs,truth_deg,expect_rev}`、`calrun.current{ma:[6]}`、`fold_zero`（內部，經 `calrun.zero.apply`）；持久化走 `calstore.update(actor, reason, fn)`；zero 超過 `MAX_ZERO`（`calib.py:42`）的 trim 記入 calstore 的 `trim_pending`（P0.5），取代 `zero-unbounded.json`（`ops.py:97-98` 刪除）；`current` 不再戳 `m.expect`、`m.cfg_sent`（`ops.py:123`），改呼叫新增的 `RealMachine.set_calib(new)`（`realmachine.py`，closure 外），在它的條件變數內同時更新。
- `loop.py`：`LegsLoop(engine, hz=200)`，受守衛的執行緒；tick 與動詞在 `rig.lock` 序列化，磁碟寫入在釋放鎖之後；失敗設 `rig.failed`，`RealLive` 與 `runner.failed` 同樣對待；`host/legs/looptime.py` 原樣搬來（週期統計與 `realrun.jitter` 的統一屬 P4.3）。

**修改**

- `host/machsel.py`：`--rig platform|crank-level`（env `SP2_RIG`，預設 platform）；`server_cli` 的 env 預設 `SP2_MACHINE`；`emu + crank-level` 給 `{"plant":"crude","seed":3}` 的 emu（`daemon.py:167`）：一條規則；`run_real`（`:125-129`）在 P1.8 刪。
- 新 `host/served/realrig.py`：`attach(live, rig, runs_dir)`，設定 `live.rig`，對兩種 rig 提供 06 §10 要求的介面 `rig.rezero(truth_rad, legs, keep_fraction, actor, reason)`、`rig.start_traj(samples, dt, peak, gate)`、`rig.run_phase()`、`rig.trim(leg, deg)`、`rig.current(ma)`。legs rig：ready 之後停平台 runner（如 `engine.py:35`）、啟 `LegsLoop`；加 `frame["legs"] = engine.snap` 與 `hello.machineInfo.rig`；`realcmd` 的 `legs.*` 導向 `crankrig.verbs`。`calrun.*` 不分 rig 一律導向新 `host/calverbs.py`（本步建立，只含 `calrun.zero.apply{source:"manual"}`、`calrun.trim`、`calrun.current`，經 `live.rig` 執行；P3.5 再加 `cal.*` 與其餘 `calrun.*`）——沒有第二個校準分派模組（不新增 `host/realcal.py`）。`RealLive.stop()` 的順序：先停 `LegsLoop`（`do_stop`），再 `session.close(stop=True)`（`runner.stop()` 可重入：`daemon.py:199-201` 的現況）。`reallive.py` 一次拆完（10-C9、00 §7）：stop 執行緒與 epoch 邏輯搬到 `host/served/realstops.py`，`drive`（`:135-149`）、`hold`（`:151-168`）、`_watch`（`:253-269`）搬到 `host/served/realdrive.py`（行為不變、單獨一個 commit；`tests/test_real_no_sim_imports.py` 的 `MODULES` 加 `host.served.realdrive`），並加 `companions: list` 掛鉤；`reallive.py` 降到 < 230 行。P2、P3、P5 只往這些檔案新增。
- `host/served/realcmd.run`：加 `legs`（→ `crankrig.verbs`）、`calrun`（→ `host/calverbs.py`）分支。**`calrun.zero.apply` 是唯一呼叫 `rezero.rezero(session, truth, legs)`（`rezero.py:61`）的入口**（06 G4、00-R2）：兩種 rig 都經它，P1.7 只收 `source:"manual"`（`truth_deg` 由人提供），P3.5 加 `board`、`skip`；機器 off 或 stopped 才收；`expect_rev` 不等於 store 的 rev 就拒絕。
- `realframe.frame`（legs rig）：`host` 區塊照舊（power 由 Status），`q` 與 joints 凍結在最後可解姿態；頁面把 3D 視圖灰掉並蓋「crank-level: platform not drawn」。
- `host/legs/replay.py`：改經 `host.client` 的 `legs start`（`--hub`），不再 `urllib` 打埠。

**7b 網頁**

- 新 `web/control/bench/legs.js`：六腿表（讀到的 theta 對指令）、trim ±0.1／±1、arrive／roundtrip 到 θ 與 peak、pause／resume、current（僅 off）、run 進度與 stat。
- 新 `web/control/bench/ztool.js`、`bench/gauge.js`（自 `web/zmove/gauge.js` 搬來）：platform rig 的 Z 工具，用 `move` 與 `move dry`。
- `plan.js`：`PLANS = {operate, bench}` 與 `workspace.js` 切換器（版面選項 B，待 **U7**）；`web/control/win/phone.js:19` 的 `GROUPS` 由現行 PLAN 派生（修掉重複清單）。

**測試**

- 新 `tests/test_crankrig_emu.py`（標 slow，如 `tests/test_legs_emu.py:21`），經 `host.client` 對 `make_app(machine=emu, rig=crank-level)`：`test_refuses_to_start_before_enable`、`test_a_traj_run_leaves_a_stat_line_in_its_file`、`test_the_replay_has_the_same_command_and_a_like_delay`、`test_a_gate_stops_a_run_and_the_machine_holds`、`test_a_traj_must_start_where_the_legs_are`、`test_move_refused_during_run`、`test_release_guard_skips_pose_and_tilt_only`、`test_trim_persists_via_store`、`test_current_only_while_off_and_reaches_config`、`test_zero_apply_manual_is_the_only_rezero`（`git grep -n "rezero.rezero(" host` 只剩 `calrun.zero.apply` 的處理器）、`test_zero_apply_refuses_stale_rev`、`test_loop_overruns_under_one_percent`、`test_rig_switch_requires_restart`（Q4）。
- `tests/test_legs_pure.py`、`tests/test_legs_record.py`：import 路徑改為 `host.crankrig.crankmap`／`.run`，斷言不變。
- node：`tests/control_bench.test.mjs`（`legs.js` 的純表格邏輯、gauge 對映）。

**驗收**

- 舊 `tests/test_legs_emu.py` 的每個情境都有通過的 hub 版孿生。
- felix 上 legs 迴圈週期 p99 ≤ 7.5 ms、60 s 內 overruns ≤ 1 %（平台 tick 不在跑）。
- run 檔頭欄位相容：`test_unknown_header_and_end_keys_are_ignored` 綠。

**commit**：`crankrig: the crank-level bench as a rig of the one owner`（7a）與 `bench workspace: legs table, Z tool`（7b）。**回退**：revert（舊 daemon 還在樹上直到 P1.8）。

### P1.8 刪除舊入口並把消費者指向 hub

**先改指（DV4）**

> **已被 10-C5／00-R19 取代**：消費者不移植，只停用；P3.6／P3.7 一次重寫成 hub 程式（`calrun.board.record`、skip 監視）。

- `vision/camd.py:44,52-58`：**刪除** `legs_status()`（`boardcal.retime` 已用 run ticks，10-C5）。
- `host/cal/boardrun.py`（`go`）、`host/cal/skipwatch.py`（`check`、`lg()`）、`ident/skiplanding.py`：**刪除**打 `LEGSD`（`boardrun.py:31`、`skipwatch.py:51`、`skiplanding.py:76`）與 shell out `lg`（`skipwatch.py:212-235`、`skiplanding.py:67`）的程式碼；入口改為 `raise SystemExit("disabled until P3.6 (U14)")`（skip 類寫 P3.7）。純分析函式（`boardrun.design()` 等）保留給 P3.6 引用。
- 測試 `test_theta_of_frame_agrees_across_rigs`：emu crank-level rig 與 emu platform rig 在 pose 0 比對，≤ 0.05°（P3.6 的板錄製會用到）；`test_frozen_consumers_say_why`：三個停用入口的 `SystemExit` 訊息含 `U14`。

**刪除**

- `host/legs/{daemon,page,ops,engine,run,safety,looptime}.py`（已搬）。**保留** `record.py`、`runstat.py`、`protocol.py`、`frf.py`、`gap.py`、`replay.py`、`__init__.py`（D12）。
- `host/realconsole.py`；`realsession.serve` 與 `main`（`:231-269`）及其 import（`:35`、`:24-25,29`）；`machsel.run_real`（`:125-129`）。
- `web/zmove.html`、`web/zmove/*`。
- 測試：`tests/test_legs_emu.py`、`tests/test_legs_signals.py`（信號語意已由 `tests/test_real_signals.py:42` 對 hub 覆蓋）；`tests/test_realsession_safety.py:79-140` 中依賴 `serve`／console 的測試（`test_sigterm_and_sighup…`、`test_a_signal_handler…`、`test_a_first_sigterm…`、`test_the_console_takes_power_reboot…`）——它們的 SIGTERM／SIGHUP／close 覆蓋留在 `test_real_signals.py`，reboot-leg 的覆蓋搬到 `test_real_client`（`power reboot --leg`）；**`test_force_is_the_release_guards_alone_and_a_leg_reaches_the_machine`（`:106` 起）不依賴 console，保留**；`tests/test_link_hostsafety.py:247-258`（console 解析）；`tests/test_real_move.py:50-56` 改為 `test_the_control_page_serves_the_bench_modules`（`/control/bench/ztool.js` 回 200）。

**修改**

- `tests/test_real_no_sim_imports.py:10`：`MODULES = ("host.served.realrun","host.served.realmachine","host.host","host.served.realsession","host.served.reallive","host.crankrig.engine","host.verbs","host.safety.powerrules")`。若 `realsession` 或 `reallive` 經 `balance.*` 載入 mujoco（`reallive.py:277-278` 與 `realsession.py:197-204` 都是函式內 lazy import），維持 lazy（Q10）。
- 文件：只修指到已刪入口的列——`CLAUDE.md:44`（realsession console 列）與 `docs/entrypoints.md:15,32,37` 中的 zmove／legs／realsession 列；整份改寫屬 P4.6。

**驗收**：`git grep -nE "legs\.daemon|zmove|realconsole|run_real|:8740|ctl/status.txt" -- ':!docs' ':!tests/test_frozen_consumers*' ':!tests/test_bench_jog_guard.py'`（兩個排除檔只為斷言「不存在」或當拒絕樣本，2026-11-29） 為空（停用而非移植，所以可達成）；合併閘綠；closure-guard 報 0。

**commit**：`retire the second owners: legs daemon, console, zmove; consumers read the hub`。**回退**：revert（檔案回來），但 felix 切換**尚未發生**時才可；之後的回退見 P1.10。

### P1.9 讓序列埠擁有者看得見

**新增 `core/owner.py`**（≤ 100 行）

```python
OWNER = paths.state() / "run" / "serial.owner"      # P4.1；之前：~/sp2-state/run/serial.owner
def claim(device: str, label: str) -> None          # 原子寫 JSON {pid, label, device, since, git}；他人活著則拒絕
def release() -> None                               # 只在 pid == 自己時刪除
def read() -> dict | None                           # 檔案不在或 pid 已死（os.kill(pid, 0)）→ None
def describe() -> str                               # "held by <label> pid <n> since <iso>"
```

**修改**

- `machsel.open_machine`（real kind）：`machine.open()` 之後 `owner.claim(device, f"host.server {spec}")`；`Session.close` 呼叫 `release()`。
- `linkio.SerialTransport` busy 路徑（`linkio.py:72-76`）：錯誤訊息附 `owner.describe()`；`exclusive=True` 仍是鎖本身，`serial.owner` 只負責點名（諮詢性）。
- `bench/jog.py main()`（`:269-288`）：先 `owner.read()`，有活的擁有者就拒絕（「the G474 is owned by …; reflash to the bridge image only after it is released」），否則 `owner.claim(port, "bench.jog")`。
- `lab:15`：預設埠改 8745（D17）。
- `bench/recover.py`、`bench/hang_hunt.py` 經 `Session.open`，因此自動 claim。

**測試**：`tests/test_owner.py`：`test_busy_error_names_owner`（兩個行程搶同一個 emulator pty）、`test_stale_pidfile_ignored`、`test_bench_refuses_when_owned`、`test_release_only_removes_own`。

**擴充（13 §A3、§A4）**：`bench/fwlog.py`、bridge 類 bench 工具與 `ident/camlatency.py` 也先 `owner.read()`；`ident/live.py` 的 `record_can` 刪除、改由 `calrun.record{step:"can"}`；`fw.log` 動詞（P1.9b）讓 hub 代讀 `LOG!`／`TRC!`。

**驗收**：輸掉的行程的錯誤訊息含贏家的 label 與 pid。**commit**：`serial.owner: say who holds the G474`。**回退**：revert（owner 檔是諮詢性）。

### P1.10 felix 切換（使用者在場）

**前置條件，逐項確認**

1. P0 已部署（calstore）。
2. P4.1、P4.2 已合併；`com.stewart2.sim` 服務 main ≥ 24 h。
3. P1.1–P1.9 已合併；emu 浸泡 E3 已通過。
4. **若 rig 為 platform**：`web/assets` 與 `motion_space.json` 是 crank 108.6——felix stamp-day lane（pid 39508、42291，快照 `/tmp/sp2-run-3ba6e417…-45130`）綠完後**立刻以 `deploy/harvest-assets.sh` 收割**（13 §A11，必須在 `felix-gc` 之前），且 `calib.meta.crank_mm` 與 rig 相符（P0.6）。
5. D13：`~/deploy/real`（07 §8.6 的 symlink；舊稿寫 `~/deploy/sp2-live`）有 `web/assets` 與 `motion_space.json`（hello 需要 twin）。
5b. P1.11（agentArm）、P1.12（fatal exit 75 與 plist）、P1.13（pill 連線狀態、`real:sn:`）、**P1.14a–c（legsd 收攏、單一加速度規則、校正動詞）**已合併。
6. U1、U12、U13 已回答。

**逐步指令表**（A＝agent，U＝使用者）

| # | 誰 | 動作 | 通過標準 |
|---|---|---|---|
| 0 | A，唯讀 | 記錄現況：`felix '~/tmp/sp2/bin/lg st; lsof -n /dev/cu.usbmodem11301; ps -p 18706,18708,93979,94302; shasum -a 256 ~/tmp/sp2/calibration.current.json'` | 已記錄 |
| 1 | U | 確認實體 rig（板有沒有裝）與板靜置在 pose 0 或其擋塊上；手放在電源開關旁 | U 說 platform 或 crank-level |
| 2 | A（U 同意後） | 停 skiplanding：`kill -INT 93979`（它是客戶端，不是擁有者） | pid 消失 |
| 3 | U／A | 若 daemon 回報 on 或 stopped：只在 pose 0 `lg off`，否則 `lg stop` 由 U 決定。**現況是 `fault`、驅動全 off，此步略過** | state 為 off 或 fault |
| 4 | A（U 同意後） | `~/tmp/sp2/bin/lg quit`。它是優雅的：`ops.Quit` → `main()` 的 `session.close(stop=True)`。**絕不用普通 SIGTERM**：felix 那版沒有 handler。後備：`kill -INT 18708`（到 `except BaseException` 與 `eng.shutdown`，z-wt `daemon.py:66-71`） | `lsof` 該裝置於 5 s 內為空 |
| 5 | A | 以 `cp`（**不用 `mv`**）把 `calibration.current.json` 複製到 `~/sp2-state/calibration.json`，比對 sha256；跑 `tools/calimport.py`（P0.7） | sha256 一致 |
| 6 | A | 寫 `~/sp2-state/env/real.env`：`SP2_MACHINE=real:sn:<USB serial>`、`SP2_RIG=<步驟 1>`（07 §8.1，00-R21）；`sh deploy/deploy-felix.sh real <sha>`（07 §8.6；首次 bootstrap 由它呼叫 `deploy/install.sh real`） | `launchctl list com.stewart2.real` 有 pid |
| 7 | A | `host.client --hub real hello` | `kind: real`、rig 正確、`power: off`、`calibration.legacy: true`；`serial.owner` 點名 `com.stewart2.real` |
| 8 | U | 從 `~/deploy/real`（同一個 sha 的 worktree）重啟 camd（`open -a Terminal …camd.command`；TCC 限制，agent 不做；camd 的 launchd 化屬 P3.10） | `GET :8751/status` 正常（`legs_status` 已刪，10-C5） |
| 9 | U | 閘 **H2**：在 playground 按 Enable | 6 s 內（`ENABLE_TIMEOUT = 6.0`，原 `engine.py:27`）變 on，沒有 `jump` fault |
| 10 | U | 閘 **H3**：在 pose 0 用二段式 release | off |
| 11 | U＋A | 閘 **H4**：第一個動作（platform：Z +2 mm、speed 0.2；legs：`legs move all <θ+1> --peak 3`） | 抵達；追蹤誤差 < 4°（`HOLD_ERR = RAMP_ERR = 4.0`，原 `safety.py:17`） |
| 12 | A，U 在旁 | 閘 **H5**：同一個 Z move 經 `host.client` | 結果相同 |

**回退**

1. `launchctl bootout gui/$(id -u)/com.stewart2.real`。
2. 確認 `lsof` 該裝置為空。
3. `sh -c 'nohup ~/tmp/sp2/bin/lg start >/dev/null 2>&1 </dev/null &'`（腳本會在 `$CTL/status.txt` 出現後印狀態；注意它對 nice 5 的警告）。
4. `z-wt` 與 `lg` 保留到 P4.5（切換後穩定 7 天）。

---

### P1.14 legsd 完全收攏到 host.server（**必做**；使用者 2026-11-29「這份一定要處理」，經 Master）

使用者重申架構圖：**host.server 是唯一擁有者；動詞表只有一份、安全規則只寫一次、校正檔只有一個**。legsd（:8740）的 arrive／roundtrip／traj、EASE、RUN_PEAK、TH 範圍、gate／stat 與 `lg zero` 是第二個擁有者（第二份動詞表、第二套安全規則、第二個校正入口）。實測 z-wt 9f6172e0：`host/legs` 共 1,713 行，其中約 300–400 行是重複的運動模型；link 層已重用 `host.served.realsession.Session`。

| 步 | 內容 | lane | 依賴 | 通過標準 |
|---|---|---|---|---|
| P1.14a | 加速度上限 5,000 deg/s²（曲柄，實機；17-limits 第 37 列）**只**在 host.server 的安全層寫一次：`host/safety/accel.py` 是唯一來源（main d723dfd2 撤回了 legsd 的副本）；腳本認證（`realscripts` 的 script_check／home_plan 算每個取樣的曲柄 \|Δv/Δt\|）與 crankrig 的 arrive／roundtrip／traj 認證都呼叫它；real／emu 的 frame 路徑每 tick 偵測，超過就 Stop＋記錄（偵測器，不平滑） | Lane E | 列車分支 train-step6（crankrig 在列車上） | 超過上限的 excite／traj／cosine 被拒並指出時間與腿；全 repo 只有 `accel_bound.py` 定義這個數字（grep 測試） |
| P1.14b | legsd 的運動模型併入 host.server（即 P1.7 的 `host/crankrig/` 與 P1.8 的刪除，在此改為**驗收硬條件**）：`host/legs` 只留 host.server 實機後端需要的模組（link I/O、stall／fault 恢復、迴圈計時），不再是有自己動詞的 daemon；:8740 沒有動詞 | Lane A | P1.7、P1.8 | `host/legs` 沒有 arrive／roundtrip／traj／EASE／RUN_PEAK／TH／gate；`rg -n 8740` 只剩退役註記；動詞表測試只有一份 |
| P1.14b2 | **crank-level 台架不是第二個運動堆疊**（協調者 2026-11-29 驗 096eed4f 時發現）：`host/crankrig` 有自己的 Engine 與 200 Hz loop、自己的 `legs.*` 動詞（move／start／pause／resume）、自己的限制（TH_MIN／TH_MAX、MOVE_PEAK_MAX、RUN_PEAK、TRAJ_TH_MAX、HOLD_ERR／RAMP_ERR）、自己的 minjerk／cosine／EASE；`host/shadow/anchor.py` 又有一份 `min_jerk`。架構圖：「實機 G474 含拆腿台架」是同一台機器的一種 rig，**只差運動學映射**（platform：pose → IK → 曲柄；crank-level：曲柄空間恆等）。做法：同一組 move／script／stream 動詞（目標用該 rig 的座標）、同一個規劃器（`host/plan.py`）、同一個安全層（rig 相依的限制是資料：platform＝認證空間，crank-level＝θ 範圍；加速度上限共用 `accel_bound`）、同一個 tick（`realrun`）、同一個錄製（tape）；`crankrig` 只剩 rig 的映射與它的資料 | Lane A | P1.14b（096eed4f） | **結構驗收（取代原本以 `host/crankrig` 定義數為準的代理指標：4f50adbc 只是把它搬成 `host/crank*.py`）**：全 repo 各只有一份——一個 Host／引擎（rig 只靠 `rigmap`／`rigdata` 不同）、一個腳本執行器（含 pause／resume，兩個 rig 共用；arrive／roundtrip／traj 是 REGISTRY 的腳本形狀）、一個 move 規劃器、一個 stream 濾波器（限制來自安全層與 `accel_bound`，不另立 FOLLOW_V／FOLLOW_A）、一個 power 處理器（release 的守衛依 rig 資料）、一個恢復階梯、一個 `Refused`、一個 ENABLE_TIMEOUT；沒有 `crank*` 模組；守衛測試逐項釘住（以類別／函式角色計，不以檔名計）；平台的實機 stream 也要建好（P1.14 完成定義 1） |
| P1.14f | 控制與硬體入口一份：`bench/*` 與 `ident/camlatency.py` 不開序列埠、沒有自己的 HTTP 路由（經 host.client 或退役）；`serial.Serial(` 只在 `host/link/linkio.py`；`real*` 收斂為一個 `RealMachine`（19 §10.2） | Lane C | P1.2、P1.8 | 19 §13-A、§13-D 綠 |
| P1.14g | 常數註冊表：每個常數一個擁有者，同名不同義改名（19 §7、§11） | Lane D | 與 Lane A 的系列錯開 | 19 §13-B 綠 |
| P1.14h | FK／IK 一份（`balance/kin.py`；向量化副本以位元等價測試對 `CrankIK`，再改為由它產生） | Lane D | 下一個 stamp day（closure；X71） | 19 §13-G 綠 |
| P1.14c | 校正管理動詞：`lg zero` 與相機重新歸零（visualhome／skipwatch）改為 host.server 的 `calrun.zero.apply{source:"camera"\|"manual"\|…}`（00-R2，唯一呼叫 `host/cal/rezero.py` 的入口）；camd → host.server → 唯一的校正檔 | Lane A（verb）＋ Lane E（camera source） | P1.14b、P3.8（calibrate） | 校正檔只由 `calrun.zero.apply` 寫；camd 不再直寫；`lg zero` 刪除 |
| P1.14d | 實機驗收（**P1.10 之後**，Master 執行）：host.server 驅動實機並重現今天的基準——24 個邊緣 roundtrip 最大 2.7°、傾斜序列最大 1.64°、z 脈衝 5,000 相機判定乾淨 | Master | P1.10 | 三項都達到；加速度超過 5,000 的指令被 host.server 拒絕 |
| P1.14e | **唯一實作稽核與守衛**（使用者 2026-11-29：「anything should be exactly one implementation, do not have the same mistake as legsd ever again」）：逐項列出 repo 內同一概念有 > 1 個實作的地方，對照架構圖的格子（介面三個 → host.server〔指令表、安全規則、影子模擬、校正管理〕→ 機器三選一 sim＝MIL／emu＝SIL／real＝HIL；camd 只把校正與跳齒送進校正管理）：動詞與 ctl 入口、安全限制與常數、校正檔寫入者、序列埠開啟者、運動模型（規劃／ease／cosine）、錄製格式、DT／HOME 常數、FK／IK、頁面上的計算。每項給出「唯一的那份」與移除它的計畫列（沒有就新增列）；再把可機器檢查的寫成 repo 規則測試（某常數／動詞只在一個模組定義、只有 host.server 開序列埠、只有 `calrun.zero.apply` 寫校正檔） | Lane D（稽核，唯讀）→ 各列 lane | 無（稽核立刻開始）；守衛測試隨 P1.14a–c 落地 | 稽核表進 `19-one-implementation.md`；每個重複都有歸屬列；守衛測試在 main 綠 |

**P1.14 完成定義（使用者 2026-11-29「先把平台斷電，等到連續、離散的整個動作模型確定乾淨，不要再有第二份實作…再回報給我」；平台已斷電，實機時窗暫停到此全過）**：
1. host.server 是唯一的指令表；move／script／stream（連續＋離散）在 sim／emu／real 三種機器都能跑。
2. 安全規則只在 host.server（含 5,000 加速度上限）；legsd／`host/legs`、臨時腳本、前端沒有任何速度／加速度／θ 限制、gate、EASE。
3. 校正只有一個入口：camd → host.server → 唯一校正檔；`lg zero` 沒有獨立寫入路徑。
4. `host/legs` 只剩 host.server 呼叫的 link／恢復／迴圈計時模組；:8740 沒有自己的動詞（或已退役）。
5. grep 找不到第二份運動實作（arrive／roundtrip／traj／minjerk／EASE／RUN_PEAK…）。
回報（協調者 → Master → 使用者）附 commit、刪除／搬移的模組清單、grep 證據；Master 自行驗碼。

**順序**：P1.14e（稽核 ✓ 19-one-implementation.md）∥ P1.14a ∥ P1.14b → P1.14b2 → P1.14c；P1.14f ∥ P1.14g（錯開 Lane A 的檔）；P1.14h 於下一個 stamp day → P1.10（前置條件加上 P1.14a–c）→ P1.14d。**不變式（從現在起每個 lane 的 brief 都帶）**：任何規則、限制、動詞、寫入者、運動模型只有一份，放在架構圖的那一格；別處 import，不複製、不開「暫時的」第二條路——即使是 Master 或協調者要求，也改送到 host.server。**過渡**：Master 已停掉所有經 legsd／:8740 與臨時腳本（zpulse／rtrun／stepup／followstep）的實機運動，實機時窗等 P1.10 之後才恢復，所以 P1.10 是實機測試的關鍵路徑。

## 9. emu 先行驗證與硬體閘

| 階 | 在哪 | 內容 |
|---|---|---|
| E1 | oscar（輕） | 純 Python 測試（`test_powerrules`、`test_verbs`、`test_readiness`、不含 pty 的 `test_owner`）與所有 node 測試 |
| E2 | felix，經 `tools/run.sh` | emu 驗收：`test_real_live`、`test_real_server`、`test_real_safety`、`test_real_client`、`test_real_move`、`test_real_drive_guard`、`test_real_scripts`、`test_playground_emu`、`test_crankrig_emu`、`test_sim_lease`、`test_session_ready` |
| E3 | felix，scratch hub，**無硬體** | `host.server 8739 100.118.39.104 --machine emu --rig platform`（再以 `crank-level` 跑一次），`SP2_ALLOW` 放行 oscar；使用者試 playground；agent 經 `host.client` 對它跑 P1.10 步驟 9–12 的序列。通過：整個序列連跑 3 次，除預期的拒絕外沒有拒絕，且隱藏頁籤讓 agent 在 ≤ 6 s 內接手 |

硬體閘（使用者必須在場，每一次）：H1 擁有者切換；H2 第一次 Enable；H3 第一次 Release；H4 第一個動作；H5 第一個 agent 驅動的指令；H6 任何 force release（僅人）。agent 不得在未取得使用者於該 session 內明示同意時對實機下指令（max-physical-lab「agent 不碰實機」；U12）。

## 10. closure 與 hwc 約束及繞法

| 約束 | 對 P1 的影響 | 繞法 |
|---|---|---|
| `host/fwpower.py` 在 closure | sim 模型不能長出 reboot、qok、release 確認 | powerrules 對 sim 的 reboot 以 `not_on_kind` 拒絕；狀態集合是複本，以 `test_state_sets_match_the_python_firmware_model` 鎖住 |
| `host/machine.py` 在 closure | `Machine` Protocol 不能加 `leg` 或 `origin` | 維持；`powerview` 用 `getattr`；型別放 `powerview.py` 的 `RealMachineLike` |
| `host/host.py`、`hostfk.py`、`plan.py`、`rate.py`、`runner.py`、`modes.py`、`firmware.py` 在 closure | 沒有直接曲柄的 Host 模式；legs 的 min-jerk 不能搬進 plan.py；sim runner 沒有 `failed` | legs rig 維持自己的 200 Hz 迴圈、停掉平台 runner；呼叫 `plan.min_jerk(u)[0]`；`getattr(runner, "failed", None)` |
| hwc/1 凍結（只加） | — | 所有新鍵走消費者的 `**extra`（`hwc/wire.py:33,43,61`）；`max_msg` 是 `Config` 欄位，不需改 hwc 程式碼 |
| `claim.take`（U2） | hub 在 session 看到之前就拒絕 | U2＝是（已定），先在 hw-console 加 additive `Lease.hand(page)`，commit＋push，再 `uv lock --upgrade-package hwc`；`("claim","take")` 成為 free key，admit 呼叫 `lease.hand(page)` |
| closure-guard | 任何落在 159 檔內的 diff 都失敗 | 每步 `npm run lint` 看到「0 in it」；P1 改的每個檔都已實測在 closure 外（§6） |

## 11. 與其他工作流的介面

- **P0**：P1.7 需要 calstore（trim、current、zero 持久化）；P1.5 讀 `calibration.rev`／`legacy`；P0.6 的 `rig_sha`／`crank_mm` 戳記是 P1.10 的閘。
- **P2**：用 `hello.kind`、`frame.lease` 與工作區切換器（Compare 工作區放進 `PLANS`）；影子 tap 放在 linkcore，P1 不在 `RealRunner` 加任何每 tick 的東西。
- **P3**：P1 擁有名稱 `calrun.{zero.apply,trim,current}`（DV3、00-R2）與 `host/calverbs.py`、`live.rig` 介面；P3.5 在 `verbtable.py` 加其餘 `cal.*`／`calrun.*` 列並擴充 `calverbs`；P1.8 只停用 boardrun／skipwatch／skiplanding 並刪 camd `legs_status`（00-R19），P3.6／P3.7 才重寫成 hub 程式；P3.2 做 camd 其餘；`crankrig.crankmap.th_q` 是 theta↔crank 的唯一來源。
- **P4**：P1.3 的 `--hub` 與 P1.9 的 `serial.owner` 需要 P4.1；P1.10 需要 P4.2；P4.3 把 `looptime` 與 `realrun.jitter` 統一並把 `host/legs/record` 搬到 tape；P4.5 刪 felix 的 `lg`、`legsd*`、`z-wt`、`ctl`；P4.6 重寫文件。
- **P5**：填 `modereg.needs` 與 `readiness`，取代 `Session._balance`。

## 12. 已替你決定（每項一句理由）

1. sim 與 real 共用一個租約模組 `host/leasing.py`：兩份 admit 一定會漂移。
2. `leads = free 或 holder in (None, page)`，接手只能靠 `claim`：第一個指令直接可用，搶控制保持明確。
3. sim 的 Release 改為受租約約束（不再自由）：讓 sim 教真機的規則。
4. `stopScript` 在每種 kind 都自由：它只減少運動。
5. `host.client` 的 `power stop` 永不先 claim：E-stop 不能因沒租約而被拒。
6. GUI 的 E-stop 永遠可按（DV8）：業界慣例，韌體回「not while off」即可。
7. move、script 在所有 kind 都 modeless，真機的 `mode move|script` ＝ Hold 加標籤：sim 與 real 同一種體驗。
8. 休息標籤只有 `idle`（移除 `hold`），Go／Script 正常結束與 stopScript 不重設標籤（D9）：與 sim 一致。
9. `cal.*` 的名字在 P1 先建好：trim、zero、current 不會有第二個動詞名。
10. legs rig 略過 pose 與 tilt，但保留 qok、讀值年齡與 state：沒有平台就沒有 FK。
11. release 不限姿態（DV5 撤銷）：使用者保證任何姿態 release 都靠摩擦 hold 住（2026-11-28，00-README 機構安全事實），master 2026-11-29 於 θ80 實測 hold；原依據的 11-27「release 爆裂」紀錄不實。
12. 認證期間的 Stop 使啟動作廢，即使之後重 Enable：關閉競態（DV6）。
13. real 的 `max_msg` 取 4 MiB、軌跡上限 60 000 樣本：legs 軌跡才放得下。
14. `serial.owner` 是諮詢性（pyserial `exclusive=True` 仍是鎖）：只負責點名擁有者。
15. 消費者改指提前到 P1.8：視覺校準才熬得過切換日。
16. 切換用 `lg quit`，不用 SIGTERM：felix 那版沒有 SIGTERM handler。
17. `power_can` 在幀裡只放代碼，訊息放 hello 的 `powerWords`（D2）：60 Hz 的 sim 幀不能多數百位元組。
18. `STRICT_TAKEOVER` 先關後開，在 P1.6 翻轉（D10）：避免舊頁面在過渡期被擋。
19. `verbs.py` 拆成邏輯與資料兩檔（D11）：守住 ≤ 300 行鐵律。
20. 平台 rig 的 boardrun 改走經認證的 `move`（DV2）：補上 legsd 缺的板碰撞檢查。

## 13. 待使用者決定（只有這幾項才需要你）

- **U1**：切換的時間窗，你要在場。
- **U2（已定 2026-11-28）**：GUI 可以立即從正在續租的 agent 手上取走控制（`claim.take`），二段式確認；Stop 無論如何都有效。
- **U3（已定 2026-11-28）**：force release 只能從 GUI 做（勾「手在板上」＋二段確認），`host.client` 沒有 `--force`，送了也被拒（`force_human_only`）；簽核同樣只由使用者本人。
- **U7**：版面。P1.7 的 `PLANS` 結構假設選項 B（工作區）。
- **U12**：agent 可否在你不在場時自行驅動**實機**？預設：每個 session 只有你在聊天中同意才行；由 P1.11 `agentArm`（13 §A5）在系統內強制：只能由你在 GUI 武裝。
- **U13**：felix 上現在板有沒有裝？它決定切換時的 `--rig`。證據（boardrun、camd plate 模式）說有。

## 14. 尚待在步驟內查證（閘）

| # | 項目 | 閘在 |
|---|---|---|
| Q2 | CONFIG 是否會送給有驅動 ON 的 booting G474 | P1.1，測試先行 |
| Q4 | legs rig 下平台 runner 的乾淨停止 | P1.7 `test_rig_switch_requires_restart` |
| Q10 | `realsession`、`reallive` 的 import 鏈是否有 mujoco | P1.8 import 測試 |
| V1 | `home_q = ik.solve(ZERO, zeros)` 是否 ≈ 0（`theta_of_frame` 用） | P1.1 與 P1.8 |
| V2 | C 韌體的逐腿 reboot 規則（`fw_power.c:156-169`：state off／fault、`qok` 位元 0、驅動 off 且未 enabled） | P1.1（寫入前重讀） |
| V3 | sim `motion.move` 是否有純規劃縫（供 `dry`） | P1.4 |
| V4 | `wire.check` 對新增的 `modes[].ready/missing` 與頂層鍵無問題（`wire.schema.json` 的 modes items 無 `additionalProperties:false`，已讀；實跑確認） | P1.4／P1.5 |

## 15. 風險與回退

| # | 風險 | 緩解 | 回退 |
|---|---|---|---|
| R1 | legs 迴圈與 hub 同一個 GIL（幀、aiohttp）；G474 在主機沉默 250 ms 後 fault；camd 的註解已記錄「felix 負載下 5 ms 寫入逾時約每 1–2 分鐘一次、10/s 偵測曾佔滿一核」（`vision/camd.py:46-51`） | P1.7 驗收 p99 ≤ 7.5 ms；`qos.interactive()` 已在跑（`server.py:128`）；200 Hz 很輕；camd 已限制 `MAX_FPS`、`NICE`。若不達標，把幀建構移出 legs 迴圈的鎖 | revert P1.7；舊 daemon 仍在 |
| R2 | sim 的 release 守衛改變 sim 行為（傾斜 > 5° 的 release 被拒） | P1.1 在 felix 跑 `test:changed`；測試先回家 | revert P1.1 |
| R3 | （已撤銷）原 `not_at_pose0` 擋 fault 後的 release | DV5 撤銷，任何姿態可 release | 無 |
| R4 | 4 MiB 的 `max_msg` 讓一個大 JSON 的解析約拖慢 Stop 的接納 50 ms | 軌跡上限 60 000 樣本；Stop 自己在獨立執行緒（`reallive.py:109-129`） | 降 `max_msg` |
| R5 | 隱含取得：agent 的租約過期且沒人持有時，舊的 GUI 分頁可能取得控制 | 晶片可見；續租僅可見時；與 hwc 既有語意相同 | — |
| R6 | 平台 rig 上 felix 但 108.6 資產尚未存在 | P1.10 前置條件與 P0.6 戳記檢查，hub 拒絕啟動 | 不切換 |
| R7 | 消費者改指需要重啟 camd，而 camd 受 TCC 限制 | 由 U 做步驟 8 | 回退步驟 1–4 |
| R8 | sim 快照 pickle 了 `lease` | `EXTERNAL` 加 `lease`（D15）＋每次 build／restore 後覆寫＋`test_restored_session_takes_the_hubs_lease` | revert P1.3 |
| R9 | 刪除無頭 console | `host.server`＋`host.client` 涵蓋 status、power、wait、mode；測試覆蓋搬到 `test_real_signals`、`test_real_client` | revert P1.8 |
| R10 | 主機端 state 檢查的競態窗（D8） | 保守方向；`release_retry` 本來就重試 | 無 |
| R11 | sim 的 `claim` 與暫停：舊頁面在暫停時被拒（D18） | `claim` 先於暫停檢查 | — |
| R12 | wire 黃金與 P50 的重錄若混入非預期差異會掩蓋回歸 | 只在「差異恰好是新增的 key」時重錄，commit 訊息寫明；`P50_ADDED_MAX` 守住 | revert P1.5 |
| R13 | 切換當天舊 daemon 的狀態是 `fault`（所有驅動 off）而不是靜置 | 步驟 3 略過；任何其他狀態由 U 決定 | 回退段 |
| R14 | hello 需要 twin：crank-level 在 felix 也需要 `motion_space.json`（D13） | 前置條件 5 | 不切換 |

**整體回退順序**：P1.10 → `launchctl bootout` 加 `lg start`；P1.9–P1.1 各自 `git revert`（每步獨立、不涉及資料）。校準檔只複製不搬移（步驟 5），舊檔始終在 `~/tmp/sp2/`。

## 16. 需要使用者在場的實機步驟

下面每一項都需要你**人在 felix 旁邊或能立刻斷電**。agent 不下單、不碰實機；以下是它在你同意後才會做的事，與你必須自己做的事。

| 閘 | 內容 | 你要做 | agent 做 | 通過標準／立即停止條件 |
|---|---|---|---|---|
| 前置 | 確認 rig（U13）、時間窗（U1）、agent 權限（U12） | 回答三題 | 無 | 三題都有答案 |
| H1 | 擁有者切換（P1.10 步驟 2–7） | 同意停 skiplanding 與 `lg quit`；手放電源旁 | 唯讀記錄、`lg quit`、複製校準、安裝 launchd | `lsof` 為空 → `com.stewart2.real` 持有；`serial.owner` 點名它。任何非預期的 fault：停，回退 |
| H1b | 重啟 camd（步驟 8） | 在 felix 開 Terminal 執行 `camd.command` | 無（TCC） | `:8751/status` 顯示 hub 的 legs 狀態 |
| H2 | 第一次 Enable（步驟 9） | 在 playground 按 Enable | 觀察 frame | 6 s 內 on，無 `jump` fault；否則 E-stop，回退 |
| H3 | 第一次 Release（步驟 10） | 在 pose 0 二段式 release | 無 | off；若主機回 `tilted`，**不要 force**，先回家或支撐板 |
| H4 | 第一個動作（步驟 11） | 看著板；E-stop 可及 | 發出 Z +2 mm（speed 0.2）或 `legs move all <θ+1> --peak 3` | 抵達，追蹤誤差 < 4°；超過即 Stop |
| H5 | 第一個 agent 驅動的指令（步驟 12） | 在旁並同意 | 同一個 Z move 經 `host.client` | 結果與 H4 相同 |
| H6 | 任何 force release | **僅你**，手在板上，勾「my hand is on the plate」 | 不得代做 | — |

進入任何一閘之前，請先確認：E3 的 emu 序列已連跑 3 次綠、`serial.owner` 查得到、`npm run lint` 在 `main` 綠。切換後 7 天穩定才由 P4.5 刪除舊 `lg`／`z-wt`。
