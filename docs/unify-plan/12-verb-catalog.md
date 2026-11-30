# 12 — 動詞與路由總目錄（唯一的一份）

> 這是目標 2「同一層、兩種介面」的那一層。agent 的 `host.client` 子命令、playground 的按鈕、`POLICY`／`REAL_POLICY`／`KINDS`／`TAKEN`、`hello.verbs`、HTTP 路由，**全部從這張表推導**。04 §7.4、05 §8.5「指令」、06 §6.3、08 §4.1–4.3 原本各寫一部分；從現在起它們只描述行為，**列與參數以本章為準**（00-README 裁決 00-R4）。
> 程式落點：`host/verbtable.py`（`VERBS`，ws 動詞）＋ `host/routetable.py`（`ROUTES`，HTTP），`host/verbs.py` 是推導函式。兩個表檔各 ≤ 300 行（鐵律 2）；超過就依 type 分檔（`verbtable_cal.py`…），由 `verbtable.py` 串接。
> 基準 `3ba6e417`。「現況」欄的證據寫 `路徑:行`。

---

## 1. 欄位定義

| 欄 | 意義 | 推導到 |
|---|---|---|
| `type.action` | 線路上的 `{"type":…, "action":…}`；無 action 寫 `—` | `Policy.key`（`hwc/serve/policy.py:30-33`） |
| kinds | `sim`／`emu`／`real`；`all` = 三者 | `verbs.allowed()`：不在此 kind 的回 `not_on_kind: <在哪>` |
| rigs | `platform`／`crank-level`／`both` | 同上，`not_on_rig` |
| lease | `free`＝任何頁面或 client 都可送；`lease`＝必須持有租約（或沒人持有，04 §7.5 規則 1） | `Policy.free` |
| type 旗標 | `drives`、`coalesced`：hwc 以 **type** 為鍵（`host/policy.py:22-23` 的 `coalesced={"stream","ranges"}`、`drives={"mode",…}`），所以同一 type 的所有 action 必須一致（`test_type_level_flags_are_uniform`） | `Policy.drives`、`Policy.coalesced` |
| key 旗標 | `urgent`（繞過佇列）、`pausing`、`paused_ok`（sim 暫停時仍收，即 `TAKEN`） | `Policy.urgent`、`Policy.pausing`、`TAKEN` |
| args | 參數 schema（型別見 §2）；`?` 為可選 | 線路驗證、CLI parser、`hello.verbs[].args` |
| widget | playground 控制項的 `data-verb` 值必須等於 `type.action`；本欄是元素的 `data-widget`（00-R7；P1.6 改用屬性而非 id：hwc 的 look CSS 以 `#rate` 等既有 id 為選擇器） | `tests/control_verbs.test.mjs` |
| CLI | `uv run python -m host.client [--hub H] <這一欄>`；`無` 必須附 `cli_why` | `host/client/cli.py` 自動產生（00-R5） |
| agentArm | kind=real 時，非 GUI 連線送此動詞是否需要 `agentArm`（00-R16）。`—`＝不需要 | `host/agentarm.py` |
| `gui_only` | 整列或某個參數只收 `role: "gui"`（同源 `Origin`，與 agentArm 同一個判定，13 §A5）的連線；其他連線送來回 `<code>_gui_only`／`force_human_only`，CLI 產生器跳過。所有 kind 都適用（sim／emu 也擋，讓 agent 在 emu 上練的序列與 real 一致）。目前只有三處：`claim.take`（U2）、`power.release` 的 `force`／`hand_on_plate`、`calrun.signoff`（U3），使用者 2026-11-28 定 | `verbs.allowed()`；`test_verbs_parity` 斷言 CLI 無對應旗標 |
| 擁有步驟 | 建立該列的 commit | — |

`free` 與 `lease` 是 (type, action) 級；`drives`／`coalesced` 是 type 級。這就是為什麼校準要拆成兩個 type（§3.5）。

## 2. 參數型別（`host/verbs.py` 的 `ARG_TYPES`，CLI 與線路共用一份）

