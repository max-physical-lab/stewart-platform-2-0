# 02 目標架構：一套系統、兩種介面

> **整合勘誤（2026-11-28，優先於本章其餘內容；見 [00-README](00-README.md)）**：§9 步驟表已 **superseded**（00-R1），步驟以各章步驟卡與 13 §A 為準；§5 真相表已依 10-C3、10-C6 更新（`hello.readiness`、`shadow`、`calrun.zero.apply`、目錄 12）；D5、D6 已改寫（00-R24：清單內模組 import 時不得載入 mujoco／coal，影子放子行程的理由只有 GIL 與 CPU）；ADR-05 的 frame key 是 `shadow`；ADR-09 的環境檔與部署指令以 07 §8 為準（`~/sp2-state/env/<svc>.env`、`SP2_MACHINE`、`deploy-felix.sh <svc> <sha|main>`；00-R21）；部署版本是每服務一條 symlink（00-R15、00-R28）。

> 範圍：Stewart Platform 2.0 整機（sim／emu／real）的擁有者行程、指令層、安全規則、校準、視覺、錄製、部署與頁面。
> 基準：oscar `main` = `3ba6e417`；felix main checkout `7fb8fb62`；felix `~/tmp/sp2/z-wt` = `004825d7`（bench-108）；felix `~/deploy/sp2-live` = `56a18328`。
> 本章由 11 份主題分析（T1–T11）交叉比對後定案；凡是會左右設計的事實，本章作者都重新讀碼或在 felix 唯讀查證過，查證方式寫在「證據」欄。未能查證的事項集中在 §11，並在對應步驟設了「先查證」的閘。
> 本階段代碼唯讀：本章只描述要做什麼，沒有改任何程式。

---

## 0. 一頁摘要

1. **一個擁有者**：G474 序列埠只由 `host.server --machine real:<dev>`（`RealLive`）擁有。`host.legs.daemon`、`realconsole`、`bench/recover.py` 這些「第二擁有者」全部退役或改成客戶端。「腿分開、沒裝平台」的台架變成同一個擁有者的 **rig 選項**（`--rig crank-level`），不再是另一個行程。
2. **一張動詞表**：新增動詞表（列在 `host/verbtable.py`＋`host/routetable.py`，目錄是 [12](12-verb-catalog.md)；推導函式 `host/verbs.py`），從它推導出 `POLICY`、`REAL_POLICY`、`KINDS`、`hello.verbs`、`host.client` 的子命令和頁面按鈕的啟用狀態。agent 用 `host.client` 打字，使用者用 `web/control.html` 點按鈕，兩邊送的是同一條 `/ws`、同一份租約、同一套規則。
3. **規則的唯一權威在 Python**：新增 `host/safety/powerrules.py`，是純函式，sim、emu、real 和腿台架都呼叫它。頁面只把主機算好的 `power_can` 畫成按鈕，自己不再保留規則表。
4. **校準只有一個寫入者**：新增 `host/cal/calstore.py`，對檔案做「讀出、修改、寫回」，保留所有段落，加檔案鎖、版本號和歷史快照。`host.cal.calib.save` 和 `ident.calfile` 都改成透過它寫。視覺校準結果（lens、board、zero 提案）寫進同一個檔案，再用動詞 `calrun.zero.apply` 套用，不再印 `lg zero …` 讓人貼上。
5. **相機只有一個擁有者**：`vision.camd` 是感測器服務。`camsrv.py` 刪除。主機透過 `RemoteSensor`（`vision/remote.py`，取 camd 的球偵測結果，06 P3.3）取用相機，不自己開相機；camd 只綁 loopback，頁面經 hub 的 `/api/camera/*` 看畫面（10-C13）。
6. **影子孿生（shadow twin）**：在獨立的子行程裡，把真機線上實際送出的位元組重播進 `SimMachine`，在編碼器空間算殘差，畫成 playground 裡半透明的第二台機器，再加一個 Compare 視窗。
7. **一種原始錄製格式**：`sp2.tape/1`（JSONL，沿用現有 legs tape 的容器）是唯一的原始紀錄。`hwc.run/1` 只當回放頁的衍生檔，由轉換器產生。
8. **felix 部署由 repo 管理**：用 launchd 範本加部署腳本。執行期狀態集中在 `~/sp2-state`，所有埠和 IP 集中在 `deploy/endpoints.json`。部署前若驅動器是開著的就拒絕。
9. **階段**：P0 校準完整性 → P1 一個擁有者加一張動詞表（含切換到新擁有者，需使用者在場）→ P2 影子孿生 ∥ P3 校準與視覺 → P4 錄製、部署、文件、刪孤兒 → P5 真機跑模式。P4 的部署工具（P4.1–P4.2）要跟 P1 並行先做，因為 P1 的切換要靠它。

---

## 1. 設計原則

| # | 原則 | 落實方式 | 依據 |
|---|---|---|---|
| D1 | **每個實體資源只有一個擁有者行程**：G474 序列埠、USB 相機、校準檔各一個 | 擁有者表見 §3；其他程式一律走客戶端 | `host/link/linkio.py:72` 用 `exclusive=True`，作業系統只保證「搶得到」，不會告訴你誰拿著 |
| D2 | **規則只寫一次，在 Python**；頁面只是鏡子 | `host/verbtable.py`（列）＋`host/verbs.py`（推導）、`host/safety/powerrules.py`；頁面從 hello／frame 讀 | CLAUDE.md 鐵律 6（控制只在 `host/`） |
| D3 | **sim 就是一台虛擬的真機**：同樣的動詞、租約和守衛；真機會拒絕的，sim 也要拒絕 | sim 的 power 路徑也呼叫 `powerrules`；sim 接受 `claim` | 使用者記憶 virtual-machine-fidelity |
| D4 | **不動 155（實測 159）檔簽章 closure** | 改寫一律放在 closure 外的檔案；`host/fwpower.py`、`host/machine.py`、`host/runner.py`、`host/modes.py`、`host/plan.py`、`host/host.py`、`host/hostfk.py`、`host/level.py` 只能呼叫，不能改 | 本章作者跑 `tools/closure-guard.py` 的 `closure()` 實測：上述檔案在 closure 內；`host/cal/calib.py`、`policy.py`、`commands.py`、`realcmd.py`、`realsession.py`、`realrun.py`、`realframe.py`、`linkcore.py`、`live.py`、`modereg.py`、`automodes.py`、`report.py`、`hostframe.py`、`ident/*`、`vision/*` 都不在 |
| D5 | **hwc/1 schema 凍結，只能新增**；共用層的改動先進 hw-console，再升 pin | 新欄位用新 key（`kind`、`machineInfo`、`verbs`、`power_can`、`readiness`、`shadow`、`agentArm`、`machine`），不改既有 key 的型別（影子的 key 是 `shadow`，不是 `twin`：05 §7、10-C6；`hello.machine` 維持現行字串〔`host/served/realframe.py:43` `machine=str(live.spec)`〕，`frame.machine` 是新的物件 `{kind, link, why, device, sn}`〔13 §A7〕，兩者不同訊息、不改型別） | `hw-console/CLAUDE.md:17` |
| D6 | **真機路徑清單內的模組（`tests/test_real_no_sim_imports.py` 的 `MODULES`）在 import 當下不得載入 mujoco 或 coal；執行期可以 lazy 載入**（00-R24）。真機行程本來就會在執行期載入 MuJoCo：`host/server.py:41,43` 頂層 import `plant.plant`、`simulate`，`realsession` 經 `twin_of`（`host/served/realtwin.py:18`）建 `Plant`。影子放子行程的理由**只有 GIL 與 CPU**（800 Hz tick 不被搶），不是 import 規則 | 重 import 寫在函式內；加進 `MODULES` 只在「讓它通過」的同一個 commit（10-C10）；`/api/simulate` 在 real／emu 不掛（13 §A2） | `tests/test_real_no_sim_imports.py`（commit `3ba6e417`） |
| D7 | **不可取代的資料只複製、不就地改寫** | felix 上 163 份真機 tape 先複製再驗雜湊；舊格式繼續可讀 | `felix ls ~/tmp/sp2/runs`（T6） |
| D8 | **每個常數只有一個擁有者模組**：埠、IP、路徑、`TURN`、`DT`、mode 清單 | `host/paths.py` 加 `deploy/endpoints.json`；`modereg` | §4 |
| D9 | **刪除算在完成定義裡**：新路徑通過驗收的同一個 phase 內，舊路徑就刪掉 | 每個 phase 都有「刪除」欄 | 使用者目標 6 |
| D10 | **每個檔案 ≤ 300 行**；已經滿的檔案（`web/control/main.js` 300、`host/live.py` 300、`host/client.py` 293、`host/served/reallive.py` 288）一碰就要先拆 | 每個步驟都寫明要拆什麼 | `tests/test_repo_rules.py:18,23,41-51`；`wc -l` 實測 |
| D11 | **重運算在 felix**（`sh tools/run.sh`）；oscar 只跑幾秒內結束的檢查 | 合併閘只跑 `npm run lint` 加 `npm run test:changed` | CLAUDE.md〈運算資源〉 |
| D12 | **agent 不碰實機**：上電、切換擁有者、實機量測都列為使用者在場的步驟 | §10 | max-physical-lab/CLAUDE.md〈CAD 開發〉段「人類負責品味與實體驗證」 |

---

## 2. 現況重點（已查證，作為設計前提）

| 事實 | 證據 |
|---|---|
| playground 沒辦法操作真機：`web/control` 和 `web/shared` 都沒有任何地方送 `{type:'claim'}`（grep 只找到拖曳用的同名函式 `drag.js:51`、`disturb/gesture.js:184`），而 `realcmd.leads` 要求 `live.lease.holder == page` | `host/served/realcmd.py:36-38`；grep |
| 頁面第一次送指令永遠被拒：`leads()` 在 holder 為 `None` 時回 False，所以 hwc 的 `lease.take`（只有指令被收下時才會執行）永遠輪不到 | `host/served/realcmd.py:36-38`；`hw-console/hwc/serve/app.py:258-262`；`hw-console/hwc/serve/lease.py:37-51` |
| 真機只接受 `mode idle`；hello 卻宣告了 idle、move、script 三個 mode | `host/served/realcmd.py:72-76`；`host/served/realframe.py:25` |
| `tests/test_real_live.py:45` 斷言 mode 清單是 `["idle","script"]`，跟 `realframe.py:25` 不一致（只讀過碼，沒跑測試） | 兩行都已讀 |
| 真機上 `stopScript` 只有租約持有者能用：`REAL_POLICY.free = {("power","stop")}`；sim 上則人人可用 | `host/policy.py:24-25,35` |
| 頁面判斷「是不是真機」靠 `real = !m.sim`；真機狀態只顯示一行 "Real machine: no simulation" | `web/control/main.js:214`；`web/control/status.js:115` |
| mode 按鈕是寫死的 7 個 | `web/control/main.js:173-179` |
| `Calib.to_json()` 只輸出 7 個 key，`save()` 只寫這些 | `host/cal/calib.py:81-83,162-177` |
| `calib.save` 的呼叫者：`host/cal/rezero.py:94`、`host/legs/ops.py:92`（trim，而且只在 \|zero\| ≤ MAX_ZERO 時才寫）、`host/legs/ops.py:121`（current） | 已讀 |
| rezero 先 `m.origin(k_of)`（`:89`），全部腿在 1° 內才存檔（`:94`）；失敗時 G474 已經重新標號、檔案卻沒變 | `host/cal/rezero.py:85-99` |
| trim 每次都寫一個沒有讀者的 `zero-unbounded.json` | `host/legs/ops.py:97-98` |
| **felix 目前使用中的校準檔是扁平格式**（只有 7 個 host key）：`signed_off: true`、`measured: false`，note 寫著「sign NOT measured (+1 assumed)」。所以 `calib.save` 丟段落的 bug 今天還**沒發生**，但第一次在 felix 跑 bring-up 寫出完整格式時就會觸發 | `felix cat ~/tmp/sp2/calibration.current.json` |
| **曲柄長度已有答案**：main 的 `cad/hardware.json:2` 寫 `"crank_len": 108.6`，`:4` 註明「實際做出來的曲柄是 108.6 mm，CAD 是 68.8，等 STEP 重匯後刪掉」。CLAUDE.md 寫的 68.8 mm 已過時；felix calibration meta 的 108.6 跟 main 一致 | `cad/hardware.json:2-4` |
| felix 上 z-wt（bench-108）的 HEAD 已經是 `origin/main` 的祖先 | `felix … git merge-base --is-ancestor HEAD origin/main` → `zwt-in-main` |
| felix 實際在跑的行程：legs daemon pid 18708（z-wt，`--bind 100.118.39.104 --port 8740`）；playground `host.server 8730` pid 52462（sp2-live）；`vision.camd` pid 94302（board-wt）；`camsrv.py` pid 65180（main checkout 的 venv）；`ident.skiplanding` pid 93979（board-wt，`--rig z-wt/web/assets/rig.json`） | `felix ps -axo pid,etime,command` |
| launchd 只有 `com.stewart2.twin`（pid 52436，上次結束狀態 1） | `felix launchctl list` |
| 真機的 Balance 用標稱的 `Camera(p.rig)`、`KFSpec()`、`lag(ball)`，沒讀任何校準 | `host/served/realsession.py:195-211` |
| `ident.apply.Applied` 在 `host/`、`balance/`、`vision/`、`returning/`、`rally/`、`catching/` 底下都沒有 importer | grep 結果為空 |
| legs engine 直接呼叫 `self.m.power(...)`，繞過 `Session.power` 的守衛 | `host/legs/engine.py:129,142,152,156` |
| `release_retry` 的 `force` 預設是 `True` | `host/served/realsession.py:141` |
| `power('enable')` 只檢查 `h.lost`，沒檢查 `runner.failed` | `host/served/realsession.py:108-109` |
| `machsel.run_real` 沒有呼叫者 | grep：只有定義在 `host/machsel.py:125` |
| camd 寫死 IP 和埠，而且讀 legs daemon 的私有檔 `ctl/status.txt` | `vision/camd.py:42-44` |
| `host.server` 預設 `--machine sim`，埠 8710，位址 127.0.0.1 | `host/machsel.py:55,68-69` |
| `host.server` 跑真機時不會啟動 Catch 的規劃行程 | `host/server.py:129-131` |
| `docs/unify-plan/` 已存在，原本是空的 | `ls -la` |