| 型別 | 線路值 | CLI 寫法 |
|---|---|---|
| `num`、`int`、`bool`、`str` | JSON 值 | `--name V`；bool 為 `--name`／`--no-name` |
| `slug` | `[a-z0-9][a-z0-9_-]{0,47}`（同 `realrecord.NAME`，`host/served/realrecord.py:49`） | 同 str |
| `leg` | int 0..5 | 位置參數 `LEG` |
| `legs` | `"all"` 或 int 陣列 | `all` 或 `0,1,4` |
| `pose` | 6 個 num（mm、°，相對 pose 0） | `x,y,z,r,p,w` |
| `deg6`、`ma6` | 6 個 num／int | 6 個逗號分隔值；`ma6` 另接受單一值＝六腿同值（型別規則，不是 CLI 特例） |
| `enum(<來源>)` | 字串，來源是程式內的唯一清單（例如 `modereg.MODES`、`calfile.STEPS`、`scripts.SCRIPTS`） | 位置參數 |
| `params` | `{k: num\|str}` | 尾端 `k=v …` |
| `traj` | `[[6]…]` | `--traj FILE`（JSON 檔；client 讀檔後放進訊息） |

位置參數：schema 以 `pos=True` 標記，順序即 schema 順序。

## 3. ws 動詞目錄

### 3.1 租約、武裝與觀察

| type.action | kinds | rigs | lease | type 旗標 | key 旗標 | args | widget | CLI | agentArm | 擁有步驟 |
|---|---|---|---|---|---|---|---|---|---|---|
| `claim` | all | both | lease | — | paused_ok | `who?:str≤40` | `lease.chip` | `claim [--who S]`（租約指令前 client 也自動送） | 需要 | P1.3 |
| `claim.take` | all | both | free | — | — | `who?:str` | `lease.take`（二段） | 無（`gui_only`；U2 已定：只給人類） | — | P1.3b（U2＝是，已定 2026-11-28） |
| `agent.arm` | emu、real（emu 只在 `agent_arm=True` 的測試 hub 生效，13 §A5） | both | free（只收 GUI 角色，00-R16） | — | — | `minutes:int 1..30` | `agent.arm`（二段＋倒數） | 無（`cli_why`: 只能由人在 GUI 武裝） | — | P1.11 |
| `agent.disarm` | emu、real | both | free | — | — | — | `agent.disarm` | `agent disarm` | — | P1.11 |
| `readiness.get` | all | both | free | — | paused_ok | `mode?:enum(modereg.MODES)` | （預飛卡開啟時自動） | `readiness [MODE]` | — | P1.4 |
| `ladder.status` | all | platform | free | — | paused_ok | — | `preflight.ladder` | `ladder` | — | P5.4 |
| `shadow.on`／`shadow.off` | emu、real | platform（crank-level 待 U-P2-1） | free | — | — | — | `compare.toggle` | `shadow on`／`shadow off` | — | P2.4c |

`readiness` 也是 server→page 的廣播 `{type:"readiness", …文件}`（08 §4.3）；`readiness.get` 的答覆形狀相同但帶 `to`。舊稿的 `{type:'ready'}` 作廢（00-R3）。`ladder.status` 由 hub 讀 `~/sp2-state/ladder.json` 回傳；client 從不讀檔（00-R5）。

### 3.2 電源（type `power`：drives）

| type.action | kinds | rigs | lease | key 旗標 | args | widget | CLI | agentArm | 擁有步驟 |
|---|---|---|---|---|---|---|---|---|---|
| `power.enable` | all | both | lease | — | — | `power.enable` | `power enable` | 需要 | P1.1/P1.2 |
| `power.release` | all | both | lease | urgent、paused_ok | `force?:bool`、`hand_on_plate?:bool` | `power.release`（二段） | `power release`（`force`／`hand_on_plate` 標 `gui_only`，CLI 不產生；U3 已定 2026-11-28） | 需要 | P1.1 |
| `power.stop` | all | both | **free** | urgent、paused_ok | — | `bar.estop`、`power.stop` | `power stop`（永不先 claim） | **永遠免** | P1.1 |
| `power.clear` | all | both | lease | — | — | `power.clear` | `power clear` | 需要 | P1.1 |
| `power.reboot` | emu、real | both | lease | — | `leg:leg` | `power.reboot` | `power reboot LEG` | 需要 | P1.1 |

### 3.3 運動與模式（platform rig）