---

## 3. 目標拓撲

### 3.1 圖

```mermaid
flowchart LR
  subgraph oscar["oscar（使用者筆電，只跑輕量的東西）"]
    BR["瀏覽器<br/>control.html（playground）"]
    AG["agent<br/>uv run python -m host.client --hub real|sim …"]
    PV["host.server :8710 sim<br/>（agent 預覽，按需起、驗完就停）"]
  end

  subgraph felix["felix（24/7 常駐）"]
    SIM["launchd com.stewart2.sim<br/>host.server --machine sim<br/>:8730"]
    REAL["launchd com.stewart2.real<br/>host.server --machine real:&lt;dev&gt;<br/>--rig platform|crank-level<br/>:8731（RealLive＝唯一擁有者）"]
    TWIN["shadow twin 子行程<br/>host/shadow/engine.py<br/>（SimMachine 重播線上位元組）"]
    CAMD["launchd com.stewart2.camd<br/>vision.camd 127.0.0.1:8751<br/>（唯一相機擁有者，camera.owner）"]
    STATE[("~/sp2-state/<br/>calibration.json + history/<br/>tapes/ runs/ board/ logs/<br/>env/<svc>.env deploy.log run/serial.owner")]
    G474["G474（控制器韌體）<br/>/dev/cu.usbmodem…"]
    CAM["USB 相機"]
    JOG["bench.jog :8745 127.0.0.1<br/>（LAB 工具，bridge 韌體，<br/>與 REAL 互斥，按需）"]
  end

  BR -- "/ws hwc/1（同一份租約）" --> SIM
  BR -- "/ws hwc/1（同一份租約）" --> REAL
  AG -- "/ws hwc/1（同一份租約）" --> REAL
  AG -- "/ws" --> SIM
  REAL -- "序列埠（exclusive）" --> G474
  REAL -- "tap（非阻塞）→ Pipe" --> TWIN
  TWIN -- "shadow 區塊" --> REAL
  REAL -- "RemoteSensor（UDS 球偵測頭）＋/api/camera/* proxy" --> CAMD
  CAMD --> CAM
  REAL --- STATE
  CAMD --- STATE
  JOG -. "改刷韌體才能用；serial.owner 在就拒絕" .-> G474
```

### 3.2 白話說明

- **felix 上常駐三個服務，全部由 launchd 管**：
  - **sim hub**（`:8730`）：純模擬，給使用者和 agent 隨時玩。沿用目前 playground 的角色。
  - **real hub**（`:8731`）：唯一能碰 G474 的行程。它開機時驅動器是關的；發現 G474 正在通電，就煞車，不會接續上次的動作（`host/link/linksup.py:120-130`）。
  - **camd**（`127.0.0.1:8751`，只綁 loopback，10-C13）：唯一能開相機的行程；頁面經 hub 的 `/api/camera/*` proxy 看畫面（12 §4）。
- **為什麼 sim 和 real 是兩個行程，不合成一個用開關切換**：一個行程內切換，等於讓一台通電的真機離 sim 操作只差一個錯誤指令；分開成兩個行程，故障範圍互相隔離，而且兩者可以同時在線。頁面是同一份 `control.html`；sim hub 和 real hub 各自提供這份頁面，頁面依 `hello.kind` 顯示 **SIM／EMU／REAL** 徽章。
- **使用者和 agent 用的是同一層**：使用者在瀏覽器開 `http://100.118.39.104:8731/control.html` 操作真機；agent 在 oscar 打 `uv run python -m host.client --hub real power enable`，走同一條 `/ws`，用同一份租約，經過同一張動詞表（`host/verbtable.py`，12）的分派。
- **影子孿生**是 real hub 的子行程：real hub 把實際寫上線的 TARGET／POWER／CONFIG／ORIGIN 和收到的 STATUS 丟進一個不會阻塞的佇列；子行程用 `SimMachine` 重播這些輸入，把預測結果傳回來。real hub 把它放進 frame 的 `shadow` 區塊（05 §8.5），頁面畫成第二台半透明的機器。
- **相機**：camd 擁有相機。主機要看球時，用 `RemoteSensor`（`vision/remote.py`）從 camd 的 UDS 取球偵測結果；校準流程也透過 camd 錄 ChArUco。camd **不讀機器狀態**（06 §13 第 2 項：`boardcal.retime` 已用 wall 時間對齊 run tick，`host/cal/boardcal.py:83-96`），依賴方向只有 hub → camd；也不再讀 legs daemon 的私有檔。
- **bench.jog** 不屬於這套系統：它要 bridge 韌體，跟控制器韌體只能二選一，換的話要重刷（`firmware/g474/platformio.ini:9-31` 的 `drg_st10` 對 `:73-75` 的 `bridge` env）。它只綁 127.0.0.1，並在啟動前檢查 `~/sp2-state/run/serial.owner`；有活著的擁有者就拒絕，訊息裡寫出擁有者是誰。
- **oscar** 不開序列埠，也不跑常駐服務。agent 驗證時才按需起 `:8710` sim 預覽，驗完就停（CLAUDE.md〈預覽〉）。

### 3.3 埠與位址（唯一來源：`deploy/endpoints.json`）

| 名稱 | 埠 | 綁定 | 誰 | 變化 |
|---|---|---|---|---|
| `sim` | 8730 | felix tailnet IP，加上 `SP2_ALLOW` | `com.stewart2.sim` | 原本的 `com.stewart2.twin` 改名 |
| `real` | 8731 | felix tailnet IP，加上 `SP2_ALLOW` | `com.stewart2.real` | **新增** |
| `camd` | 8751 | **127.0.0.1（loopback）**；頁面經 hub 的 `/api/camera/*`（10-C13） | `com.stewart2.camd` | 從手動啟動改成 launchd |
| `dev` | 8710 | 127.0.0.1 | oscar 按需（`host.client --hub dev` 的預設，12 §5） | 不變（07 §8.2 的鍵名是 `dev`） |
| `scratch1`、`scratch2` | 8711、8739 | felix tailnet IP | emu 驗收用的臨時 hub（09 §A） | **新增保留** |
| `clouddash` | 8720 | 127.0.0.1 | oscar `tools/clouddash/server.py` | 不變 |
| `bench` | 8745 | 127.0.0.1 | `bench.jog` | `lab:15` 從 8740 改成 8745 |
| ~~8740~~ | — | — | ~~legs daemon~~ | **刪除** |
| ~~8750~~ | — | — | ~~camsrv~~ | **刪除** |
| 主機位址 | — | felix `100.118.39.104`，oscar `100.79.106.79` | — | 只在 `deploy/endpoints.json` 出現一次 |

---

## 4. 元件職責

| 元件 | 檔案（新增／既有） | 職責 | 不做的事 |
|---|---|---|---|
| **擁有者 hub** | `host/server.py`、`host/served/reallive.py`（既有，288 行，要拆）、`host/live.py`（sim，300 行） | 擁有機器、租約、指令佇列、frame、hello、錄製觸發 | 不實作規則（呼叫 `powerrules`、`verbs`） |
| **動詞表** | `host/verbtable.py`（ws 列）、`host/routetable.py`（HTTP 列）、`host/verbs.py`（推導函式）；目錄 12（新增） | 每個動詞的名稱、參數 schema、前置條件代碼、安全類別、適用的 kind 和 rig、是否需要租約、是否緊急、對應的 GUI widget id、CLI 用法 | 不執行動作 |
| **分派** | `host/served/realcmd.py`（real／emu）、`host/commands.py`（sim） | 依動詞表把指令送到實作 | 不自己維護 KINDS／ACTIONS 清單 |
| **電源規則權威** | `host/safety/powerrules.py`（新增，純函式） | `verdict(action, view, ctx) -> Verdict(ok, code, message, hint)`、`can_all(view, ctx)`，加上 state 集合的資料表 | 沒有 I/O；不碰租約 |
| **Session** | `host/served/realsession.py` | 開關連線、tick runner、`power()`（委派給 powerrules）、模式安裝 | 沒有自己的 mode 詞彙 |
| **腿台架 rig** | `host/crankrig/`（新增套件，邏輯從 `host/legs/{engine,ops,run,safety}.py` 搬過來） | `--rig crank-level` 下的 `legs.{start,pause,resume,move}`，以及 `live.rig` 介面背後的 trim／zero／current（動詞是 `calrun.*`，12 §3.5） | 不開門（沒有 HTTP、沒有 ctl 目錄） |
| **校準儲存** | `host/cal/calstore.py`（新增）；`host/cal/calib.py`（型別化的 view 加驗證）；`ident/calfile.py`（bring-up 的客戶端） | 唯一的寫入者：鎖、讀改寫、`rev`、歷史、sign-off 紀錄、pending journal | `Calib` 不承載 ident 段落 |
| **校準動詞** | `host/calverbs.py`（P1.7 建立、P3.5 擴充） | `cal.*`（觀察、免租約）與 `calrun.*`（寫入／驅動、要租約）的分派，列見 12 §3.5 | 不在 tick 執行緒內跑擬合（擬合送 felix lane） |
| **模式登記** | `host/modereg.py`（既有，唯一的 mode 清單）加 `needs`；`host/safety/modegate.py`（新增） | mode 名稱、標籤、需要的校準步驟、就緒判斷 | 其他檔案不再定義 `MODES` |
| **模式建構** | `host/automodes.py`（既有）加 `host/modectx.py`（新增） | `build(ctx, mode, home)`；sim 和 real 各自提供一個 context | — |
| **影子孿生** | `host/shadow/{wiretap,machine,events,metrics,engine,anchor,feed,attach,floor,replay}.py`（新增，05 §9；不新增 `host/assemble.py`，05 D-10） | tap、子行程重播、殘差、離線重播 | 不在 real hub 的行程內跑 MuJoCo |
| **相機服務** | `vision/camd.py`、`vision/camd_http.py`（拆分）；`vision/remote.py`（新增） | 擷取、ChArUco 頭、球偵測頭、錄製、MJPEG、監督（自我重啟） | 不讀 legs ctl 檔；不寫校準檔 |
| **錄製** | `host/tapes/tape.py`（從 `host/legs/record.py` 搬過來）、`host/tapes/tapestat.py`、`host/tapes/tape_export.py`（新增） | 唯一的原始格式 `sp2.tape/1`；統計；轉成 `hwc.run/1` | — |
| **路徑和端點** | `host/paths.py`（新增）加 `deploy/endpoints.json`（新增） | state dir、校準、tapes、board、logs、埠、IP | — |
| **部署** | `deploy/`（新增目錄：`deploy-felix.sh`、`install.sh`、`sp2-host.sh`、`launchd/*.plist.in`、`newsyslog.conf`、`camd-app/`） | felix 服務的唯一來源 | 不放在 `~/tmp` |
| **使用者介面** | `web/control/*` | 唯一的操作頁（工作區：Operate／Bench／Calibrate／Compare） | 不跑 IK，不保留規則表 |
| **agent 文字介面** | `host/client.py`（293 行）拆成 `host/client/{api,cli,render}.py`（12 §5） | 子命令由動詞表自動產生，唯一的 argparse 在 `host/client/cli.py` | 不手寫子命令 |
| **agent 觀看頁** | `web/index.html`、`web/main.js` | 唯讀 `window.twin` | 不變 |
| **回放頁** | `web/replay/*` | 回放 `hwc.run/1`（由 tape 轉出）；`?vs=` 疊兩次執行來比對 | — |
| **LAB** | `bench/*`、`bench.jog` | 單顆馬達研究（bridge 韌體） | 不是這台機器的介面 |

---

## 5. 單一真相來源表

> 「擁有者」是唯一允許定義或寫入的地方；「要移除的副本」在所屬 phase 內刪除或改成 import。