| type.action | kinds | lease | type 旗標 | key 旗標 | args | widget | CLI | agentArm | 擁有步驟 |
|---|---|---|---|---|---|---|---|---|---|
| `mode` | all | lease | drives | — | `mode:enum(modereg.MODES)`（pos）、`secs?:num (0,300]`（real／emu 必填）、`scale?:num (0,1]`、`record?:slug`、`base?:int 0..13`（只給 balance，`host/cal/calibrate.py:30-33`） | `bar.modes`、`preflight.start` | `mode NAME [--secs S] [--scale K] [--record ID] [--base K]` | 需要（idle 免） | P1.4（欄位 secs/scale/record/base：P5.5） |
| `stream` | all | lease | drives、coalesced | — | `target:pose|deg6|num`（依 rig：平台＝pose（sim）；曲柄＝一個 θ 或六個 θ；線路鍵由 `pose` 改為 `target`，P1.14b2） | `target.sliders` | 無（`cli_why`: 連續手勢；agent 用 `move`／`run`） | 需要 | P1.14b2（真機平台的 stream 尚未實作：拒絕並說明） |
| `move` | all | lease | drives | — | `target:pose|deg6|num`（依 rig：平台＝pose；曲柄＝一個 θ 或六個 θ）、`legs?:legs`、`speed?:num`（一律是 rig 預算的份額 (0,1]：平台＝plan_move 的 speed，預設 0.6；曲柄＝W=15 deg/s 的份額，預設 7/15 ＝ 舊 7 deg/s；`peak` 已不屬於 move，host/rig/rigdata.py MOVE_SPEED）、`dry?:bool` | `move.go`、`ztool.go`、`bench.move` | `move --target x,y,z,r,p,w [--legs L] [--speed S] [--dry]`（旗標名＝線路鍵；P1.14b2：`legs.move` 已刪） | 需要（`--dry` 免） | P1.2 |
| `script` | all | lease | drives | — | `name?:str`（pos；平台：註冊表的名字；曲柄：`arrive`／`roundtrip`＋`to`，或 `traj`）、`traj?:traj`、`dt?:num`、`to?:num`、`peak?:num`、`gate?:num`、`cmd_sha1?:str`、`params?:params`、`record?:slug`（平台；曲柄的 run 由引擎歸檔） | `script.run` | `run [NAME] [--traj FILE --dt S] [--to T] [--peak P] [--gate G] [k=v …] [--record ID]` | 需要 | P1.2；P1.14b2：曲柄的 `legs.start` 併入此列；註冊表：一張表（host/scripts.py REGISTRY；SCRIPTS 與 realscripts.REGISTRY 是它的視圖） |
| `script.pause`／`script.resume` | lease | — | `script.pause`／`.resume` | `script pause`／`script resume` | 需要 | P1.14b2（曲柄；平台待辦） |
| `stopScript` | all | **free** | — | paused_ok | — | `script.stop` | `stop-script` | 永遠免 | P1.3 |
| `ranges` | sim | free | coalesced | — | 現行處理器的鍵（`host/commands.py`） | —（P1.6：頁面內部對 sliders 的詢問，不是人操作的控制項） | 無（`cli_why`: 只供頁面畫可達邊界；agent 用 `geom` 路由） | — | 既有 |
| `return` | sim（P5.7 起加 emu／real；P1.2 落地為 sim-only，其他 kind 回 `not_on_kind`） | lease | — | — | `distance?:num`、`azimuth?:num`、`height?:num`（現行處理器三者皆可選）、`offset?`（sim only，08 D9） | `ret.aim` | `return --distance D --azimuth A [--height H]` | 需要 | P1.2；`host/aims.py` P5.5a |
| `rally` | sim（P5.7 起加 emu／real） | lease | — | — | `params?:params`（現行 `rallylive.configure` 的鍵；P5.7 定型） | `rally.aim` | `rally --distance D --azimuth A --height H` | 需要 | 同上 |

`{type:"record"}` 作廢，錄製只經 `script`／`mode` 的 `record` 欄位（00-R3、10-C4、11-C11）。

### 3.4 sim 專用（type `sim`：kinds = sim，rigs = platform；`sim.pause`、`sim.timescale` 另含 emu：模擬器與主機共用 link 時鐘，`host/emutime.py`）