| 概念 | 唯一擁有者 | 要移除的副本 | Phase |
|---|---|---|---|
| G474 序列埠擁有權 | `host.server --machine real:<dev>`（`RealLive`）；`~/sp2-state/run/serial.owner` 標示擁有者 | `host.legs.daemon`、`realsession.serve`／`main`、`realconsole.py`、`machsel.run_real`、`bench/recover.py` 和 `bench/hang_hunt.py` 自己開的 Session（改成 `host.client`，或標成 LAB 專用並加 owner 檢查）、`ident/live.py record_can` 直接 `open_machine` | P1 |
| 動詞清單、誰可以送、是否緊急 | **目錄 [`12-verb-catalog.md`](12-verb-catalog.md)**，程式 `host/verbtable.py`（ws）＋ `host/routetable.py`（HTTP），推導函式 `host/verbs.py`；`host.client` 子命令由它自動產生（`host/client/cli.py`） | `host/policy.py` 手寫的 `POLICY`／`REAL_POLICY`／`KINDS`／`TAKEN`（改成推導）、`host/served/realcmd.py:18` 的 `ACTIONS`、`host/link/wiremsg.py:22` 的 `ACTIONS`（改成由 verbs 匯入）、`web/control/power.js:10-17` 的 `CAN`、`web/zmove/main.js:11` 的 `CAN` | P1 |
| 電源前置條件和釋放守衛 | `host/safety/powerrules.py` | `Session.power`／`_release_guard` 內的邏輯（`realsession.py:103-139`，改成委派）、`commands.py` 的 sim power 分支（`:69-72`）、`host/legs/engine.py:129-156` 直接呼叫 power、`host/legs/ops.py:49-63,151-158` 的檢查、JS 的 CAN 表 | P1 |
| 租約（誰在操控） | hwc `hwc/serve/lease.py`（`LEASE=5.0`）；續約週期 `LEASE_RENEW_S` 在 hello 裡發布 | `web/zmove/main.js:13` 的 1 s、`host/client.py:28` 的 `RENEW=1.0` 改讀 hello | P1 |
| mode 清單和標籤（詞彙） | `host/modereg.py`；`hello.modes` 只帶 `{name,label,group,summary}` | `host/served/realframe.py:25`、`host/served/realsession.py:46`（`hold`）、`web/control/main.js:173-179`；`host/trial.py:29` 改名 `TRIAL_MODES`，並斷言它是 modereg 的子集 | P1 |
| 機器種類（SIM／EMU／REAL） | hello `kind`，加 `machineInfo{spec,rig,build,calibration}` | `web/control/main.js:214` 的 `real = !m.sim`、`status.js:115` 的文字、`catch/pitcher.js`／`disturb/card.js`／`catch/view.js` 各自依 `hello.sim`／`frame.sim` 是否為 null 的判斷（`web/control` 內字面 `sim == null` 不存在，實際位置見 `disturb/card.js:93` 註解；逐檔需重查） | P1 |
| 校準檔的寫入 | `host/cal/calstore.py` | `host/cal/calib.py:162-177` 的寫檔本體（`save` 變成 shim）、`ident/calfile.py:118-128` 的原子寫入、`host/legs/ops.py:97-98` 的 `zero-unbounded.json`、`host/cal/boardcal.py` 的 `boardcal.json`／`zero.json`、`calibration.pre-*`／`calibrations/` 這類手動副本（匯入成歷史 rev 0） | P0、P3 |
| 校準的 schema 和驗證 | `host/cal/calib.py`（host 欄位）加 `host/cal/calstore.py`（段落命名空間） | `ident/live.py:33` 的子集驗證、`calfile.derive_host` 的部分驗證 | P0 |
| sign-off | calstore 的 `signoff` 紀錄（綁定 legmap、sign、turns 的雜湊） | `calfile._measured` 自動 pop `signed_off`（`calfile.py:172-179`）；`meta.signed_off` 只留給舊扁平檔 | P0 |
| crank 零點（zero）真值的套用 | `host/cal/rezero.py`，**唯一入口** `calrun.zero.apply{source:manual\|board\|skip}`（12 §3.5；P1.7 建、只收 manual） | `boardcal.zero_commands` 印出的 `lg zero`、`skipwatch.lg()`、`skipwatch check --apply` 單張照片就套用、`skiplanding` 自己 shell 出 `lg` | P3 |
| theta↔crank 映射 | `host/crankrig/crankmap.py`（由 `host/legs/safety.py:36-41` 改名） | `host/cal/boardcal.py:48-50` 的 `th_q`、`host/cal/boardrun.py:61-63` 的 `theta_of` | P1、P3 |
| `TURN = 2π/16` | `host/cal/calib.py`（新增常數） | `host/cal/rezero.py:29`、`host/emu/rig.py:26`、`host/cal/boardhome.py:43`（改成 import） | P0 |
| ChArUco 標靶規格 | `vision/target.py`（marker = 0.75 × square = 14.625） | `boardcal.py:207`、`camd.py:211`、`backing.py:118` 的 0.75×；`skipwatch` 的 `Target()` 改成讀 baseline 內存的 target | P3 |
| 相機擁有權 | `vision.camd`（`com.stewart2.camd`）；`~/sp2-state/run/camera.owner` 點名擁有者，`usb:` 開啟者在 camd 活著時拒絕（13 §A9） | `~/tmp/camsrv.py`、`camsrv.command` | P3 |
| 主機端的相機和延遲校準 | `host/applied.py`（`ident.apply.Applied` 搬過來，P3.9；**不留 re-export shim**，同一個 commit 改全部 importer，06 §13 第 4 項） | `realsession._balance` 的標稱值、手動抄 `--stamp-lag` | P3、P5 |
| Balance 等模式的建構 | `host/automodes.build(ctx,…)` | `realsession._balance`（`:195-211`）；`returner.py:66`／`rallylive.py:81` 重複的 glide lambda | P5 |
| tilt cap 的推導 | `host/modectx.py` 的 `tilt_cap(plant, spec)` | `realframe.py:36-40` 和 `realsession.py:206-207` 兩份 | P5 |
| mode 是否可用（就緒） | `host/safety/modegate.py` 產生的 **頂層 `hello.readiness`**（08 §4.3；`{type:'readiness'}` 廣播、`readiness.get` 重送）；`missing[].code` 只用 08 §4.3 的表 | `hello.modes[].ready/missing`（舊稿，10-C3 作廢）、`web/control` 內任何就緒規則 | P1.4、P5.4 |
| 影子孿生的線路 key | `hello.shadow`、`frame.shadow`（05 §8.5）；套件 `host/shadow/` | 頂層 `twin`（舊稿 ADR-05）、`host/twin/`（舊稿 07） | P2 |
| 原始錄製格式 | `host/tapes/tape.py`（`sp2.tape/1`） | `realrecord` 只寫 hwc.run/1；`host.tapes.runlog.Run` npz 降為只讀的舊格式；`bench/lab_record.py` 自己寫一套佇列 writer（改成用 `tape.RunWriter`） | P4 |
| 回放文件 | `hwc.run/1`（只由 `host/tapes/tape_export.py` 和 sim 的 `host/record.py` 產生） | `meta.hz`／`meta.rate` 重複、`realrecord.unique()` 偷偷改名 | P4 |
| 執行統計（delay、rms、bias） | `host/tapes/tapestat.py` | `host/legs/runstat.py`、`gap.py` 內的定義 | P2、P4 |
| 埠和 IP | `deploy/endpoints.json`，由 `host/paths.py` 讀取 | `vision/camd.py:42`、`host/cal/boardrun.py:31`、`host/cal/skipwatch.py:51`、`host/legs/daemon.py:41,176`、`lab:15`、`tools/pgperf.mjs:5`、`tools/where.sh:11`、`tools/felix-lib.sh:5-6`、README | P4.1 |
| 執行期狀態目錄 | `~/sp2-state`（`SP2_STATE_DIR`；oscar 預設 `design/out`） | `~/tmp/sp2/*` | P4 |
| felix 服務定義 | `deploy/launchd/*.plist.in` | 手寫的 `~/Library/LaunchAgents/com.stewart2.twin.plist`、`lg start`、`camd.command`、`camsrv.command` | P4.2 |
| 部署的程式版本 | 每個服務一條 symlink `~/deploy/{sim,real,camd}` → `~/deploy/sp2-<sha12>`（07 §8.6；舊 `~/deploy/sp2-live` 原地保留到 sim 穩定 7 天，00-R28）；兩個 hub 的 sha 在 machine pill 並列（13 §A7） | `z-wt`、`board-wt`、`/private/tmp/sp2-run-1cda97fb…` | P1.10、P4 |
| 曲柄長度 | `cad/hardware.json:2`（等 STEP 重匯後改由 STEP 決定） | CLAUDE.md 的「曲柄 68.8 mm」改寫；calibration `meta` 加 `rig_sha`、`crank_mm` 戳記，載入時比對 | P0、P4.6 |
| Z 單軸工具 | `web/control/bench/ztool.js` | `web/zmove.html`、`web/zmove/*` | P1 |
| 腿台架的頁面 | `web/control` 的 Bench 工作區 | `host/legs/page.py` | P1 |
| min-jerk | `host/plan.py`（在 closure 內：只能呼叫，不能改） | `host/legs/safety.py:44`（無 clamp）改成呼叫 `plan`；`host/returnbits.py:13-24`（`_Glide` 的 min-jerk 公式）改成呼叫（行為差異要比對軌跡雜湊） | P1（crankrig 搬家時） |

---

## 6. 架構決策紀錄（ADR）

### ADR-01 一個擁有者行程：`host.server --machine real:<dev>`

- **決策**：G474 序列埠只由 real hub（`RealLive`）擁有，launchd 標籤 `com.stewart2.real`，埠 8731。`host.legs.daemon`、`realconsole`、`machsel.run_real` 都退役。其他需要碰機器的工具（`ident.*`、`bench/recover.py`、skiplanding）一律改成透過 `host.client` 呼叫 hub。
- **替代方案**：
  - A：保留 legs daemon 當第二個擁有者，加 lock file。保留了兩套 power 路徑、兩種格式、兩個頁面，違反目標 6。
  - B：讓 legs daemon 當唯一擁有者，把 hub 搬過去。會丟掉租約、policy、hwc 協議、認證和 `host.client`，等於重寫。
  - C：新增一個 `machined` 專門擁有序列埠，hub 和 legs 都當它的客戶端。多一層 IPC 和一個行程，而重複的操作面一個也沒解決。
  - D：一個 hub 在執行期切換 sim 和 real。通電的真機離錯誤指令只有一步，故障範圍也混在一起。
- **理由**：hub 已經有最嚴的安全路徑：釋放守衛（`realsession.py:118-139`）、jump guard（`realrun.py:28-29,91-96`）、Stop 走獨立執行緒（`reallive.py`）、租約（`realcmd.py:21-38`）、certification；而 agent 和 GUI 本來就走它。legs daemon 只是同一件事的第二份、比較弱的實作：沒有租約、沒有 tilt 守衛（`engine.py:129-156`），而且 tailnet 上沒有驗證。
- **後果**：
  - 腿台架要搬進 hub（ADR-03）。
  - 切換當天需要使用者在場，驅動器關閉（§10）。
  - `serial.owner` pidfile 讓「誰拿著序列埠」看得見：`linkio` 搶不到序列埠時的錯誤訊息要讀它，寫出擁有者。
  - sim hub（8730）照常常駐。

### ADR-02 動詞表是 GUI 和 CLI 共用的那一層

- **決策**：`host/verbtable.py`（ws）與 `host/routetable.py`（HTTP）是凍結的資料表，欄位以 12 §1 為準（`type.action`、`kinds ⊆ {sim, emu, real}`、`rigs ⊆ {platform, crank-level}`、`lease`、type 旗標 `drives`／`coalesced`、key 旗標 `urgent`／`pausing`／`paused_ok`、`args` schema、`widget`、`cli`／`cli_why`、`agentArm`）；`host/verbs.py` 是推導函式。下列都從它推導：
  - `policy.py` 的 `POLICY`、`REAL_POLICY`、`KINDS`、`TAKEN`；
  - `realcmd`、`commands` 的分派表；
  - hello 的 `verbs`（新增 key）；
  - `host.client` 的子命令；
  - 頁面按鈕的啟用／停用和提示文字。

  租約規則統一：
  - `claim` 在 sim 上也有效（回「claimed」）；
  - `leads()` 接受 `holder in (None, page)`，讓第一個被收下的指令就取得租約，跟 hwc 的設計一致；
  - Stop、`stopScript`、`claim`、觀察類動詞（status、ranges、inspect）人人可用；
  - `host.client power stop` 不先 claim。
- **替代方案**：
  - 只在 control 頁補上 `claim`：是必要的第一步，但留下 4 套 mode 詞彙和 6 份 power 規則。
  - 整個 GUI 由動詞表生成：過度設計；版面仍手寫，只推導啟用狀態、標籤和原因。
  - 建置時從 Python 產生 JS 表：仍然是兩份產物；hello 下發的表永遠是最新的，還能帶上動態守衛（tilt、讀數新舊）。
- **理由**：使用者要求「同一層、不同介面」。判準是：每個按鈕都有對應的 `host.client` 指令，每個 `host.client` 指令都有按鈕，或寫明不做按鈕的理由。測試 `tests/test_verbs_parity.py` 與 `tests/control_verbs.test.mjs`（12 §6）會檢查這點。
- **後果**：
  - `move` 和 `script` 在所有 kind 上都不需要先切 mode，會隱含進入（sim 的 `commands.py:40-49` 拿掉 mode gate；`commands.py` 不在 closure 內）。
  - 真機只會列出 `ready` 的 mode。
  - hello 新增的 key 都是消費端自己的 key，不改 hwc 的必要欄位。

### ADR-03 「腿分開」台架是 rig 選項，不是另一個行程

- **決策**：`host.server --machine real:<dev> --rig crank-level`（或在 `env/<svc>.env` 設 `SP2_RIG=crank-level`）。rig 在啟動時決定；要換 rig，就在驅動器關閉時重啟 hub，部署腳本有閘擋著。
  - crank-level 下 hub 停掉平台的 tick runner（沿用 `engine.py:35` 的作法），由 `host/crankrig/engine.py` 以 200 Hz 驅動 `session.machine`。動詞是 `legs.start|pause|resume|move`；trim、zero、current 走 `calrun.trim`、`calrun.zero.apply`、`calrun.current`（12 §3.5，00-R2）。
  - power 一律走 `Session.power`；`powerrules` 在 `rig=crank-level` 時只跳過 tilt 規則（沒有平台就不會倒），而且原因要寫進錄製檔的 header。其他守衛（pose、qok、讀數新舊、state、runner 是否還活著）照樣執行。
  - platform 的 mode 和 script 在 crank-level 下會被 readiness 標成 `missing: ["rig: crank-level"]`。
- **替代方案**：
  - 在執行期用動詞切 rig：多一種要測的狀態轉移，而拆裝本來就是實體動作，重啟的成本可以忽略。
  - 讓 legs 繼續當獨立 daemon：見 ADR-01 A。
- **理由**：腿台架只是「同一台機器少了平台」，屬於 profile，不是另一種機器。
- **後果**：
  - `lg`、ctl 目錄、`host/legs/page.py`、`daemon.py` 和 `ops.py` 的門（HTTP、ctl）刪除；邏輯搬進 `host/crankrig/`。
  - 一併修掉 ctl 單 token 讓 daemon 當掉（`ops.py:147-149`）、ctl move 蓋掉進行中的 ramp（`ops.py:193`）、HTTP 逾時後指令仍在佇列裡（`daemon.py:156-159`）這幾個 bug；它們會隨門一起消失。
  - agent 第一次拿到完整的文字介面（`host.client legs …`）。
  - **先查證**：legs run 直接下 crank 角，平台的 `Host` 沒有這種模式。所以 crankrig 保留自己的 200 Hz 執行緒，跑在 hub 行程內，取代平台 runner，不跟它同時跑。

### ADR-04 bench.jog 的地位：LAB 工具，不屬於系統

- **決策**：bench.jog 留下，當單顆馬達研究工具，但：
  - 只綁 `127.0.0.1:8745`（`lab:15` 改成 8745）；
  - 啟動前檢查 `serial.owner`，有活著的擁有者就拒絕；
  - `POST /api/cmd` 檢查 Origin 和 Content-Type；
  - `stop_all` 對每顆驅動器各自 try，一顆失敗不影響其他顆煞車（`jog.py:234-238`）；
  - `suite`、`tune`、`multi_tune`、`limits` 加 `try/finally rig.stop_all()`；
  - 頁面標題加「LAB — 不是整機介面」。
- **替代方案**：併進 hub 成為 `bench` kind。韌體映像不同、文字協議不同，兩者共享的只有那塊板子；代價高，安全論證也比較弱。等 hub 穩定後再評估。
- **理由**：換韌體就必須重刷，兩者在物理上就是互斥的。
- **後果**：`docs/entrypoints.md` 寫清楚「要重刷才能用」；bench 結果的歷史格式（F5、F7）凍結，只讀。

### ADR-05 影子孿生：子行程、線上位元組重播、編碼器空間殘差

- **決策**：
  - **Tap**：`host/link/linkcore.py`（不在 closure 內）的 `_write`（`:90`）和 `_on`（`:161`）呼叫一個可選的 listener，listener 是 `host/shadow/wiretap.py` 的 `WireTap` 環形緩衝（不叫 tape，避免撞 `host/tapes/tape.py`，05 §7）。不阻塞，滿了就丟並計數。它取代 `RealRunner.sent_log`（`realrun.py:41,100`），`Recording` 變成它的另一個消費者。
  - **子行程** `host/shadow/engine.py`（`Shadow`，由 `host/shadow/feed.py` 的 `ShadowFeed` 經 `Worker` 呼叫）：比照 certify worker 的 QoS 和 nice。內容：
    - 用 `host/shadow/machine.py` 的 `build()` 建 `Plant`、`SimMachine`（經既有的 `wired(..., speed=F5_RPM_MAX)`，`host/machine.py:196-203`），再建 `Runner`；速度要明確傳入，不吃 `wired` 的預設 2500。**不新增 `host/assemble.py`**（05 D-10：`wired` 已是唯一接線函式）；
    - `TapeHost.tick` 對 tape 的 q 做零階保持；
    - power 事件用 `SimMachine.power` 重播；
    - `set_zero` 取自校準檔；
    - `link=None`，固定的延遲偏移取自校準的 `latency` 段。
  - **殘差**：在編碼器空間比較真機 `status.q` 和影子 `status.q`。預設模式是「每 N 秒用真機讀數重新錨定」（視窗預測誤差），也提供「自由執行」模式。NaN、非 `on`、link lost、qok 不完整的樣本要遮罩並計數。
  - **Frame**：新增頂層 **`shadow`** 區塊（欄位以 05 §8.5 為準：`state`、`q[36]`、`pose`、`res{…}`、`anchor`、`hidden.pose`、`cost`），絕對不能放在 `sim` 底下。（原稿寫 `twin`，已依 05 §7 與 10-C6 改名。）
- **替代方案**：
  - 在 real hub 行程內開執行緒：搶 GIL 與 CPU 會拖慢 800 Hz tick（`realrun.py:46` 的 `setswitchinterval`）。這是唯一理由（D6、00-R24）；no-mujoco 測試只管 `MODULES` 的 import 當下，執行期 lazy 載入是允許的。
  - 把 page 指令餵給第二個 `Live`：主機的規劃器、trim、resync 在 sim 和 real 上不同，指令並不是機器真正的輸入。
  - 在 `RealMachine.send` 掛 tap：會漏掉 power 指令和實際被丟棄的封包。
  - 在 oscar 跑影子：違反「oscar 只跑輕量」。
- **理由**：線上的 crank 角是最窄、最確定的介面；linklog 已經雙向存了同樣的位元組，所以同一個引擎也能離線重播。
- **後果**：
  - 分三層交付：第一層是設定點對量測值的疊圖（不改主機），第二層是影子孿生，第三層是錄製檔配對比較。
  - 已知的限制要在頁面上標明：影子模擬的是 Python 韌體鏡像，不是 C 韌體；也沒有球、手、線材這些負載。
  - 每一步的 CPU 成本還沒量過：先在 emu 量，並設 tick lateness 閘（P2.6）。

### ADR-06 校準：一個儲存、一個寫入者

- **決策**：`host/cal/calstore.py` 是唯一會開 `calibration.json` 來寫的程式。
  - **格式**：頂層 `version: 1` 和扁平的 host key 不變，所以所有舊讀者和舊檔都還能用。新增 `rev`（遞增整數）、`signoff`、`lens`、`board`、`pending`、`trim_pending` 這幾個命名空間。`meta` 加 `rig_sha`、`crank_mm`，載入時跟 `cad/hardware.json` 和 rig 比對，不一致就大聲失敗。
  - **`CalStore.update(actor, reason, fn, expect_rev=None)`** 的步驟：
    1. 對 `<path>.lock` 取 `fcntl.flock`；
    2. 讀出整份 dict；
    3. 執行 `fn(dict)`，只改這個 actor 擁有的 key；
    4. 用 `calib.validate` 驗證；
    5. 把**寫入前的舊檔**完整快照到 `calibration.history/NNNNNN-<utc>-<actor>.json`，並 fsync；
    6. 在 `history/index.jsonl` 加一行（rev、sha256、actor、reason、changed keys）；
    7. `rev+1`，用 `os.replace` 換上新檔。
    - `expect_rev` 不符時丟 `Conflict`。
  - **`calib.save`** 簽名不變，變成只改 7 個 host key 的 shim。
  - **`CalFile`** 的 `data` 就是 store 裡的文件；`record` 呼叫 `update(actor=f"bringup:{step}")`。
  - **sign-off**：`{by, at, rev, hash(legmap,sign,turns), confirmed}`。真機的閘要求雜湊相符，而且 `leg_map.confirmed == true`。舊的扁平檔（沒有 `steps`，且 `meta.signed_off is True`）照樣能開，hello 會帶警告「legacy sign-off」；felix 今天就是這種檔，不能讓它打不開。
  - **rezero 先寫 journal**：`begin("rezero")` 寫入 `pending`，執行 ORIGIN，驗證通過才 `commit`；失敗就嘗試 `origin(舊 k_of)` 再清掉 `pending`。開機時若看到 `pending`，在 `cal.reconcile` 之前拒絕 enable。
- **替代方案**：
  - 拆成 host.json 和 bringup.json 兩個檔：產生同步問題。
  - 讓 `Calib` 承載所有段落：真機路徑會耦合到 ident 的 numpy 形狀。
  - 只在 `calib.save` 加 merge：只修好丟段落，鎖、歷史、sign-off 和 rezero 順序都還是問題。
  - 用 sqlite：檔案不能 grep 也不能 diff，`calibration_sha` 也就沒有意義。
- **理由**：`calib.save` 只寫 7 個 key（`calib.py:81-83,162-177`）；`calfile.derive_host` 會蓋掉 rezero 的 turns；`rezero` 先 ORIGIN 再存檔（`rezero.py:89,94`）；`leg_map.confirmed` 從來沒進過閘（`calib.py:130-138` 只檢查 placeholder 和 identity）。這些都是同一個病：寫入者不只一個。
- **後果**：
  - P0 是所有後續工作的前提。
  - felix 的 `calibration.pre-*` 和 `calibrations/`（15 份）匯入成歷史後退役。
  - 先查證：G474 的 ORIGIN 是否揮發、回滾的 ORIGIN 是否一定做得到（讀 `realmachine.origin` 和 `tests/test_g474c_origin.py`）。

### ADR-07 camd 是感測器服務，而且是唯一的相機擁有者

- **決策**：
  - `vision.camd` 改寫在 `UsbSource` 之上，有兩個偵測頭：ChArUco 用於校準（偵測頻率上限沿用 `MAX_FPS`，`camd.py:45-49`），球偵測給主機。
  - 提供 `/status`、`/frame`、`/snap`、`/record`、`/stop`，另加 `/stream`（MJPEG，取代 camsrv）。
  - 監督：擷取執行緒出錯時，`/status` 回報 `camera: dead`，行程以非零碼結束，讓 launchd 重啟。`rec` 加鎖；`seconds` 限制成有限值；HTTP 回真實狀態碼。
  - 主機用 `vision/remote.py` 的 `RemoteSensor` 取用：06 P3.3 已定案傳「偵測結果加擷取時間戳」（UDS `~/sp2-state/run/camd.sock`），影格層的 `Source` 留作 camd 內部的 `TapSource`。camd 只綁 loopback（10-C13），並寫 `~/sp2-state/run/camera.owner`（13 §A9）。
  - camd 不需要機器狀態（06 §13 第 2 項），不連 hub；依賴方向只有 hub → camd。
  - launchd `com.stewart2.camd` 透過一個簽了名的 app bundle（帶 `NSCameraUsageDescription`）取得 TCC 授權。如果 TCC 不吃這個作法，就退回「`camd.command` 設成登入項目（Terminal）」。
- **替代方案**：
  - 把相機放進 `host.server`：TCC、CPU 預算和校準錄製都綁到 hub，重啟 hub 就斷錄製。
  - 保留 camd 和 camsrv 兩個，加一把鎖：仍是兩個擁有者。
- **理由**：felix 上 camd 和 camsrv 同時活著，都有開相機（`felix ps`）；camd 的執行緒沒有例外處理（`camd.py:83-103`），而且跟 legs daemon 的檔案格式耦合（`camd.py:44`）。
- **後果**：
  - 讓相機在 launchd 下取得 TCC 授權，需要使用者點一次（§10）。
  - 先查證：同一台相機能否被兩個行程同時開？ball camera 和 board camera 是否是同一個實體裝置？

### ADR-08 一種錄製格式：`sp2.tape/1`

- **決策**：
  - 原始紀錄只有一種：JSONL，行的種類有 header、tick、event、end、stat，可選 `.gz`。它沿用 `host/legs/record.py` 的容器和非阻塞的 `RunWriter`（`record.py:30-48`），搬到 `host/tapes/tape.py`。
  - header 加 `schema: "sp2.tape/1"`、`kind`、`channels`（名稱、形狀、單位、座標框），以及由同一個 `provenance()` 產生的 git、calibration_sha、calibration rev、fw、cfg、machine、rig、scale。舊 key 全部保留。
  - 沒有 `schema` 的舊檔讀成 `sp2.tape/0`。
  - `hwc.run/1` 只當回放頁用的衍生檔，由 `host/tapes/tape_export.py` 產生；sim 的 `host/record.py` 照常輸出。
  - `host.tapes.runlog.Run.from_tape()` 讓 ident 的估計器能吃真機的 tape。
- **替代方案**：
  - 用 npz 當原始格式：要搬 163 份真機檔，而且 npz 不能邊寫邊附加，當機就整份沒了。
  - 用 `hwc.run/1` 當原始格式：它凍結、有損（4–5 位小數，沒有 stamp、health、camera），餵不了 ident。
  - 用 Parquet、HDF5：多一個依賴，對 200 Hz × 6 通道沒有好處。
- **理由**：不可取代的資料已經是這個容器；當機也安全（每行 flush）；讀者會忽略不認得的 key，所以只要新增欄位就不用遷移。
- **後果**：
  - `gap`、`frf`、`replay` 改吃 tape；分析時要讀 `dropped`，並標記 `lossy`。
  - 回放頁改成 kind 登記表（`web/replay/kinds.js`），未知 kind 退回通用畫面，不會丟例外（今天的 `main.js:62,83-85` 會丟）。
  - `hwc.run.write` 的原子寫入在 hw-console 修，修完升 pin。

### ADR-09 felix 部署由 repo 管理