| type.action | lease | key 旗標 | args | widget | CLI |
|---|---|---|---|---|---|
| `sim.pause` | free（`on:true`）、lease（`on:false`）——處理器內判斷，因 hwc 的 free 只到 (type, action) 級 | pausing | `on:bool` | `bar.pause` | `sim pause --on`／`--no-on` |
| `sim.timescale` | lease | paused_ok | `k:num` | `bar.rate` | `sim timescale --k K` |
| `sim.preview` | free | paused_ok | 現行鍵 | `pitcher.preview` | `sim preview …` |
| `sim.undisturb` | free | paused_ok | 現行鍵 | `disturb.off` | `sim undisturb` |
| `sim.{place,drop,throw,flick,push,remove}` | lease | — | 現行鍵（`host/world.py:17` `BALL_ACTIONS`） | `pitcher.*` | `sim ACTION [--k v …]` |
| `sim.{reset,kind}` | lease | — | 現行鍵 | —（P1.6：頁面沒有 Reset 控制項）、`pitcher.kind` | `sim reset`、`sim kind NAME` |
| `sim.{disturb,stream}` | lease | — | 現行鍵（`host/disturb.py:46` `ACTIONS`） | `disturb.*` | `sim disturb …`、`sim stream …` |

`sim` type 現在已在 `with_action` 與 `refusal_action`（`host/policy.py:27-28`）。「現行鍵」在 P1.2 以 `params?:params`（尾端 `k=v`，放在訊息頂層）落地；`tests/fixtures/playground_msgs.json`（10-X5）錄到實際訊息後再逐列定型；P1.2 不得改變任何 sim 訊息的形狀（`test_wire_golden`）。

### 3.5 腿台架與校準

**type `legs`（drives；kinds emu、real；rigs crank-level）**

| type.action | lease | args | widget | CLI | agentArm | 擁有步驟 |
|---|---|---|---|---|---|---|
| ~~`legs.start`／`legs.pause`／`legs.resume`~~ | — | — | — | — | 已刪：由 `script`、`script.pause`、`script.resume` 取代（P1.14b2） | P1.14b2 |
| ~~`legs.move`~~ | — | — | — | — | 已刪：由 `move`（rig 型別的 target）取代（P1.14b2） | P1.14b2 |
| `power.recover` | lease | — | `power.recover` | `power recover` | 需要 | P1.14b2（曲柄；原 `legs.recover`） |

**type `cal`（觀察；不 drives；全部 free；kinds all；rigs both）**

| action | args | widget | CLI | 擁有步驟 |
|---|---|---|---|---|
| `cal.status` | — | `cal-header` | `cal status` | P3.5a |
| `cal.history` | `limit?:int≤200=50` | `cal-history` | `cal history [--limit N]` | P3.5a |
| `cal.diff` | `a:int`、`b:int`（pos） | `cal-history` 列 | `cal diff A B` | P3.5a |
| `cal.next` | — | `cal-next` | `cal next` | P3.5a |
| `cal.plan` | `scale?:num (0,1]=0.5` | `cal-board-plan` | `cal plan [--scale K]` | P3.5a |
| `cal.skip.check` | — | `cal-skip-check` | `cal skip-check` | P3.7 |
| `cal.vision` | `since?:num` | `cal-vision` | `cal vision [--since T]` | 11-30 |
| `cal.vision.live` | `on:bool` | `cal-vision-live` | `cal vision-live --on\|--no-on` | 11-30 |
| `cal.vision.measure` | — | `cal-vision-measure` | `cal vision-measure` | 11-30 |
| `cal.vision.tau` | — | `cal-vision-tau` | `cal vision-tau` | 11-30（τ 由 Live 看到的運動估計，存進校正檔 `camera`：`host/camera/visioncal.py` measure_tau） |

**type `calrun`（會寫校準或驅動機器；drives；全部 lease；kinds emu、real，sim 回 `not_on_kind`）**

| action | rigs | 狀態條件 | args | widget | CLI | agentArm | 擁有步驟 |
|---|---|---|---|---|---|---|---|
| `calrun.zero.apply` | both | off／stopped | `source:enum(manual\|skip\|landing)`、`legs:legs`、`truth_deg?:deg6`、`expect_rev?:int`（landing 以外必填）、`keep_fraction?:bool` | `cal-zero-apply-<source>`（二段） | `cal zero --source S --legs L [--truth a,b,c,d,e,f] --rev N` | 需要 | **P1.7 建立，只收 `source:"manual"`**；P3.5 加 `board`、`skip` |
| `calrun.vision.apply` | both | off／stopped（on 先停、停在 stopped） | — | `cal-vision-apply` | `cal vision-apply` | 需要 | 11-30（`host/camera/visionzero.py`：兩張一致的可信靜止影像，\|e\| ≥ LIMIT 的腿經 `calwrites._zero`（`source:"vision"`，唯一的 rezero）重定，再量一次驗證） |
| `calrun.vision.follow` | both | 任何狀態 | `on:bool` | `cal-vision-follow` | `cal vision-follow --on\|--no-on` | 需要 | 11-30（`host/camera/visiontrim.py`：Live 的可信列逐腿修進零點，6 列中位數、過 3σ 死區、不限大小；off 時 Live 照常） |
| `calrun.trim` | crank-level | on／stopped | `leg:leg`（pos）、`deg:num`（pos，\|deg\|≤2） | `cal-trim-<leg>±` | `cal trim LEG DEG` | 需要 | P1.7 |
| `calrun.current` | both | off | `ma:ma6`（100..3000） | `cal-current` | `cal current MA[,MA×5]` | 需要 | P1.7 |
| `calrun.signoff` | both | 任何 | `expect_rev:int`、`statement:str`、`basis:str` | `cal-signoff` | 無（`cli_why`: U3 已定 2026-11-28，簽核只由使用者本人；`gui_only`） | — | P3.5a（函式 `calsign.signoff`，10-C14） |
| `calrun.restore` | both | off | `rev:int`（pos）、`expect_rev:int` | `cal-restore` | `cal restore REV --rev N` | 需要 | P3.5a |
| `calrun.restamp` | both | off | `expect_rev:int` | `cal-restamp`（二段） | `cal restamp --rev N` | 需要 | P3.5a（函式 `calcli` 的 `restamp`，03 §7.7、P0.6） |
| `calrun.trim.discard` | both | off | `expect_rev:int` | `cal-trim-discard`（二段） | `cal trim-discard --rev N` | 需要 | P3.5a（函式 `calcli` 的 `trim-discard`，03 §7.7） |
| `calrun.record` | both | 依 step（13 §B） | `step:enum(calrecord.RECORDABLE)`（pos）、`k?:int`、`scale?:num`、`base?:int`、`name?:slug` | `cal-record-<step>` | `cal record STEP [--k K] [--scale S] [--base B] [--name N]` | 需要（`can` 免：唯讀輪詢） | **P3.5c（新，13 §B）** |
| `calrun.lens.record` | both | 任何（手持板子） | `name:slug`（pos）、`seconds?:int 1..600=120` | `cal-lens-record` | `cal lens-record NAME [--seconds S]` | — | P3.5b |
| `calrun.board.record` | crank-level | off／on／stopped，腿離 pose 0 ≤ 3°（P3.6 勘誤：原為 platform；板子的姿態是 crank 的 traj，見下） | `name:slug`（pos）、`scale?:num (0,1]=0.5` | `cal-board-record` | `cal board-record NAME [--scale K]` | 需要 | P3.6 |
| `calrun.fit` | both | 任何 | `step:enum(lens\|selfcal\|baseline)`（pos）、`recs:[slug]`（pos，多個） | `cal-fit-<step>` | `cal fit STEP REC …` | — | P3.5b |
| `calrun.skip.watch` | crank-level（P3.7 改：legsd 的 skip 監看本來就是曲柄層；原表 platform 有誤） | 任何 | `on:bool`（pos）、`apply?:bool=false` | `cal-skip-watch` | `cal skip-watch --on\|--no-on [--apply]` | — | P3.7 |
| `calrun.step.run` | both | 任何 | `step:enum(calfile.STEPS)`（pos） | `cal-step-<id>` | `cal step STEP` | — | P3.5b |