- **決策**：
  - `deploy/launchd/com.stewart2.{sim,real,camd}.plist.in` 由 `deploy/install.sh` 冪等地 bootout、bootstrap；範本含 `ExitTimeOut 60`、log 路徑 `~/sp2-state/logs`、`newsyslog` 輪替。
  - `deploy/sp2-host.sh` 是唯一的 plist 執行目標，它讀 `~/sp2-state/env/<svc>.env`（`SP2_MACHINE`、`SP2_RIG`、`SP2_SHADOW`），並自己 export `SP2_STATE_DIR`、`SP2_SERVICE`、`SP2_ALLOW`（取自 `deploy/endpoints.json`）（07 §8.1、P4.2b；**不設** `SP2_CALIBRATION`：校準路徑由 `SP2_STATE_DIR` 推導，`SP2_CALIBRATION`〔`host/cal/calib.py:142`〕只留作測試覆寫，00-R21）。
  - `deploy/deploy-felix.sh <svc> <sha|main>` 的步驟（**唯一規格是 07 §8.6**，此處只摘要）：
    1. `lockf` 部署鎖，`git fetch`，解析 sha；
    2. 閘 1（real／camd）：`uv run python -m host.deploygate <svc>` 讀 `/api/deploy`，只有 off、或 fault 且全部驅動器 off 才放行；`--force-human` 只有使用者本人能打（agent 永遠不傳，U3）；
    3. `git worktree add` 新的 `~/deploy/sp2-<sha12>`、`uv sync --frozen`；assets 依序：`--assets-from`（收割 lane 產物，13 §A11）→ 從現行部署 APFS clone → `--build-assets`（`tools/lane.sh` 背景）；
    4. 跑 `host.server --check` preflight（載入校準、資產、imports，不開序列埠）；
    5. 閘 2（real）再跑一次，並以 `POST /api/deploy/hold` 擋住窗口內的 enable；
    6. 切換 `~/deploy/<svc>` symlink，`launchctl kickstart -k`，輪詢 `/api/deploy` 直到 sha 相符（≤ 90 s，逾時自動回滾）；
    7. 在 `deploy.log` 記下 §8.5 的 JSONL 行。
    - 回滾就是用前一個 sha 再跑同一支腳本：`deploy-felix.sh <svc> <prev>`。
  - `host.server` 提供 `GET /api/deploy`（sha、dirty、uptime、kind、rig、calibration sha 和 rev、state dir）。
  - 執行期狀態集中在 `~/sp2-state`，每天由 `com.stewart2.backup` 複製到冷藏碟 `/Volumes/TOSHIBA EXT/sp2-state/`（照 `~/butler/docs/cold-drive-access.md`；exFAT 不保留權限也沒有 symlink，所以只複製一般檔案）。
- **替代方案**：
  - 保留 `~/tmp/sp2`，只補文件：`~/tmp` 不是受管理的位置，而它放著現役校準和唯一的真機歷史。
  - 單一服務自動偵測序列裝置：等於悄悄取得硬體擁有權。
  - 兩個服務都用 8730：埠衝突。
- **理由**：playground 落後 main 308 個 commit（`56a18328` 對 `3ba6e417`）；真機由 `nohup` 起在已合併分支的 worktree 上；`com.stewart2.twin` 上次結束狀態是 1，原因沒人知道。
- **後果**：
  - CLAUDE.md 的部署說明改成指向這支腳本。
  - `docs/architecture.md:271` 承諾的停機流程（`shutdown_timeout` 5 s；該文件沒有 `ExitTimeOut` 字樣）終於實作。
  - 改 MANIFEST 的 `services` 屬於 butler 的範圍：要同步更新 `~/butler/MANIFEST.json`，再 `bpush`。

### ADR-10 電源規則的權威與鏡像

- **決策**：`host/safety/powerrules.py` 是純函式，不做 I/O，輸入是 `(action, view, ctx)`：`view` 是 state、drives、qok、pose 是否已知、讀數新舊、tilt、runner 是否失敗；`ctx` 是 kind、rig、force、leg、actor。它回傳穩定的 `code`：`pose_unknown`、`qok_bad`、`reads_stale`、`tilted`、`host_dead`、`state_not_allowed`、`needs_force_confirm`、`not_on_kind`，等等。
  - `Session.power`、sim `commands.py` 的 power 分支、crankrig 都呼叫它。
  - frame 帶 `power_can`（每個動作的 verdict）；頁面依它畫按鈕和提示。
  - `force`：只接受人類頁面送來的，而且要先拿到 `needs_force_confirm` 的確認 token（10 秒內）。`host.client`（`agent` 角色）送 `force` 一律拒絕（`force_human_only`），CLI 不提供 `--force`（U3 已定 2026-11-28：僅人類）。
  - `release_retry` 的預設改成 `force=False`；`bench/recover.py:37` 和 `hang_hunt.py:41,80` 明確傳 `force=True` 並印出警告。
  - 補上 runner 已死時拒絕 enable。
- **替代方案**：
  - 改 `host/fwpower.py`，讓 Python 韌體模型多出 reboot、qok 和 release-confirm：`fwpower.py` 在 closure 內（實測），不能改。sim 的對等性改由 `powerrules` 依 kind 處理，例如 sim 收到 `reboot` 回 `not_on_kind`。
  - 只放在韌體：主機不知道韌體的 verdict，就沒辦法在點擊前先顯示。
- **理由**：同一個「釋放」手勢目前有四種安全等級（T3 R7）。
- **後果**：韌體仍然是最後一道防線（250 ms 靜默就 fault、自己確認 release、沒有 qok 就拒絕 enable）。另外加一個常數釘測試：Python 的 `fw*` 常數對 `fw_cfg.h`，只讀不改。

### ADR-11 mode 只有一個登記處，靠就緒判斷開放

- **決策**：
  - `modereg.ModeSpec` 加 `needs: frozenset[str]`（需要的校準步驟、camera_live、ball、wall、rig）。
  - `host/safety/modegate.py` 的 `readiness(live, mode) -> {ok, missing[]}`。
  - real 和 sim 的 hello 都發布 modereg 的全部 mode（`hello.modes` 只有詞彙），就緒另放頂層 `hello.readiness`（08 §4.3，10-C3）；頁面據此畫出 mode 列（停用的 mode 以 `missing[].why` 當提示）。
  - 真機分階段開放 S0–S5（見 P5）；升到下一階的依據是「上一階有錄製且以 `done` 結束」。
- **替代方案**：
  - 用一個布林值「已校準」：看不出缺的是哪一步。
  - 直接放寬閘門：模式少了欄位就會當掉，或者拿標稱的相機去打真的球。
- **理由**：目前有四套詞彙（modereg、`realframe.py:25`、`realsession.py:46`、`trial.py:29`），外加頁面寫死的那一套。
- **後果**：`tests/test_real_live.py:45` 改成跟登記處對齊。

---

## 7. 刪除清單

| 項目 | 位置 | 刪除的前提 | Phase |
|---|---|---|---|
| `host/legs/daemon.py`、`page.py`、`ops.py` 的 HTTP 和 ctl 門、`looptime.py`（確認沒有其他 importer 後） | repo | `host/crankrig` 和 Bench 工作區通過 `tests/test_crankrig_emu.py` | P1.8 |
| `host/realconsole.py`、`realsession.serve`／`main`、`machsel.run_real` | repo | `host.client` 涵蓋 status、power、wait；`tests/test_link_hostsafety.py:247,261` 已改寫 | P1.8 |
| `web/zmove.html`、`web/zmove/*` | repo | Z 工具搬進 control；`tests/test_real_move.py:50` 改測 control | P1.8 |
| `web/control/power.js` 的 `CAN`、`main.js:173-179` 寫死的 mode 列、`hostwords.js` 的預設值 | repo | hello 的 `verbs`、`modes`、`power_can` 上線 | P1.6 |
| `realframe.MODES`、`realsession.MODES` | repo | modereg 統一 | P1.4 |
| `RealRunner.sent_log` | repo | tape 上線 | P2.2 |
| `host/legs/runstat.py`、`record.py` 的本體（留一個版本的 re-export shim） | repo | `host/tapes/tape.py`、`tapestat.py` | P4.3 |
| `zero-unbounded.json` 的寫入者 | `host/legs/ops.py:97-98` | 改用 `trim_pending` 段 | P0.5 |
| `boardcal.json`、`zero.json` 的輸出、`boardcal.zero_commands`／`th_q`、`skipwatch.lg()`、`skipwatch check --apply` 單張照片路徑 | repo | `calrun.zero.apply` 上線 | P3.4、P3.5、P3.7（06 編號） |
| `web/control/pace.js` | 搬到 `tools/` | `tools/ghostlat.mjs`、`tests/pace.test.mjs` 跟著搬 | P4.5 |
| `bench/limits_plot.py`、`balance/sweep.py` | repo | 零引用（T11 grep） | P4.5 |
| `bench/oscillation.py:14-17 trajectory()` | repo | 測試改用 `lab_trajectory` | P4.5 |
| `.claude/worktrees/vision-rehome` | oscar | 分支 `skip-landing-rest` 已合併或封存 | P4.5 |
| `~/tmp/camsrv.py`、`~/tmp/camsrv.command` | felix | camd 的 `/stream` 上線（P3.2）並完成 felix 視覺切換 | P3.10 |
| `~/tmp/sp2/bin/lg`、`lge`、`lg.proto`、`legsd.py`、`legsd-old/`、`legsd.log` | felix | 切換完成（P1.10）並穩定 7 天 | P4.5 |
| `~/tmp/sp2/z-wt`、`board-wt` worktree | felix | 上面的行程已經搬到 `~/deploy/{real,camd}`（→ `sp2-<sha12>`，07 §8.6） | P4.5 |
| `/private/tmp/sp2-run-1cda97fb…-28194` | felix | 沒有活著的行程；`tools/felix-gc.sh` 加上清理這類孤兒 | P4.5 |
| `~/tmp/sp2/{calibration.pre-*,calibrations/}` | felix | 匯入成 `calibration.history` rev 0 並核對雜湊 | P0.7 |
| `~/tmp/sp2/{runs,board}` | felix | **複製**到 `~/sp2-state` 並核對數量和雜湊；原檔保留到使用者確認（§10 U9） | P4.4 |
| `~/tmp/sp2/{data,scripts,proto,arms,run100*.json,ctl-emu,runs-emu}` | felix | 先封存到冷藏碟；刪除由使用者確認 | P4.4 |
| `com.butler.stewart.plist`（1.0）和約 150 MB 的 log | felix | **使用者決定**（另一個專案的東西） | §10 |
| 手寫的 `com.stewart2.twin.plist` | felix | 由範本產生的 `com.stewart2.sim` 取代（P4.2c bootout；plist 與 `sp2-live` 留到 sim 穩定 7 天，00-R28） | P4.5 |

---

## 8. Phase 地圖

### 8.1 相依關係

```mermaid
flowchart TD
  P0["P0 校準完整性<br/>calstore / sign-off / rezero journal"]
  P41["P4.1–4.2 路徑、端點、部署工具<br/>（只部署 sim）"]
  P1a["P1.1–1.6 powerrules / verbs / 租約 / mode / hello / playground"]
  P1b["P1.7–1.9 crank-level rig / 刪門 / serial.owner"]
  CUT["P1.10 felix 切換擁有者<br/>（使用者在場，驅動器關）"]
  P2["P2 影子孿生"]
  P3["P3 校準動詞 + 視覺"]
  P4r["P4.3–4.7 tape / 遷移 / 刪孤兒 / 文件 / bench 衛生"]
  P5["P5 真機模式 S1–S5<br/>（實機升階由使用者執行）"]
  P0 --> P1a
  P0 --> P41
  P1a --> P1b
  P41 --> CUT
  P1b --> CUT
  CUT --> P2
  CUT --> P3
  P1a --> P2
  P2 --> P4r
  P3 --> P4r
  P3 --> P5
  P2 --> P5
  CUT --> P4r
```

### 8.2 白話說明的執行順序

1. **P0** 先做：只碰 closure 外的 `host/cal/calib.py`、`host/cal/rezero.py`、`ident/calfile.py`、`host/legs/ops.py`，風險最低。它修的是一個今天還沒觸發、但第一次 bring-up 就會觸發的資料遺失 bug。
2. **P4.1–P4.2**（路徑、端點、部署工具）跟 **P1.1–P1.6** 並行。部署工具先只拿來把 sim playground 從 `56a18328` 升到 main，順便演練部署腳本。這一步不碰真機。
3. **P1.7–P1.9** 把腿台架搬進 hub，在 emu 上通過驗收。
4. **P1.10 切換**：使用者在場、驅動器關閉時，停掉 pid 18708 的 legs daemon，啟用 `com.stewart2.real`，`--rig` 依實體當下裝了什麼由使用者決定（**U13**；證據顯示平板已裝，04 DV2 傾向 `platform`）。
5. **P2** 和 **P3** 並行，兩者互不相干：P2 改 `linkcore`、`host/shadow/`、`web/control/compare`；P3 改 `vision`、`ident`、`calverbs`。
6. **P4.3–P4.7** 收尾：tape、遷移、刪孤兒、文件。
7. **P5** 要 P3 的 `Applied`、相機，加上使用者在實機上完成 bring-up，才逐階開放。

### 8.3 通則（每個步驟都適用）

- **Commit 邊界**：每個 `P#.#` 是一個 commit（太大的話拆成 `a/b`）。commit 完立刻 push。每個 commit 前跑 `npm run lint` 和 `npm run test:changed`（後者已經會送 felix），並跑 `uv run python tools/closure-guard.py`，必須是 `0 in it`。
- **回滾**：預設是 `git revert <sha>` 再 push，然後用 `deploy-felix.sh <svc> <prev>` 部署回去。會改變磁碟上資料的步驟，另外寫資料層的回滾。
- **測試**：只跑 `test:changed` 選到的；emu 整合測試用 `sh tools/run.sh`。不跑全套。

---

## 9. 各 Phase 的實作步驟（**已被取代：superseded**）

> **本節只保留作為設計脈絡，不得照它動工**（00-R1）。本表的步驟編號、檔名與 frame 鍵已與各章脫節，例如：本表 P3.1＝camd、P3.4＝calverbs，06 的權威編號是 P3.1＝純函式單一來源、P3.2＝camd、P3.5＝校準動詞；本表 P5.4＝planner，08 是 P5.4＝就緒／梯度；本表的 `host/twin/*` 與頂層 `twin` 已改為 `host/shadow/`、`shadow`。**步驟的唯一權威是各章的步驟卡**：P0＝03 §8、P1＝04 §8、P2＝05 §9、P3＝06 §8、P4＝07 §9、P5＝08 §6，加上 13 §A 的增補卡；順序見 00-README §7。

### P0 校準完整性

| 步驟 | 檔案 | 函式／類別 | 行為 | 測試 | 驗收 | 回滾 |
|---|---|---|---|---|---|---|
| **P0.1** calstore | 新增 `host/cal/calstore.py`（≤250 行）；改 `host/cal/calib.py`（`save`） | `CalStore(path)`：`.read()->dict`、`.update(actor, reason, fn, expect_rev=None)->int`、`.history()->list`、`.restore(rev, actor)`；`Conflict(Exception)`；`calib.save(calib, path=None, *, actor="host", reason="")` | 照 ADR-06 的 1–7 步。`calib.save` 只覆寫 `version, legmap, sign, turns, zero, current_ma, meta` 這 7 個 key，其他 key 一律原樣保留。歷史目錄是 `<path的目錄>/calibration.history/` | 新增 `tests/test_calstore.py`：`test_host_save_keeps_bringup_sections`、`test_update_conflict_on_stale_rev`、`test_history_snapshot_before_write`、`test_restore_writes_new_rev`、`test_flock_serialises_two_writers`（兩個 `multiprocessing` 程序各寫 50 次，最後 `rev == 100` 且沒有遺失） | 一份 12 段的 CalFile 被 `calib.save` 寫過之後，非 host key 以 canonical JSON 比對完全相同；舊版 `calib.validate` 仍能讀新檔（`rev` 等新 key 被忽略）；closure-guard 回 `0 in it` | 資料面：新檔對舊程式向下相容，不必轉換；`calibration.history/` 可以留著 |
| **P0.2** CalFile 改當客戶端 | `ident/calfile.py`（211 行） | `CalFile.save`→`CalStore.update(actor=f"bringup:{step}")`；刪掉自己的原子寫入（`:118-128`）；`derive_host` 只在 `step.host_rev == store.rev` 時才推導；不再用 `homing.turns` 蓋掉較新的 host turns | 一個 step 被記錄時，會連同它輸入時的 rev 一起存；之後若做了 rezero，依賴的步驟（homing、level、level-final）會標成 `stale`，不會被回滾 | `tests/test_ident_hostcalib.py` 加 `test_record_does_not_revert_rezero_turns`、`test_dependent_steps_stale_after_rezero` | 兩個測試都通過；`tests/test_ident_bringup.py` 維持綠燈 | git revert |
| **P0.3** rezero 加 journal | `host/cal/rezero.py`、`host/cal/calstore.py`（`begin`、`commit`、`abort`）、`host/served/realsession.py`（`open` 時檢查 pending） | `rezero()`：`begin("rezero", plan)` → `m.origin` → 驗證 → `commit`；任何失敗都 `m.origin(old_k_of)` 再 `abort` | **先查證**：讀 `host/served/realmachine.py` 的 `origin` 和韌體的 ORIGIN 語意（`tests/test_g474c_origin.py`），確認 ORIGIN 揮發、回滾的 ORIGIN 一定可行。查不到就改成「失敗時進 `pending`，`cal.reconcile` 之前拒絕 enable」 | `tests/test_rezero.py` 加 `test_failed_rezero_rolls_back_origin`、`test_pending_marker_blocks_enable`（emu） | 在 emu 上注入失敗：G474 的 k_of 回到原值，或者 `power enable` 被拒且 code 是 `cal_pending` | git revert；若殘留 `pending` 段，`cal.reconcile` 會清掉 |
| **P0.4** sign-off 閘 | `host/cal/calib.py`（`require_signed`）、`host/cal/calstore.py`（`signoff_record`）、`ident/calfile.py`（拿掉 `_measured` 的 pop，`:172-179`）、`ident/step_homing.py`（confirmed 寫進候選紀錄） | `require_signed(doc)`：新格式要求 signoff 雜湊和 `(legmap, sign, turns)` 相符，且 `leg_map.confirmed`；舊扁平檔要求 `meta.signed_off is True`，並回傳 `legacy=True` | legmap 一變，sign-off 立刻失效；zero 或 current 變了不影響 | `tests/test_calib.py` 加 `test_unconfirmed_legmap_refused_on_real`、`test_legmap_change_voids_signoff`、`test_legacy_signed_flat_file_still_opens`（用 felix 那份檔的形狀當 fixture） | felix 現行檔的形狀仍能開 `real:`；未確認的 legmap 被拒 | git revert |
| **P0.5** trim 一律存檔 | `host/legs/ops.py`（`apply_trim`、`apply_current`、`fold_zero`） | 寫入都走 store；超過 `MAX_ZERO` 的 trim 存進 `trim_pending{zero_deg, at}` 段；`fold_zero` 成功後清掉；刪掉 `zero-unbounded.json` | 記憶體裡的狀態和檔案永遠一致 | `tests/test_legs_pure.py` 加 `test_trim_beyond_max_zero_persisted_pending`、`test_apply_current_keeps_sections` | daemon 重啟後，pending trim 仍在 | git revert |
| **P0.6** 常數和戳記 | `host/cal/calib.py`（`TURN`、`meta.rig_sha`／`crank_mm` 檢查）、`host/cal/rezero.py:29`、`host/emu/rig.py:26`、`host/cal/boardhome.py:43` | 改成 import `TURN`；`calib.check_rig(doc, rig, hardware)`：戳記和 `cad/hardware.json:2` 的 `crank_len` 不一致就丟 `CalibrationError`；**沒有戳記的舊檔只發警告** | — | `tests/test_calib.py` 加 `test_turn_single_source`、`test_crank_stamp_mismatch_refused` | grep 只剩一處定義 `TURN = ` | git revert |
| **P0.7** felix 歷史匯入（腳本，在 felix 跑） | 新增 `tools/calimport.py` | 把 `~/tmp/sp2/calibration.pre-*.json`、`calibrations/*.json` 依 mtime 匯入成 `calibration.history` 的 rev 0..n（只讀原檔，寫進新的 state dir） | 不動原檔 | `tests/test_calimport.py`：`test_import_preserves_bytes_and_order` | 匯入份數等於原檔份數，sha256 逐一相符 | 刪掉新的 history 目錄即可 |

> P0 的部署：P0 修的是**預防性**問題（felix 現行檔是扁平的），不需要緊急熱修 z-wt。但規定：**P0 部署到 felix 之前，不准在 felix 跑 `ident.bringup --real`。**

### P1 一個擁有者加一張動詞表

| 步驟 | 檔案 | 函式／類別 | 行為 | 測試 | 驗收 | 回滾 |
|---|---|---|---|---|---|---|
| **P1.1** powerrules | 新增 `host/safety/powerrules.py`；改 `host/served/realsession.py`（`power`、`_release_guard`、`release_retry`、`open`）、`host/commands.py:69-72`；改 `bench/recover.py:37`、`bench/hang_hunt.py:41,80` | `Verdict`、`verdict()`、`can_all()`、`TABLE`；`Session.view()` 取得守衛要的輸入 | 照 ADR-10。新增：runner 已死時拒絕 enable（`host_dead`）；`release_retry(force=False)`；現況：`Session.open` 的 try（`realsession.py:71-75`）只在失敗時關 log，`cls(...)`（`:78`）在 try 之外，丟例外時 machine、emulator 不會被關；改為 `cls()` 也受保護，並關掉 machine、emulator 和 log（`realsession.py:71-78`）。sim 的 power 也經 `verdict`，sim 的讀數守衛用模擬讀數 | 新增 `tests/test_powerrules.py`（表格驅動，涵蓋 T3 R1–R9、R28 每一列，並對 sim、emu 各跑一次）；`tests/test_realsession_safety.py` 加 `test_enable_refused_after_runner_died`、`test_release_retry_default_is_guarded`、`test_open_failure_closes_machine` | 同一組輸入，sim 和 emu 的 verdict code 一致（kind 特有的 code 除外）；所有既有的 `test_real_*safety*` 維持綠燈 | git revert |
| **P1.2** 動詞表 | 新增 `host/verbs.py`（≤300 行）；改 `host/policy.py`（推導）、`host/served/realcmd.py`、`host/commands.py`、`host/link/wiremsg.py:22`（ACTIONS 由 verbs 匯入） | `Verb` dataclass；`VERBS`；`policy_for(kind)`；`dispatch_table(kind)` | `POLICY`／`REAL_POLICY`／`KINDS`／`TAKEN` 都由 `VERBS` 推導，`refusal()` 介面不變 | 新增 `tests/test_verbs.py`：`test_derived_policy_equals_previous_except_listed`（列出刻意的差異：`stopScript` 在 real 上變成 free、`claim` 加入 sim）、`test_kinds_two_way`（擴充 `tests/test_gate_kinds.py`：表內每個動詞都分派得到，每個分派得到的 kind 都在表內） | 推導出的集合，扣掉清單上的刻意差異後，與舊集合相等 | git revert |
| **P1.3** 統一租約 | `host/served/realcmd.py`（`leads`）、`host/commands.py`（`claim`）、`host/client.py`（拆成 `host/client/{__init__,cli,api}.py`） | `leads()`：free，或者 `holder in (None, page)`；sim 收到 `claim` 回 `"claimed"`；`Client.power("stop")` 不先 claim；新增 `--leg`、`--timeout`、`stop-script` 子命令；`_params` 遇到格式錯誤要捕捉；續約週期讀 hello 的 `leaseRenewS` | 第一個被收下的指令取得租約；另一頁 5 秒內仍被拒（hwc `lease.refuses`） | `tests/test_real_live.py` 加 `test_first_command_takes_free_lease`、`test_stopscript_free_on_real`；`tests/test_real_client.py` 加 `test_power_stop_does_not_claim`、`test_claim_on_sim` | emu 上：頁面沒先 claim 就 `power enable` 會被收下；第二頁在 5 秒內被拒，訊息指名第一頁 | git revert |
| **P1.4** mode 詞彙統一 | `host/modereg.py`（加 `needs`）、新增 `host/safety/modegate.py`、改 `host/served/realframe.py`、`host/served/realsession.py`、`host/trial.py`、`host/report.py`；`tests/test_real_live.py:45` | `readiness(live, mode)`；P1 階段真機只有 idle、move、script 是 `ready`，其他 mode 的 `missing` 為 `["real: P5"]` | session 的 label 統一用 `idle`，刪掉 `hold`；sim 的 move、script 不必先切 mode | `tests/test_real_live.py` 改成以 modereg 為準；新增 `tests/test_readiness.py` | grep `^MODES =` 在 host 底下只剩 `modereg.py`、`launch.py`（另一個概念，改名 `LAUNCH_MODES`）、`host/legs/safety.py`（改名 `RUN_SHAPES`） | git revert |
| **P1.5** hello 和 frame 加 key | `host/hostframe.py`（`machine_hello`）、`host/served/realframe.py`、`host/report.py` | hello 新增 `kind`、`machineInfo{spec,rig,build,calibration{sha,rev,path,legacy}}`、`verbs`、`leaseRenewS`；frame 新增 `power_can`、`lease{holder,ttl}`（sim 也輸出 `driver`）。**`machine` 維持字串，不改型別** | **先查證**：hw-console 的 hello schema 是否接受消費端自加的 key（`realframe` 已經傳了 `scripts`、`build`，推定可以；用 `hw-console/tests/test_schemas.py` 確認） | `tests/test_real_live.py:80-90` 的 key 對照表加上新 key；`tests/test_page_contract.py` | `wire.check(hello, frame, robot) == []` | git revert |
| **P1.6** playground 能操作真機 | 新增 `web/control/lease.js`、`web/control/modebar.js`（把 `main.js` 的 mode 列建構搬出去，`main.js` 降到 ≤280 行）、`web/control/machinepill.js`；改 `status.js`（`gateFrom` 加 `lead`、`caps`）、`power.js`（刪 CAN，改讀 `power_can`；Release 改成兩段式按鈕，3 秒內按第二次）、`bar.js`、`refusals.js`（ROUTE 加 `claim`、`ranges`） | lease.js：顯示租約晶片（你／無人／#N），提供「Take control」（送 `claim`）和「交出」；持有租約且分頁可見（`document.visibilityState`）時，依 `leaseRenewS` 續約；分頁隱藏就停止續約 | 所有卡片的鎖都由同一個 gate 決定；不可用的 mode 顯示 missing 原因；真機上不送 `ranges` | 新增 `tests/control_lease.test.mjs`、`control_modebar.test.mjs`、`control_power.test.mjs`；Python 新增 `tests/test_playground_emu.py`：用 `tests/realws.py` 模擬頁面，依序 claim→enable→move dry→move→stopScript→stop | emu 上整條流程成功；頁面標題和徽章顯示 `EMU`；分頁隱藏 5 秒後，agent 可以取得租約 | git revert |
| **P1.7** crank-level rig | 新增 `host/crankrig/{__init__,engine,verbs,limits,run}.py`（從 `host/legs/{engine,ops,safety,run}.py` 搬，每個 ≤300 行）；改 `host/machsel.py`（加 `--rig`，env `SP2_RIG`）、`host/served/reallive.py`（拆出 `host/served/realrig.py` 處理 rig 切換）、`host/verbs.py`（`legs.*`）；新增 `web/control/bench/{legs,ztool,gauge}.js`（gauge 從 `web/zmove/gauge.js` 搬） | `LegsRig.start/pause/resume/move/trim/zero/current`；legs 的 power 一律走 `Session.power` 和 `powerrules`（`rig=crank-level` 時只跳過 tilt）；frame 新增 `legs` 區塊 | ctl move 不再蓋掉 ramp（run 或 ramp 進行中拒絕）；指令走 hub 佇列，不會有逾時後殘留的問題；trim 存檔走 calstore；錄製先沿用 `host/legs/record.py`（P4.3 再搬家） | 新增 `tests/test_crankrig_emu.py`（以 `tests/test_legs_emu.py` 為底，改成透過 `host.client` 驅動）：`test_roundtrip_via_client`、`test_move_refused_during_run`、`test_release_guard_skips_tilt_only`、`test_trim_persists_via_store`；`tests/test_legs_pure.py` 維持綠燈 | emu 上：舊 legs 測試的每一個情境，都有新的、經 hub 的對應測試通過；legs run 的 tape header 跟舊的逐欄相容（`test_unknown_header_and_end_keys_are_ignored` 維持綠燈） | git revert（舊 daemon 在 P1.8 之前都還在） |
| **P1.8** 刪門 | 刪 `host/legs/{daemon,page,ops}.py`、`host/legs/looptime.py`（若沒有其他 importer）、`host/realconsole.py`、`realsession.serve`／`main`、`machsel.run_real`、`web/zmove.html`、`web/zmove/*`；改 `tests/test_real_move.py:50-56`、`tests/test_legs_signals.py`、`tests/test_real_no_sim_imports.py`（模組清單把 `host.legs.daemon` 換成 `host.crankrig`、`host.served.realsession`、`host.served.reallive`） | — | — | 被刪程式的測試搬到新路徑或刪掉；`tests/test_real_no_sim_imports.py` 涵蓋的模組增加 | `rg "host.legs.daemon\|zmove\|realconsole\|run_real"` 在 repo 內（`docs/` 除外，`docs/` 在 P4.6 處理）沒有結果 | git revert（還原檔案） |
| **P1.9** 序列埠擁有者看得見 | `host/link/linkio.py`、新增 `host/owner.py`；`bench/jog.py` | `owner.claim(label)` 寫 `~/sp2-state/run/serial.owner`（pid、label、since、sha），`release()` 清掉；`linkio` 遇到 EBUSY 時讀它，訊息寫「被 <label> pid <n> 持有（自 <time>）」；bench.jog 啟動前檢查 | — | 新增 `tests/test_owner.py`：`test_busy_error_names_owner`、`test_stale_pidfile_ignored`、`test_bench_refuses_when_owned` | 兩個行程搶同一個 pty 時，後者的錯誤訊息包含前者的 label | git revert |
| **P1.10** felix 切換（使用者在場） | `~/sp2-state/env/<svc>.env`（`SP2_MACHINE=real:sn:<USB serial>`、`SP2_RIG=crank-level`）；`deploy/install.sh real` | — | 1. 使用者確認驅動器關閉（legs 頁的 Release，或先把機器放到安全位置）。2. agent 在 felix 唯讀確認 state（`curl :8740/api/status`）。3. **使用者**（或經使用者在對話中明確同意後由 agent）停掉 pid 18708。4. 把 `calibration.current.json` **複製**成 `~/sp2-state/calibration.json`，並核對 sha。5. `deploy/install.sh real`。6. `host.client --hub real hello`：kind 是 real，power 是 off，rig 是 crank-level，`calibration.legacy` 為 true。7. 使用者在 playground 按 Enable、做一次 trim、Release。 | — | 第 6、7 步都成功；`lsof /dev/cu.usbmodem11301` 只看到 `com.stewart2.real` 的行程；`serial.owner` 正確 | `launchctl bootout com.stewart2.real`，再用 `lg start` 起回舊 daemon（舊檔案到 P4.5 之前都保留） |