- 為什麼拆兩個 type：觀察類必須免租約、不可被 Stop 丟棄；寫入／驅動類必須被 Stop、Release 丟棄（04 D1 的 type 級一致）。06 V4 提議的 `calrun` 就此定案。CLI 兩者都掛在 `cal` 群組下（`cli` 欄是明寫的字串，不由 type 名推導），所以使用者與 agent 只記一個 `cal`。
- 舊稿的 `cal.zero{legs,theta,turn}`、`cal.trim{leg,delta}`、`cal.current{ma,legs}`、`cal.level record K`、`cal.zero`（無 `.apply`）全部作廢，**沒有別名**（10-C2、00-R2）。唯一呼叫 `host/cal/rezero.py` 的入口是 `calrun.zero.apply`（06 G4）。
- `calrun.signoff` 以 `statement` 映射成 `note`，並要求 `basis`（10-C14）。
- **`calrun.board.record` 的 rig 改為 crank-level（P3.6 勘誤）**：`rigs` 欄是「在哪一種機器上有效」（見上表）。板子的 still 姿態由 `ident/boardrun.design` 給出，每一姿態的 θ 由 IK 算成 6 條腿的 crank 角，再以 `calrun`／`legs` 的 traj 驅動（`host/crankrig/`，P1.7）。原列寫 platform 是把「寫入板子姿態」與「驅動 crank」混為一談；平台 rig 沒有 crank 指令路徑，也沒有腿離 pose 0 的讀值。實作（`host/cal/boardrec.py`）與 `host/verbtable.py` 一直是 crank-level。

### 3.6 韌體診斷

| type.action | kinds | rigs | lease | 狀態 | args | widget | CLI | 擁有步驟 |
|---|---|---|---|---|---|---|---|---|
| `fw.log` | emu、real | both | lease | 只在 power off | `trc?:bool`、`wait?:num 0.5..5=2.5` | `bench.fwlog` | `fw log [--trc] [--wait S]` | **P1.9b（新，13 §A4）** |

hub 經自己擁有的連線送 console word（`LOG!\n`／`TRC!\n`，現行寫法 `bench/fwlog.py:15-22`），收 ASCII 回覆後回傳 `{text}`。`bench/fwlog.py` 自己開序列埠的路徑在 hub 活著時拒絕（00-R12）。

## 4. HTTP 路由目錄（`host/routetable.py` 的 `ROUTES`）

現況：`make_app` 對**所有** kind 掛 `/api/inspect|report|joint|heat`、`/api/place`、`/api/simulate`、`/api/robot`、`/runs/`（`host/server.py:112-118`）。

| 路由 | 方法 | kinds | 行程內成本 | client 子命令 | 擁有步驟 |
|---|---|---|---|---|---|
| `/api/robot` | GET | all | 讀檔 | `robot` | 既有 |
| `/api/inspect` | GET | all | worker 子行程（`host/inspect.py:111-115`） | `geom inspect [--body JSON]` | 既有；CLI P1.3 |
| `/api/report`、`/api/joint`、`/api/heat` | POST | all | worker 子行程（`host/inspect.py:176-177`） | `geom report\|joint\|heat --body JSON` | 同上 |
| `/api/place` | POST | all | 行程內、鎖內約 0.1 ms（`host/place.py` docstring） | `place --pose x,y,z,r,p,w` | 同上 |
| `/api/simulate` | GET、POST | **sim only**（00-R9） | 行程內建完整 MuJoCo `Live`（`host/simulate.py:75`） | `simulate [SCENARIO]` | P1.5b |
| `/runs/` | GET（靜態） | all | 檔案 | `runs ls`、`runs get NAME [--out F]`（旗標名＝參數名，與動詞列同一條規則） | CLI P1.3；目錄自 P4.1b 起為 `paths.runs_dir()`（felix＝`~/sp2-state/runs`，07 §8.1） |
| `/api/deploy` | GET | all | 讀狀態 | `deploy` | P4.2a |
| `/api/hubs` | GET | all | 讀狀態 | `hubs` | existing |
| `/api/deploy/hold` | POST | real（loopback） | — | 無（`cli_why`: 只給 `deploy-felix.sh`） | P4.2a |
| `/api/camera/status` | GET | emu、real | proxy 到 camd | `camera status` | P3.2b |
| `/api/camera/snap` | GET | emu、real | proxy（單張 JPEG） | `camera snap -o F.jpg` | P3.2b |
| `/api/camera/stream` | GET | emu、real | proxy，**固定 camd `/stream?fps=10&w=640`**（00-R10） | 無（`cli_why`: 給人看的串流；agent 用 `camera snap`） | P3.2b |

靜態路由（`/`、`/assets/`、`web/`）不是動詞，不列。

## 5. client（agent 介面）的組成