### P2 影子孿生

| 步驟 | 檔案 | 函式／類別 | 行為 | 測試 | 驗收 | 回滾 |
|---|---|---|---|---|---|---|
| **P2.1** 第一層：設定點疊圖（不改主機） | `web/control/ghost.js`（`makeGhost(app, {token, opacity, name})`）；新增 `web/control/compare/{window,bars}.js`；`web/control/plan.js` 的 PLAN 和 `win/phone.js` 的 GROUPS 加 `compare`（並把 GROUPS 改成從 PLAN 推導，刪掉重複的清單） | — | 在真機和 emu 上，以第二種顏色畫出 `host.setpoint`，跟量測到的 `host.pose`／`joints` 疊在一起；顯示每條腿的誤差條 | 新增 `tests/control_compare.test.mjs`、`control_ghost_opts.test.mjs`；`tests/control_plan_groups.test.mjs`（PLAN 和 GROUPS 一致） | emu 上 Compare 視窗有數字；target ghost 的外觀不變（預設參數相同） | git revert |
| **P2.2** tap | `host/link/linkcore.py`（`listen(fn)`，在 `_write`／`_on` 呼叫，約 6 行）；新增 `host/shadow/tape.py`（ring，不用 numpy）；改 `host/served/realrun.py`（刪 `sent_log`）、`host/served/realrecord.py`（改從 tape 取） | `Tape.listener`、`Tape.since(t)` | 不阻塞；滿了就丟並計數 | 新增 `tests/test_twin_tape.py`：`test_tape_matches_linklog_replay`（同一段 emu，tape 和 `linklog.replay` 解碼出的結果相同）、`test_full_ring_drops_and_counts` | 既有的 `tests/test_real_scripts.py` record 測試維持綠燈 | git revert |
| **P2.3** 抽出組裝函式 | 新增 `host/assemble.py`（`build_machine(...)`）；改 `host/live.py`（`_assemble` 改呼叫它，`live.py` 降到 ≤290 行）、`ident/sim.py:98-120` | `build_machine(p, *, rpm_max, link, zero, seed)` | `rpm_max` 沒有預設值，呼叫者必須傳 | `tests/test_live_parity.py` 必須**位元相同**；新增 `tests/test_assemble.py`：`test_rpm_max_required` | `test_live_parity` 通過；用 `space.wallab` 比對軌跡雜湊沒變 | git revert |
| **P2.4** 影子子行程 | 新增 `host/shadow/shadow.py`、`host/shadow/metrics.py`；改 `host/served/reallive.py`（spawn 子行程、合併最新訊息，超過 0.5 s 視為過期） | `Shadow.start(spec, calib)`、`TapeHost(rate, tick, frame)`、`metrics.window_residual(...)` | 子行程用 spawn、QoS background、nice；預設每 2 s 重新錨定；`state` 依序為 `off|warming|tracking|drift|lost` | 新增 `tests/test_twin_emu.py`：`test_null_residual_floor`（emu 的 MuJoCo plant 對影子）、`test_crude_plant_exceeds_threshold`、`test_fault_injection_drift_or_lost`（`fault <leg> trip`、`frozen_f5`、`mute`）；`tests/test_real_no_sim_imports.py` 確認 hub 的 import 鏈仍不含 mujoco | 量到 null floor 並寫入 `docs/simulation.md`；門檻設成 floor 的 3 倍；開影子後 emu 的 realrun lateness p99 增加 ≤10%（用 `SP2_LOCAL=1 sh tools/rtf.sh` 在 felix 量） | git revert；`SP2_SHADOW=0` 可以在執行期關掉 |
| **P2.5** 畫出影子 | `web/control/compare/twin.js`、`machinepill.js`（影子狀態） | — | 影子畫成半透明的第二台機器（第二種顏色 token）；Compare 視窗顯示 rms、max、每條腿的殘差和錨點時間 | `tests/control_twin.test.mjs` | emu 上：注入 fault 後，晶片在 1 秒內變成 `drift` | git revert |
| **P2.6** tick 保護 | `host/served/realrun.py`、`host/shadow/shadow.py` | `realrun` 的 jitter 超過門檻時暫停影子（`SIGSTOP`，或停止送 tape） | — | `tests/test_twin_emu.py::test_shadow_pauses_on_tick_lateness` | — | git revert |
| **P2.7** 離線重播 | 新增 `host/shadow/replay.py`（CLI）；`host/legs/gap.py` 改成 `twin.metrics` 上的一層 view | `uv run python -m host.twin.replay <tape|raw-log>` 寫出 `extra.twin` | — | `tests/test_twin_replay.py`（用 `tests/fixtures/legs_realrun.jsonl.gz`） | `gap` 的輸出跟現有表格逐欄相同 | git revert |

### P3 校準與視覺

| 步驟 | 檔案 | 函式／類別 | 行為 | 測試 | 驗收 | 回滾 |
|---|---|---|---|---|---|---|
| **P3.1** camd 唯一化和監督 | `vision/camd.py`（217 行）拆成 `vision/camd.py` 加 `vision/camd_http.py`；改用 `UsbSource`；加 `/stream`；改讀 hub 的 `/ws` 狀態（用 `host.client` 的唯讀 API）；路徑和埠取自 `host/paths` | `Camd.run()`、`Camd.health()` | 擷取錯誤時：`/status` 回 `camera: dead`，行程 `exit(3)`；`rec` 加鎖；`seconds` 必須在 0 到 600 之間的有限值；`ok:false` 回 4xx 或 5xx | 新增 `tests/test_camd.py`（用假 Source）：`test_grab_failure_reports_dead_and_exits`、`test_record_seconds_bounded`、`test_http_status_codes`、`test_reads_state_from_hub_not_ctl` | 在 felix：`com.stewart2.camd` 起來後，camsrv 停掉，`/stream` 可以看到畫面（使用者目視確認） | `launchctl bootout com.stewart2.camd`，改用 `camd.command` |
| **P3.2** RemoteSource（先做研究） | 新增 `vision/remote.py`；改 `host/livestate.py`（`--camera camd:<url>`，並修 `:42-46` 的 IndexError） | `RemoteSource(url)` 實作 `Source` 介面 | **先查證**：讀 `vision/sensor.py`、`vision/source.py`，依 latency 段的預算決定傳影格（HTTP MJPEG）還是傳偵測結果（球心像素加擷取時間戳，走 ws 或 UDS）。預設傾向傳偵測結果，因為 1280×960 × 120 fps 的影格頻寬太大 | `tests/test_remote_source.py`（本地假 camd）：`test_frames_in_order_with_capture_stamp`、`test_dead_camd_raises_handled` | 端到端延遲的中位數和 p99 寫進 `docs/hardware/camera.md`，並跟 `latency` 段比較 | git revert |
| **P3.3** 視覺結果寫進 store | `host/cal/boardcal.py`（242 行）、`host/cal/boardhome.py`（加 `--rig`，`:113-130`）、`vision/target.py`（marker 預設改 0.75×square） | `boardcal lens` 寫 `lens` 段（rms，rms ≤0.3 px 標 good，否則 warn）；`boardcal selfcal` 寫 `board` 段（10 個參數、sd、rms、target 規格、`zero_proposal`、`rig_sha`）；刪 `zero_commands`、`th_q`；stills 為空時要處理 | 不再輸出 `boardcal.json`、`zero.json` | `tests/test_ident_boardcal.py` 改成檢查 store 段落；新增 `test_target_marker_single_source` | grep `0.75 \*` 只剩 `vision/target.py` 一處 | git revert |
| **P3.4** 校準動詞 | 新增 `host/calverbs.py`；改 `host/verbs.py`；新增 `host/client/cal.py`；新增 `web/control/calibrate/{panel,history,apply}.js` | `cal.status|next|plan|history|diff`（觀察類）；`calrun.zero.apply(source, legs, rev)`、`calrun.trim`、`calrun.current`、`calrun.signoff`、`calrun.restore`、`calrun.step.run`（需要租約）；`calrun.step.run` 送 felix lane，回報進度 | `calrun.zero.apply` 直接用 `boardhome.legs` 的 crank 弧度真值呼叫 `rezero.rezero`；規則：機器在 off 或 stopped，靜止檢查、1° 容差、skip 修正要第二張一致的照片且是整齒；有 `LIMIT`、`TRUST_PX` 兩道閘 | 新增 `tests/test_calverbs_emu.py`：`test_status_reports_rev_and_signoff`、`test_zero_apply_requires_stopped`、`test_signoff_via_client_and_gui_same_path`、`test_restore_is_new_rev` | 每個 GUI 按鈕都有對應的 `host.client cal …`（`test_verbs_gui_cli_parity`） | git revert |
| **P3.5** skip 監視只留一套規則 | 新增 `host/cal/skipmonitor.py`；改 `host/cal/skipwatch.py`（刪 `lg()`、刪 `--apply` 單張照片路徑；target 從 baseline 讀，`Baseline` 要存 target）、`ident/skiplanding.py`（改成 hub 的 opt-in 監視：動詞 `cal.skipwatch on|off`，跑在 RealLive 的 off-tick 執行緒；修正一律經 `calrun.zero.apply`） | `judge(stills, baseline) -> Decision`（整齒，加上第二張照片一致） | 單張照片永遠不會觸發寫入 | `tests/test_ident_skipwatch.py` 加 `test_single_still_never_applies`、`test_non_whole_tooth_refused` | felix 上沒有獨立的 skiplanding 行程 | git revert；skiplanding 舊行程可以臨時起回來 |
| **P3.6** 主機端的 Applied | 新增 `host/applied.py`（由 `ident/apply.py` 搬來，`ident` 改成 re-export）；改 `host/served/realsession.py`（`open` 時載入一次）、`ident/latency.py:29-54`（`track` 套用 zero 和 trim） | `Applied.camera(cam)`、`.lag()`、`.ball(b)`、`.placeholders()` | 只套用 status 為 done 的步驟；level 粗值不能當 zero（`apply.py:27` 的 PLACEHOLDERS 修正） | `tests/test_applied.py`：`test_only_done_steps_applied`、`test_coarse_level_not_used_for_zero`；`tests/test_real_no_sim_imports.py` 加入 `host.applied` | 讀到 `Applied` 的 importer 出現在 `host/` 底下 | git revert |
| **P3.7** 視覺跟動作的時間協調 | `vision/camd.py`、`host/cal/boardrun.py`（URL 編碼名稱；runlog 寫在錄製檔旁邊；端點取自 paths；改用 `host.client legs move`，不再直接 POST 到 :8740） | — | — | `tests/test_ident_board.py` 改寫 | grep `8740` 在 repo 內沒有結果 | git revert |

### P4 錄製、部署、文件、刪孤兒