> P1.3 落地：`host/client/{api,cli,__init__,__main__}.py`；`render.py` 未建（輸出就是 JSON 行，cli.py 內兩行，抽檔等真的有第二種格式）。`--url` 移除，改 `--hub`。`hello.leaseRenewS` 已發（`host/hostframe.py machine_hello`）；`hello.verbs` 尚未發（P1.5 與 hello 其他欄位一起），`verbs` 子命令暫用 client 端同一張表依 hello 的 kind／rig 推導。

- `host/client/api.py`：`Client`（同步 API，現行 `host/client.py:42-` 搬入）。
- `host/client/cli.py`：**唯一**建立 argparse 的地方；遍歷 `VERBS` 與 `ROUTES`，依 `cli` 字串與 `args` schema 產生子命令。禁止其他模組呼叫 `add_parser(`（`test_verbs_parity` 以 grep 斷言）。04 原寫的手寫 `cli.py`、06 的 `host/client/cal.py`、08 的 `host/client/modes.py` 作廢（00-R5）。
- `host/client/render.py`：輸出格式（JSON 行、表格）。
- client 內建、不送訊息的指令：`hello`、`frame`、`watch [SECS]`、`wait STATE`（讀 hello／frame，現行 `host/client.py:249-` 的同名指令）。
- `--hub`：`dev`（預設，`http://127.0.0.1:8710`，即現行預設 `host/client.py:43,249`）｜`sim`｜`real`｜`emu:<port>`｜URL。端點取自 `deploy/endpoints.json`。**預設永遠不是 real**；若連上的 hello `kind == "real"` 而指令列沒有字面的 `--hub real`，所有 `lease` 動詞在 client 端拒絕（`test_client_never_defaults_to_real`）。每個指令先在 stderr 印 `[REAL <device> rig=<rig> sha=<sha12>]`（sim／emu 同格式）。

## 6. 守門測試

| 測試 | 斷言 | 擁有步驟 |
|---|---|---|
| `tests/test_verbs.py::test_rows_unique` | (type, action) 不重複 | P1.2 |
| `tests/test_verbs.py::test_type_level_flags_are_uniform` | 同一 type 的 `drives`、`coalesced` 一致（含 `cal` 全不 drives、`calrun` 全 drives） | P1.2 |
| `tests/test_verbs.py::test_derived_policy_equals_previous_except_listed` | 推導出的政策＝現況六集合（`host/policy.py:20-36,44-47`）＋ DELIBERATE 清單（04 §7.4） | P1.2 |
| `tests/test_verbs_parity.py::test_every_cli_round_trips` | 每列的 CLI 範例經 parser 產出的訊息＝該列範例訊息 | P1.3 |
| `tests/test_verbs_parity.py::test_every_route_is_listed` | 對 sim 與 emu 兩種 `make_app`，`app.router` 的每條非靜態路由都在 `ROUTES`；sim-only 路由在 emu app 不存在 | P1.5b |
| `tests/test_verbs_parity.py::test_every_hint_parses` | `modegate` code 表與 `cal.status` 中每個 `hint` 都能被 CLI parser 解析 | P1.4 |
| `tests/test_verbs_parity.py::test_no_handwritten_subcommands` | `add_parser(` 只出現在 `host/client/cli.py` | P1.3 |
| `tests/test_verbs_parity.py::test_cli_none_has_reason` | `cli=None` 的列都有 `cli_why` | P1.2 |
| `tests/control_verbs.test.mjs` | 每列有 widget 者，DOM 中恰有元素 `data-verb="type.action"`；DOM 中每個 `data-verb` 都對得上一列；負向案例：注入一個沒有元素的假列必須失敗（10-X4 的 parametrize） | P1.6 |
| `tests/test_client_hub.py::test_client_never_defaults_to_real` | 無 `--hub` 時解析到 `dev`；`SP2_HUB=real` 不被當預設；連上 real 而無字面 `--hub real` 時租約動詞被拒 | P1.3 |

## 7. 擴充規則

1. 新動詞只能在**本章與 `host/verbtable.py` 同一個 commit** 加列；章節（05–08）只描述處理器行為，不再各自列表。
2. 沒有「P1.2 未落地就直接改 `host/policy.py`」的退路：P2.4c、P3.5、P5.5 **硬依賴 P1.2**（00-R4）。
3. 名稱一旦落地不改、不留別名；要改就是新列加刪舊列，在同一個 commit。