| 步驟 | 檔案 | 函式／類別 | 行為 | 測試 | 驗收 | 回滾 |
|---|---|---|---|---|---|---|
| **P4.1** 路徑和端點 | 新增 `host/paths.py`、`deploy/endpoints.json`；改 `vision/camd.py:42-44`、`host/cal/boardrun.py:31`、`host/cal/skipwatch.py:51`、`lab:15`、`tools/pgperf.mjs:5`、`tools/where.sh:11`、`tools/felix-lib.sh:5-6`、`README.md:24` | `state_dir()`（`SP2_STATE_DIR`；沒有設就用 `design/out`）、`calibration_path()`（`SP2_CALIBRATION` 優先）、`tapes_dir()`、`board_dir()`、`logs_dir()`、`endpoint(name)` | shell 用 `jq`、node 用 `JSON.parse` 讀同一份 JSON | 新增 `tests/test_paths.py`：`test_endpoints_single_source`（grep 結果中 `100.118.39.104` 只出現在 `deploy/endpoints.json` 和 docs） | grep 檢查通過 | git revert |
| **P4.2** 部署工具 | 新增 `deploy/{deploy-felix.sh,install.sh,sp2-host.sh,backup.sh,newsyslog.conf}`、`deploy/launchd/com.stewart2.{sim,real,camd,backup}.plist.in`、`deploy/camd-app/`（bundle 的配方）；改 `host/server.py`（`--check`、`GET /api/deploy`）、`host/machsel.py`（讀 `SP2_MACHINE`、`SP2_RIG`） | 照 ADR-09 | 部署閘：real hub 不是 `off` 就 exit 2；`--force` 只能由人加 | 新增 `tests/test_deploy_gate.py`（用假的 hello 測 shell 邏輯）；`tests/test_server_check.py`：`test_check_loads_without_serial` | 先只部署 sim：`com.stewart2.sim` 跑 main；`/api/deploy` 回的 sha 是 main；`deploy.log` 有紀錄；舊的 `com.stewart2.twin` 已 bootout | 用 `deploy-felix.sh <prev>`；plist 則 `install.sh --uninstall` |
| **P4.3** tape | `host/legs/record.py` 搬到 `host/tapes/tape.py`（舊路徑留 re-export 一個版本）；新增 `host/tapes/tapestat.py`（併入 `runstat`，修 `record.py:148` 漏掉最後一個樣本、`:138`／`:144` 用的 tick 集合不一致）、`host/tapes/tape_export.py`；改 `host/served/realrecord.py`（同時寫 tape 和衍生檔；`provenance()`；刪掉 `meta.hz`／`rate` 的重複；`unique()` 跟建構子對齊）、`host/legs/replay.py`→`host/crankrig/replay.py`（標籤用實際送出位元組的雜湊，另加 `replay_of`）、`host/tapes/runlog.py`（`Run.from_tape`）、`web/replay/main.js` 加新檔 `web/replay/kinds.js`、`?vs=` | — | 分析程式讀 `dropped`，非零就標 `lossy` | 新增 `tests/test_tape.py`：`test_v0_files_read_as_tape0`、`test_header_provenance_single_builder`；`tests/test_tape_export.py`；`tests/test_ident_from_tape.py`；`tests/replay_kinds.test.mjs`：`unknown kind falls back` | 用 felix 的 163 份 tape 抽樣 10 份（在 felix 用 `tools/run.sh`）：`Run.from_tape` 全部成功，`tape_export` 產出的文件通過 `hwc run` 檢查 | git revert |
| **P4.4** 資料遷移（在 felix） | 新增 `tools/sp2migrate.py` | 把 `~/tmp/sp2/{runs,board}` **複製**到 `~/sp2-state/{tapes,board}`，產生 `MANIFEST.sha256`；校準檔照 P0.7 | 原檔不動 | `tests/test_sp2migrate.py`：`test_copy_verify_counts_and_hashes` | 份數相同（runs 266 筆），雜湊全部相符 | 刪掉 `~/sp2-state` 的副本即可 |
| **P4.5** 刪孤兒 | 照 §7 | — | felix 上的刪除，在使用者確認後執行（§10） | `tests/test_repo_rules.py` 加 `test_no_orphan_entrypoints`（`docs/entrypoints.md` 列出的每個入口都存在；repo 裡每個 `if __name__ == "__main__"` 的入口都列在 entrypoints 或 `tools/`） | `rg` 檢查全部通過 | git revert；felix 上的檔案在使用者確認前不刪 |
| **P4.6** 文件 | `docs/entrypoints.md`（重寫）、`CLAUDE.md`（曲柄改 108.6 並註明出處 `cad/hardware.json`；刪「twin 現在停著」；部署改指向腳本；寫上 state dir；closure 159）、`docs/architecture.md`（`ExitTimeOut`、`hwc.serve.gate`、8 個 mode）、`docs/bringup.md`（`current_ma`、歷史、sign-off 規則、board pipeline）、`docs/workflow.md`（部署和回滾）、新增 `docs/deploy.md` | — | 只寫規則和指標，不寫流水帳 | — | 文件裡提到的路徑都存在（`test_no_orphan_entrypoints` 涵蓋） | git revert |
| **P4.7** bench 衛生 | `lab:15`、`bench/jog_http.py`（Origin 和 Content-Type）、`bench/jog.py:234-238`、`bench/{suite,tune,multi_tune,limits}.py`（`try/finally`；`limits.py:72` 處理空的 `bus_states()`）、`bench/motor.html`（400 改成 500 Hz） | — | — | `tests/test_bench_jog_http.py`：`test_foreign_origin_refused`；`tests/test_bench_stop_all.py`：`test_one_failing_drive_does_not_stop_braking_others` | — | git revert |

### P5 真機上的模式

| 步驟 | 檔案 | 函式／類別 | 行為 | 測試 | 驗收 | 回滾 |
|---|---|---|---|---|---|---|
| **P5.1** ModeContext | 新增 `host/modectx.py`（`from_live`、`from_real`、`tilt_cap`）；改 `host/automodes.py`（`build(ctx, mode, home)`）、`host/returner.py`、`host/rallylive.py`（glide lambda 只留一份）、`host/served/realsession.py`（刪 `_balance`） | — | sim 的行為位元相同 | `tests/test_live_parity.py`；新增 `tests/test_modectx.py` | sim 的軌跡雜湊不變 | git revert |
| **P5.2** tick 上的感測器 | `host/served/realrun.py`（可選的 `sensor`；`update()` 出錯就退回 Hold 加一個 refusal 事件，不呼叫 `_die`）；新增 `host/served/realsensor.py` | — | 時鐘對到 link clock（**先查證**：sim 用 `plant.t`，見 `livestate.py:33`） | `tests/test_real_camera_fault_holds.py` | emu 上，相機故障時機器停在 Hold，session 仍然活著 | git revert |
| **P5.3** 梯度和就緒 | 新增 `host/safety/ladder.py`（從 `realscripts.max_scale` 抽出，scripts 和 modes 共用）；改 `host/safety/modegate.py`（依 `needs` 和 `Applied.placeholders()` 判斷） | S1：Balance level-only（不放球），`needs={}`；S2：Balance 加球（bring-up 用的 tier，tilt cap 降低）；S3：Catch；S4：Return；S5：Rally（只限 tennis） | 升一階的條件是上一階有一次以 `done` 結束的錄製 | 新增 `tests/test_real_modes_emu.py`（假 Source）：`test_s1_balance_emu`、`test_catch_refused_until_s2_done`、`test_missing_lists_steps` | emu 上 S1–S3 可以走完；實機每一階都由使用者執行（§10 U8） | git revert；或在 `env/<svc>.env` 設 `SP2_MAX_STAGE` 降階 |
| **P5.4** 規劃器行程 | `host/server.py:129-131`（真機上，只要有任何 ball mode 是 ready，就啟動 `offwire.prestart`） | — | — | `tests/test_real_server.py` 加 `test_planner_started_when_ball_mode_ready` | — | git revert |

---

## 10. 真正屬於使用者的決定

> 技術選型、範圍、抽象層級都已在本章定案。下面只列使用者的品味、不可逆的實體風險，或在別的專案、硬體上的行動。

| # | 決定 | 為什麼只能由使用者決定 | 本章的預設或建議 |
|---|---|---|---|
| U1 | **切換擁有者的時間窗**（停掉 felix pid 18708 的 legs daemon，換成 `com.stewart2.real`） | 機器在實體上的狀態要有人看著；agent 不碰實機 | 驅動器關閉，人在機器旁；回滾路徑見 P1.10 |
| U2 | **人和 agent 搶控制權時誰優先**：GUI 能不能立刻搶走 agent 的租約（不等 5 秒） | 產品手感和安全取捨 | **已定（2026-11-28）：能，兩段確認**（P1.3b `Lease.hand`）；Stop 永遠人人可用；GUI 分頁隱藏時停止續約 |
| U3 | **強制釋放（`force` release）** 能不能讓 agent 使用 | 釋放之後平台會掉到限位上（`realsession.py:14-15`），是「手要放在平台上」的動作 | **已定（2026-11-28）：只有人類頁面能用**（勾「手在板上」＋兩段確認）；`host.client` 送 force 一律拒絕；簽核同樣僅限使用者本人 |
| U4 | **從 Shapr3D 重匯 108.6 mm 曲柄的 STEP**（鐵律 7：STEP 只能由使用者匯） | STEP 只能由使用者產生 | 在那之前 `cad/hardware.json:2` 是曲柄長度的唯一真相；文件改成 108.6 |
| U5 | **腿的對應、方向和 sign 的實體量測**：felix 的檔案寫著「sign NOT measured」 | 實體量測（CLAUDE.md「待使用者決定」的既有項目） | P0.4 的 sign-off 閘會要求這一步完成 |
| U6 | **相機的 TCC 授權**：在 felix 點一次允許；選 app bundle 或 Terminal 登入項目 | 權限提示不是 agent 能核准的 | 先試 app bundle，失敗就退回登入項目 |
| U7 | **playground 的版面方向**（屬於講不清楚、但看到就認得的標準）：A 停靠式工作台、B 工作區切換（Operate／Bench／Calibrate／Compare）、C 左右並排的雙機畫面 | 視覺和操作的品味 | 建議 B，C 只放在 Compare 工作區裡；P1.6 前先做 2–3 張草圖給使用者挑 |
| U8 | **真機模式要升到 S2–S5 嗎**：要用多少 tilt cap、何時開始 | 不可逆的硬體風險（掉球、撞擊），而且梯度的起點沒有量測證據 | 每一階由使用者執行，並以錄製檔為證 |
| U9 | **felix 上舊資料的永久刪除**：`~/tmp/sp2/{data(613), run100*.json, ...}`，以及遷移後的原始 runs | 不可恢復 | 先封存到冷藏碟，核對無誤後才問 |
| U10 | **`com.butler.stewart`（1.0）的 plist 和約 150 MB log** | 屬於另一個專案（1.0） | 先保留 |
| U11 | **「真機和模擬對照」的呈現方式**：疊合 ghost、殘差圖表，或兩者都要 | 視覺品味 | 預設兩者都要（P2.1 和 P2.5）；P2.5 前給 2 種方向的草圖 |

---

## 11. 尚未查證的事項（每項都設了閘）

| # | 事項 | 影響 | 閘（在哪一步前先查） |
|---|---|---|---|
| Q1 | G474 的 ORIGIN 是否揮發；回滾的 ORIGIN 是否一定可行 | P0.3 的設計 | P0.3 動工前：讀 `host/served/realmachine.py` 的 `origin`、`tests/test_g474c_origin.py`、韌體的 origin 處理 |
| Q2 | MCU 重置後，若 drive 仍是 ON、狀態卻是 booting，CONFIG 會不會被送出去（主機端只看 state label：`linksup.py:108-112`；韌體的 drive 檢查要 `cal_valid`：`fw_config.c:57-64`） | 安全缺口 | P1.1：在 emu 補一個重現測試；確定是缺口就在 `powerrules` 加 `booting_with_drive_on`，並回報使用者 |
| Q3 | hello schema 是否接受消費端自加的 key | P1.5 | P1.5：用 `hw-console/tests/test_schemas.py` 和 hw-console 的 schema 確認 |
| Q4 | crank-level 下停掉和恢復平台 runner 的狀態轉移是否乾淨（`engine.py:35` 的作法） | P1.7 | P1.7：先寫 `test_rig_switch_requires_restart`，再實作 |
| Q5 | `vision.source` 能不能從 camd 取資料；兩個行程能否同時開同一台相機（macOS CoreMediaIO） | P3.2、P3.1 | P3.1、P3.2 的前置研究 |
| Q6 | ball camera 和 board camera 是否是同一個實體裝置 | P5 | P3.1：向使用者確認（屬於實體事實），或讀 `docs/hardware/camera.md` |
| Q7 | 影子每一步的 CPU 成本，以及它對 felix 上 tick lateness 的影響 | P2.4 | P2.4 的驗收本身就是量測 |
| Q8 | `Calib.zero` 和 `SimMachine.set_zero` 的符號、單位是否一致 | P2.4 | P2.4：寫 `test_zero_sign_matches` |
| Q9 | `com.stewart2.twin` 上次結束狀態為 1 的原因 | P4.2 | P4.2：唯讀查看 `~/Library/Logs/stewart2-twin.err.log` |
| Q10 | `host.served.realsession` 和 `host.served.reallive` 的 import 鏈是否不含 mujoco | P1.8 | P1.8 把它們加進 `test_real_no_sim_imports` 就會揭曉；含的話改成 lazy import |
| Q11 | VisionSensor 該對到哪個時鐘（link clock 還是 plant 時間） | P5.2 | P5.2 前 |
| Q12 | `tests/test_real_live.py:45` 目前是否失敗（只讀過碼） | P1.4 | P1.4 本來就會改它 |
