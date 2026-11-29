# 00 — Stewart 2.0 統一執行計劃書：從這裡開始讀

> 範圍：Stewart Platform 2.0 整機（sim／emu／real）從「好幾套各自長出來的程式」收斂成**一套系統、兩種介面**。
> 基準：oscar `main` = `3ba6e417`；felix 唯讀查證（`felix ps`、`ls`、`git`）。本資料夾是**唯讀階段的產物**：沒有改任何程式、沒有跑測試或建置、沒有動 git 與 felix 上的任何東西。
> 本檔是索引、優先序與整合裁決。各章的細節（每一步改哪個檔、哪一行、測什麼、怎麼回退）在 01–13。

---

## 1. 這份計劃是什麼

使用者的六個目標（本計劃的驗收對象）：

1. **agent 能完整操作機器**（第一優先）：上電、運動、模式、校準、錄製、診斷，全部用文字指令（`host.client`）。
2. **使用者用同一套系統、不同介面完整操作**：GUI 是 `web/control.html`（playground）。兩者底下是同一張動詞表、同一個擁有者行程、同一套規則。
3. **playground 是最重要、要長期維護的頁面**；其他頁面是暫時的測試頁。
4. **sim 與 real 對應**：可以純模擬；連上真機時有清楚的「已連上真機」狀態，並把真機與模擬並排比較（影子孿生）。
5. **校準是重點**，包括已經做得不錯的視覺校準，要正確整合。
6. **沒有孤兒程式、沒有重複實作、沒有「這裡定義一次、那裡又略有不同地定義一次」**。

本計劃由 11 份主題分析交叉比對寫成（01–11），再經一輪整合找出 31 個缺口並修正（本檔 §5、12、13）。每個事實都附 `路徑:行` 或 felix 唯讀指令。

## 2. 一頁白話圖

**現在（`3ba6e417` 與 felix 的實況）**

```
 felix ── 序列埠 G474 ── host.legs.daemon :8740（第二擁有者，手動啟動，舊 build）
       │                   ├─ lg（shell 工具）、legs 頁、zmove 頁、realconsole
       │                   └─ camd / boardrun / skipwatch / skiplanding 直接打 :8740 或讀 ctl/status.txt
       ├─ host.server :8730（playground，只有 sim，舊 build 56a18328）
       ├─ vision.camd :8751 + camsrv :8750（兩個相機程式，Terminal 手動開）
       └─ 校準檔：~/tmp/sp2/calibration.current.json（7 鍵，多處各自寫）
 oscar ── host.client（只會對 8710 說話，CLI 手寫，和頁面的按鈕各定義一次）
 規則：Python 有一份、頁面 JS 又各有一份（CAN 表、modes 清單、real 旗標）
```

**之後**

```
 felix
  ├─ com.stewart2.real  host.server --machine real:sn:<USB serial> :8731   ← 唯一擁有 G474（serial.owner 點名）
  │     ├─ 動詞表 VERBS（12 章）→ 租約、守衛（powerrules）、agentArm
  │     ├─ 影子子行程：重播真機實際送出的位元組 → 殘差、ghost（frame.shadow）
  │     ├─ /api/camera/* proxy ──► com.stewart2.camd（唯一相機擁有者，camera.owner，loopback）
  │     └─ calstore：~/sp2-state/calibration.json（唯一寫入者、版本、歷史、簽核）
  ├─ com.stewart2.sim   host.server :8730（同一份程式、同一張動詞表、同一套規則）
  └─ ~/deploy/{sim,real,camd} → sp2-<sha12>（repo 管理的部署；兩個 hub 的 sha 並列在 pill）

 agent:  uv run python -m host.client --hub real <由動詞表自動產生的子命令>
 使用者: playground（每個按鈕 data-verb="type.action"，與 CLI 是同一列）
 兩者看到同一份 hello.readiness、同一個 frame、同一個 machine pill：REAL · connected／no device／EMU／SIM
```

一句話：**一個擁有者行程 × 一張動詞表 × 一個校準寫入者 × 一個相機擁有者 × 一種錄製格式**；GUI 與 CLI 只是同一張表的兩種外觀。

## 3. 優先序與閱讀順序

**兩章說法不同時，依此優先序裁決**（00-R1）：

1. 本檔 §5 的整合裁決（`00-R*`）。
2. [`12-verb-catalog.md`](12-verb-catalog.md)：動詞、參數、CLI、HTTP 路由的唯一目錄。
3. 各執行章 03–08 的步驟卡（已就地套用勘誤，章首有「整合勘誤」方塊），以及 [`13-addenda-new-steps.md`](13-addenda-new-steps.md) 的增補卡。
4. 10 §7 的衝突裁決（`10-C*`）。
5. 09（測試策略）、11（檔案處置）。
6. 02（目標架構；**§9 步驟表已 superseded**）。
7. 01（現況快照，只當證據）。

**建議閱讀順序**：00 → 02 §0–§6（為什麼這樣設計）→ 12（那一層長什麼樣）→ 依你要做的 phase 讀 03–08 → 13 → 09（怎麼驗）→ 10（風險、切換 runbook、待你決定）→ 11（每個檔案的去向）。01 只在要查現況證據時讀。

## 4. ID 命名空間對照

**跨章引用一律加檔案前綴**（00-R26）：`10-C2`、`11-C7`、`09-V4`、`04-D13`。沒有前綴的 ID 只在本章內有效。

| ID | 意義 | 定義在 | 注意 |
|---|---|---|---|
| `P<phase>.<n>[a-d]` | 步驟＝一個 commit | 03 §8（P0）、04 §8（P1）、05 §9（P2）、06 §8（P3）、07 §9（P4）、08 §6（P5）、13 §A（增補） | **02 §9 的 P 編號作廢**（例：02 的 P3.1＝camd，06 的 P3.1＝純函式；02 的 P5.4＝planner，08 的 P5.4＝就緒） |
| `00-R<n>` | 整合裁決 | 本檔 §5 | 最高優先 |
| `10-C<n>`、`11-C<n>` | 衝突裁決 | 10 §7、11 §4 | 兩個不同的命名空間（10-C1＝rig，11-C1＝tapestat）；**11-C4 已刪**；09 B4 的副本已刪 |
| `10-X<n>` | 10 自己的步驟卡 | 10 §10 | 10-X1＝09-V1、10-X2＝09-V2＝P5.0、10-X3＝09-V3 |
| `09-V<n>` | 09 的步驟卡（V-1…V-4） | 09 §A、§D | 09-V4 只在 09 |
| `V<n>`（事實） | 各章「已驗證事實」 | 04 §14、09 §0、10 §1 | 各章各自編號，引用加前綴 |
| `D<n>`、`DV<n>` | 各章的設計決定／與設計稿的差異 | 02 §1、04 §5–§12、08 §3、09 §D | 各章各自編號 |
| `E<n>` | 刪除／合併的**檢視** | 11 §5 | **不是獨立 commit**，commit 歸屬寫在各項（例：E4 是 P1.8 的一部分） |
| `U<n>`、`U-P2-*`、`U-P3-*` | 使用者決定 | **10 §11（唯一彙整）** | 新增 U15（單／雙網址）、U16（sim 與 real 版本差） |
| `10-R<n>`、`06-R<n>`… | 風險 | 10 §2、各章風險節 | 不要和 `00-R` 混 |
| `H1`–`H6`、`H-P0-*`、`H-P2`、`H-P3-*`、`H-S1`–`H-S5` | 實機閘（使用者在場） | 04 §9、§16、03 §14、05 §17、06 §17、08 §12；總表 10 §3 | 01 的 `H-6` 是「未驗證事項」，不是閘 |
| `S1`–`S5` | 真機模式的階梯 | 08 §5 | stamp-day 項改叫 `SD1`–`SD8`（13 §C） |
| `EA-*`、`FD-*` | emu 驗收套件、擬真度檢查 | 09 §A4、§A5 | — |
| `M0`–`M6` | 里程碑 | 本檔 §7 | — |
| `Q<n>`、`T<n>`、`F<n>` | 未查證問題、主題分析、07 的事實 | 02 §11、01、07 §6 | — |

## 5. 整合裁決（00-R1 … 00-R31）

每條：裁決 → 落點（已改好的地方）。這些都是有客觀最優解的技術取捨，已替你決定；理由寫在「為什麼」。

| # | 裁決 | 落點 | 為什麼 |
|---|---|---|---|
| 00-R1 | 優先序如 §3；02 §9 superseded；02 §5 真相表依 10-C3／10-C6 更新 | 02 §5、§9 | 照 02 §9 動工會做出已被推翻的編號、檔名與 frame 鍵 |
| 00-R2 | `cal.*` schema 只以 10-C2 為準：`calrun.zero.apply{source:"manual"\|"board"\|"skip",legs,truth_deg?,expect_rev,keep_fraction?}`、`calrun.trim{leg,deg}`、`calrun.current{ma:[6]}`；P1.7 只建 `source:"manual"`；**`calrun.zero.apply` 是唯一呼叫 `host/rezero.py` 的入口**；11-C4 刪除；無別名 | 12 §3.5、04 §7.4／§7.6／P1.7、06 §6.3、11 §4 | 零點是不可逆的寫入，兩個動詞都能改零點是最糟的「略有不同」 |
| 00-R3 | 就緒文件從 P1.4 起就是 08 §4.3 的頂層 `hello.readiness`（`{type:'readiness'}` 廣播、`readiness.get` 重送）；`hello.modes` 只帶詞彙；`needs` 只用 08 的 code 表；`{type:"record"}` 刪除，錄製走 `script`／`mode` 的 `record` 欄位 | 04 P1.4／P1.5／P1.6、08 §4.3、P5.5 | 格式只定義一次；照舊 04 做，P5 要拆掉重做 |
| 00-R4 | **唯一的完整動詞目錄是 12**；05–08 只描述處理器行為；刪除所有「P1.2 未落地就直接改 `host/policy.py`」的退路（P2.4c、P3.5、P5.5 硬依賴 P1.2）；校準拆成 `cal`（觀察、免租約、不 drives）與 `calrun`（寫入／驅動、要租約、drives），由 `test_type_level_flags_are_uniform` 守 | 12、04 §7.4、05 §3、06 §6.3、08 §0.3 | 目標 2 的「同一層」就是這張表；散在四章就無法驗證對等 |
| 00-R5 | CLI 由目錄的 `cli` 字串與 `args` schema **自動產生**（`host/client/cli.py` 是唯一的 argparse）；不寫 `host/client/cal.py`、`modes.py`，刪通用 `send`；每個 `missing[].hint` 必須能被 parser 解析；`ladder` 是 ws 觀察動詞 `ladder.status`（client 不讀檔） | 12 §5–§6、04 P1.3、06 P3.5、08 P5.5 | agent 照主機提示打字若失敗，第一優先目標直接受損 |
| 00-R6 | agent 介面補齊：HTTP 路由進目錄（12 §4）；新增 `camera status`、`camera snap -o F.jpg`、`runs ls\|get`、`deploy`、`geom …`、`place`、`fw log [--trc]`；parity 測試涵蓋路由 | 12 §3.6、§4；13 §A4 | GUI 看得到、agent 卻拿不到的東西不能存在 |
| 00-R7 | playground 每個可操作控制項加 `data-verb="type.action"`，元素 id＝目錄的 `widget`；`tests/control_verbs.test.mjs` 掃 DOM，含負向案例 | 04 P1.6、12 §6 | 沒有掛鉤，GUI 那一半的對等測試寫不出來 |
| 00-R8 | `--hub` 預設 `dev`（127.0.0.1:8710，與現行相同），**永遠不預設 real**；連上 real 而沒有字面 `--hub real` 時租約動詞在 client 端拒絕；輸出先印 `[REAL <device> rig=… sha=…]` | 12 §5、04 P1.3 | 少打一個旗標就驅動真機，正是 ADR-01 拒絕方案 D 的那類人因錯誤 |
| 00-R9 | `/api/simulate` 只在 sim 掛（`host/server.py:114` 現在對 real 也掛，`host/simulate.py:75` 在行程內建 MuJoCo）；`/api/place` 留行程內（約 0.1 ms）但量 lateness；`inspect` 已在 worker | 13 §A2（P1.5b）、12 §4 | 唯一沒設閘、又可能讓真機在 Enable 時因 GIL 被搶而 fault 的 CPU 來源 |
| 00-R10 | `/api/camera/stream` 只轉 camd `/stream?fps=10&w=640`，最多 2 個客戶端；P3.10 驗收：兩分頁看串流時 tick p99 增加 ≤ 10 %，否則退成 `/snap` 輪詢 | 06 P3.2b、P3.10 | 串流與 800 Hz tick 在同一行程，不能拿真機安全換畫面 |
| 00-R11 | 相機擁有者檔 `~/sp2-state/run/camera.owner`；camd 活著時 `usb:` 開啟一律拒絕並點名；`vision/snap`、`vision/latency` 標 lab；延遲從 camd tap 量 | 13 §A9（P3.2c）、06 P3.3／P3.10、11 §2.O | 「每個資源一個擁有者」不能只停在文件上 |
| 00-R12 | 序列埠的所有第二開啟者都先 `owner.read()`：`bench/fwlog.py`、bridge 類 bench 工具、`vision/latency.py`；`ident/live.py` 的 `record_can` 刪除，改 `calrun.record{step:"can"}` | 13 §A3、04 P1.9 | 否則切換後變成無法解釋的 EBUSY，或成為第二擁有者 |
| 00-R13 | bring-up 12 步都經 hub 錄製：`calrun.record{step}` → `sp2.tape/1` → `Run.from_tape` → `ident/step_*.py`；**P4.3b、P4.3d 移到 P3.5 之前、進關鍵路徑**；`--analyse` 不存在，用 `--real` | 13 §B（P3.5c）、07 P4.3b、06、08 P5.8 | 校準是使用者強調的重點；沒有這條路，S1–S5 永遠到不了 |
| 00-R14 | 影子與 sim hub 可選 `calibrated` plant（`Applied.plant()`，`ident/apply.py:125-127`）；hello `calibratedSim`；floor 依 plant 版本分記；`ident.validate --real` 定為離線擬真度閘，經 `calrun.step.run{step:"validate"}` | 13 §A8（P2.10）、11 §2.O | 只對標稱模型量殘差，會把模型誤差誤當 drift（記憶 virtual-machine-fidelity） |
| 00-R15 | 每服務一條 symlink 的代價：pill 並列兩個 hub 的 sha，不同就警告；影子記兩邊 sha；部署閘預設拒絕 real 比 sim 新；容許幅度＝**U16** | 07 §13 第 6 項、13 §A7 | 版本不同時兩邊不是同一系統 |
| 00-R16 | `agentArm`：只能由 GUI（同源 `Origin`＋`role:"gui"`＋二段確認＋可見分頁）武裝 ≤ 30 min；kind=real 時 agent 的租約動詞未武裝即拒（`agent_not_armed`）；`power stop`、`stopScript`、觀察類永遠免；武裝事件進 tape | 13 §A5（P1.11）、12、10 U12 | 安全閘應在系統裡，不在 prompt 裡；也讓第一優先目標在使用者授權下安全成立 |
| 00-R17 | host 致命錯誤：先 stop 驅動器、廣播 `fatal`、`exit(75)` 交 launchd 重啟（開機一律煞車）；沒有裝置不是 fatal；plist 一律 `KeepAlive{SuccessfulExit=false}`，`ThrottleInterval` real 30、sim／camd 10 | 13 §A6（P1.12）、07 P4.2b | 使用者與 agent 都不該需要 ssh 跑 launchctl 才能恢復 |
| 00-R18 | machine pill 顯示連線生命週期（`REAL · connected`／`link down (why)`／`no device`／`EMU`／`SIM`）與另一個 hub 的連結；裝置以 USB 序號解析（`SP2_MACHINE=real:sn:<SN>`）；單／雙網址＝**U15** | 13 §A7（P1.13）、04 P1.6 | 目標 4 要求清楚的「已連上真機」狀態；`/dev/cu.*` 依 USB 埠位置而變 |
| 00-R19 | P1.8 **停用而非移植** 8740 消費者：刪 camd `legs_status`、刪 boardrun／skipwatch／skiplanding 的網路路徑，入口 `SystemExit("disabled until P3.6 (U14)")`；E4 的前置改為 P1.7＋10-C5 | 04 P1.8、11 E4 | 否則 P1.8 永遠過不了自己的 `:8740` grep 驗收，且與 E4 互鎖 |
| 00-R20 | `web/control/main.js`（300 行）只有一次預拆：P1.0（M0，只搬、行為不變）；P2.1、P1.6 都依賴它；05 的另一套抽法作廢 | 13 §A1、05 §3 | 兩種拆法會在熱檔互撞，`tests/test_repo_rules.py:41-51` 會擋 |
| 00-R21 | 環境與部署名稱的唯一規格是 07 §8：`~/sp2-state/env/<svc>.env`；變數 `SP2_MACHINE`（唯一，`machsel.server_cli` 只讀它）、`SP2_RIG`、`SP2_SHADOW`、`SP2_ALLOW`、`SP2_STATE_DIR`；不設 `SP2_CALIBRATION`（只留作測試覆寫，`host/calib.py:142`）；指令 `deploy-felix.sh <svc> <sha\|main>`、`install.sh <svc>` | 02 ADR-09、04 P1.10、07 §8.1 | 切換日在使用者在場、時間有限的窗口照錯名稱操作代價最高 |
| 00-R22 | rig 名稱定為 `crank-level`（照實命名）：線路值、`SP2_RIG`、套件 `host/crankrig/`、常數 `CRANK`、測試 `test_crankrig_emu.py` | 全資料夾（已替換） | rig 名是線路值、env 值和套件名，之後再改就是第二次搬遷 |
| 00-R23 | 去除命名重載：`verbs.kinds()`→`message_types()`；`host/readiness.py`→`host/modegate.py`（避開既有 `host/ready.py`）；`ready` 動詞→`readiness.get`；`legsrig/limits.py`→`crankrig/crankmap.py`（避開 `host/limits.py`、`space/limits.py`）；錄製統計只叫 `tapestat` | 全資料夾（已替換） | 同一個詞多種意思就會誤用（目標 6） |
| 00-R24 | D6 精確寫法：`MODULES` 清單內的模組 import 當下不得載入 mujoco／coal，執行期可 lazy；影子放子行程的理由只有 GIL 與 CPU | 02 D6、10 §11 | 依錯的理由會把該 lazy 的寫成頂層，或把不該加的模組加進 `MODULES` |
| 00-R25 | 進入點註冊表涵蓋全部 189 個 `__main__`（不是 70）：角色、是否碰硬體、`owner_check`；作為 `deploy/entrypoints.json` 初值 | 11 §2.O | `test_no_orphan_entrypoints` 才能上線 |
| 00-R26 | ID 一律加檔案前綴；09 只留測試策略（§A、§D），風險與時程指向 10 與本檔；10 §6 移到 09 §A；E 系列是 P 步驟的檢視 | 09、10、11 | 計劃本身不能「這裡定義一次、那裡略有不同」 |
| 00-R27 | 刪 `ext` need；外部三相機是未來工作，上硬體的閘寫在 08 §4.3 | 04 P1.4、08 §4.3 | 沒有生產者的 need 讓 Return／Rally 的就緒判斷變成未定義 |
| 00-R28 | P4.2c 不 `git worktree move ~/deploy/sp2-live`（`.venv` 的絕對 shebang 會失效）；新 sha 另開 worktree，`sp2-live` 原地保留到 sim 穩定 7 天 | 07 P4.2c、09、10 §9、11 §2.L | 回滾路徑必須真的可行 |
| 00-R29 | P1.5 **禁止重錄**黃金 hash：新 key 只加進 `FRAME_ADDED`／`HELLO_ADDED`（`tests/test_wire_golden.py:14-20` 在雜湊前就剝掉），兩份 golden 必須不變 | 04 P1.5 | 重錄會遮蔽回歸，而且 Linux golden 沒有機器可跑 |
| 00-R30 | stamp-day 待辦只有一份清單（13 §C，SD1–SD8），有觸發條件、擁有者與驗收雜湊；P4.2e 收割 felix stamp-day lane 的 108.6 mm assets（必須在 `felix-gc` 之前） | 13 §C、§A11；07 §8.6 | P1.10 的硬前置原本沒有交付路徑；沒有擁有者的 stamp-day 項會永久擱置 |
| 00-R31 | 補齊回退與驗收：P2.9 回退＝`shadow off`→`SP2_SHADOW=0` kickstart→revert；P5.8 驗收＝真機 tape 匯出的 hold npz 讓 `step_level` 判 done 且與 sim 差在容差內；P3.11 有四項數值閘 | 05 P2.9、08 P5.8、06 P3.11 | 每一步都要有測試、驗收與回滾 |

## 6. 章節索引

| 檔 | 一句話 |
|---|---|
| [`00-README.md`](00-README.md) | 本檔：是什麼、白話圖、優先序、ID 對照、整合裁決、順序、完成定義、用法 |
| [`01-inventory.md`](01-inventory.md) | 現況快照：行程、序列埠、頁面、CLI、指令面、紀錄格式、校準產物、相機、重複與孤兒、bug 清單 |
| [`02-architecture.md`](02-architecture.md) | 目標架構：設計原則、拓撲、元件職責、單一真相表、ADR-01…11（§9 已 superseded） |
| [`03-p0-calibration-integrity.md`](03-p0-calibration-integrity.md) | P0：`calstore` 唯一寫入者、歷史快照、rezero journal、簽核閘、trim 存檔、TURN 單一來源、felix 匯入 |
| [`04-p1-one-owner-one-verb-table.md`](04-p1-one-owner-one-verb-table.md) | P1：powerrules、動詞表、租約與 client 套件、就緒、hello／frame 新鍵、playground、crank-level rig、刪第二擁有者、serial.owner、felix 切換 |
| [`05-p2-shadow-twin.md`](05-p2-shadow-twin.md) | P2：wire tap、影子子行程、編碼器空間殘差、ghost 與 Compare 視窗、tick 遲到閘、離線重播 |
| [`06-p3-calibration-and-vision.md`](06-p3-calibration-and-vision.md) | P3：camd 成受監督服務、RemoteSensor、視覺擬合寫 store、校準動詞、板錄製、skip 監視、Calibrate 工作區、`host/applied.py` |
| [`07-p4-records-deploy-docs.md`](07-p4-records-deploy-docs.md) | P4：`host/paths.py`＋`endpoints.json`、部署工具與 launchd 範本、`sp2.tape/1`、回放、資料遷移、刪孤兒、文件重寫 |
| [`08-p5-modes-on-real.md`](08-p5-modes-on-real.md) | P5：一個模式建構器、真機感測器、就緒／階梯／trial、真機 S1–S5、bring-up hold 餵校準 |
| [`09-testing-and-verification.md`](09-testing-and-verification.md) | 測試策略：驗證分層、合併閘、各 phase 測試、emu 驗收套件、擬真度、重構不變、審查 agent |
| [`10-risks-safety-decisions.md`](10-risks-safety-decisions.md) | 風險表、硬體安全閘、felix 切換 runbook、各階段回滾、衝突裁決 10-C*、待使用者決定 U* |
| [`11-file-disposition.md`](11-file-disposition.md) | 每個檔案的去向（keep／change／delete／move）、重複定義的唯一來源、進入點註冊表（§2.O） |
| [`12-verb-catalog.md`](12-verb-catalog.md) | **唯一的動詞與 HTTP 路由目錄**：kinds、rigs、租約、旗標、參數、widget、CLI、擁有步驟、守門測試 |
| [`13-addenda-new-steps.md`](13-addenda-new-steps.md) | 增補步驟卡（P1.0、P1.5b、P1.9b、P1.11–13、P2.10、P3.2c、P3.5c、P4.2e）、bring-up 錄製對照、stamp-day 待辦 |

## 7. 執行順序與平行 lanes

沒有工期資料，所以依相依關係排序。每條 lane 在自己的 worktree（從 `origin/main` 切），合併到 main 串行；熱檔同一時間只有一個擁有者（下表）。

| 里程碑 | 內容（→ 表示串行，∥ 表示平行） | 出口閘 |
|---|---|---|
| **M0 前置**（全部平行） | 10-X1 `tests/test_single_source.py` ∥ P5.0 `simhash --mode` ∥ P4.1a `host/paths.py`＋`endpoints.json`（camd loopback）∥ P4.3a hw-console 原子寫入＋升 pin ∥ P4.7 bench 衛生 ∥ **P1.0 `main.js` 預拆 → P2.1** | lint、test:changed 綠；記下四個基準 digest |
| **M1 校準** | P0.1 → P0.2 → P0.4 → P0.5 → P0.6 → P0.3；P0.7 在 felix `--dry` | 09 EA-P0 |
| **M2 擁有者與部署** | **Lane A**：P1.1 → P1.2 → P1.3 → P1.4 → P1.5 → P1.5b → P1.6 → P1.7（需 M1）→ P1.8 → P1.9 → P1.9b → P1.11 → P1.12 → P1.13 ∥ **Lane C**：P4.1b → P4.1c → P4.2a → P4.2b → P4.2c → P4.2d → **P4.2e（stamp-day lane 一綠就收割）** ∥ **Lane R**：P4.3b →（等 Lane D 的 P2.2）→ P4.3d | EA-P1、EA-RC；sim 服務 main ≥ 24 h |
| **M3 切換**（agent 執行，2026-11-29 使用者改定） | P1.10，依 10 §4 runbook（H1–H5）；需 Lane A、Lane C、收割好的 108.6 assets、U1、U13 | 穩定 7 天 |
| **M4 影子與視覺** | **Lane D**：P2.2 → P2.3 → P2.4a → P2.4b → P2.4c → P2.6 → P2.5 → P2.7 →（P3.9 後）P2.10 → H-P2／P2.9 ∥ **Lane E**：P3.1 → P3.2a → P3.2b → P3.2c → P3.3 → P3.4 → P3.9 → P3.5a → P3.5b → **P3.5c(a–c)**（需 Lane R）→ P3.6 → P3.7 → P3.8 → P3.10（使用者在場） | EA-P2、EA-P3；H-P2、H-P3-* |
| **M5 記錄** | P4.3c → P4.3e → P4.3f → P4.4（M3＋7 天後）→ P4.5（註冊表上線）→ P4.6 | EA-P4；`test_no_orphan_entrypoints` 綠 |
| **M6 模式** | **Lane F 提早（sim 半邊，從 M0 起）**：P5.1 sim ∥ P5.3 ∥ P5.6a。之後 P5.2 → P5.4 → P5.5 → P5.6b → P3.5c(d) → H-S1 → H-S2 → P5.7 → H-S3…S5 → P5.8 → P5.9 → P3.11（受閘） | 各階 EA-P5-Sk；`KNOWN = {}` |
| **stamp day**（使用者宣布時） | 13 §C 的 SD1–SD8 | `closure-guard --stamp-day`、四個 digest 的變化逐項有理由 |

**熱檔擁有順序**（10 §8.3，已更新）：`web/control/main.js` P1.0 → P2.1 → P1.6 → P2.5；`host/reallive.py` P1.3 → P1.7（一次拆成 `realrig`／`realstops`／`realdrive`，10-C9）→ P1.11 → P2.4c → P3.7 → P5.2／P5.4；`host/realcmd.py` P1.2 → P1.3 → P1.4 → P1.7 → P1.9b → P1.11 → P2.4c → P3.5 → P5.5；`host/verbtable.py` P1.2 建立，之後各步只追加列；`host/server.py` P1.3 → P1.5b → P1.12 → P3.2b；`host/realrecord.py` P1.8（import 瘦身，10-C10）→ P2.2 → P4.3d → P5.5（11-C12）。

**關鍵路徑**：M0 → P0.1／P0.2／P0.4 → P1.1…P1.13 ∥ P4.2a…P4.2e → [U1、U13] → P1.10 → P4.3b／P4.3d → P3.4、P3.9、P3.5a–c、P3.6、P3.10 → P5.2、P5.4、P5.5 → H-S1。Lane D 與 Lane F 不在關鍵路徑上，應在 M3 之前把純邏輯與 emu 部分合併完，讓切換之後只剩硬體閘。

## 8. 怎麼用這份計劃

1. **每一步＝一個 commit，commit 後立刻 `git push`**（記憶 push-every-commit）。步驟卡標了 a／b 的是多個 commit。
2. **合併閘**（每個 commit，鐵律 8）：`npm run lint`（ruff、tsc、basedpyright）＋ `npm run test:changed`（自動送 felix）＋ `uv run python tools/closure-guard.py` 必須 `0 in it` ＋ `tests/test_repo_rules.py`（300 行）；新 pytest 檔要 import 它測的模組；不跑全套 `npm test`、不跑 `ruff format`。
3. **重運算只在 felix**：emu 整合測試與任何 > 10 s 的工作一律 `sh tools/run.sh [-m GB] <n> <指令>`（背景）；oscar 只跑幾秒內結束的檢查。
4. **行為不變的改寫**另附雜湊證據（`vision.simhash --mode …`、軌跡雜湊、`space.wallab`）。
5. **emu 先行**：每個碰真機路徑的步驟先在 `--machine emu` 驗收（09 §A4 的 EA-*），實機閘（H*）由使用者在場執行；agent 不上電、不點 TCC、不碰序列埠。
6. **實作者**：每條 lane 一個全新 session（Sonnet 或 Haiku，記憶 model-tiering），brief 必帶：本檔 §3 優先序、該步驟卡、12 的相關列、合併閘、「動工前先查最佳實踐」的組織規則。共用 checkout 時用 `git commit --only -- <paths>`。
7. **審查**：每步合併後背景派 review agent（`phased`），問題往前修、不回滾、不阻塞。
8. **偏離**：實作中發現與步驟卡不符的事，記進該章「與設計稿的差異」並在回報寫 Deviations；**不得**在別章另寫一份定義——要改定義就改 12 或本檔 §5，同一個 commit。

## 9. 整體完成定義（全部成立才算完成）

| # | 目標 | 可量測的終點 |
|---|---|---|
| 1 | 一個擁有者 | felix `lsof /dev/cu.usbmodem*` 只列 `com.stewart2.real`；`serial.owner`、`camera.owner` 各點名一個 launchd 服務；`git grep -nE "legs\.daemon\|zmove\|realconsole\|run_real\|:8740\|ctl/status.txt\|camsrv" -- ':!docs'` 為空 |
| 2 | 一張動詞表、兩種介面 | `tests/test_verbs.py`、`test_verbs_parity.py`、`control_verbs.test.mjs` 綠：每列有 CLI 或 `cli_why`、有 widget 者 DOM 恰有 `data-verb`、每條 HTTP 路由都在目錄、每個 hint 可解析；`add_parser(` 只在 `host/client/cli.py` |
| 3 | agent 完整操作 | emu 上只用 `host.client` 跑完：claim → power enable → move → run script → mode balance（trial）→ `cal record` 一個步驟 → `cal step` → `fw log` → `camera snap` → `runs get` → power stop／release；agentArm 未武裝時真機租約動詞被拒（`agent_not_armed`） |
| 4 | playground 完整操作 | 同一序列在 playground 點得到（`tests/fixtures/playground_msgs.json` 的每則訊息都由 `data-verb` 元素產生）；`main.js` ≤ 280 行；其他頁面只剩 agent 頁與回放頁 |
| 5 | sim ↔ real 對應 | pill 顯示 `REAL · connected`／`no device`／`EMU`／`SIM` 與兩個 hub 的 sha；H-P2 通過（影子 tracking ≥ 90 % 窗口、rms ≤ floor 門檻）；`ident.validate --real` 每項在 `TOL` 內；`calibratedSim` 可開 |
| 6 | 校準整合 | `~/sp2-state/calibration.json` 只經 `calstore` 寫（`git grep` 寫檔點只剩 `host/calstore.py`）；12 個 bring-up 步驟都有 `calrun.record` 路徑並在 emu 判 `done`；`calrun.zero.apply` 是唯一 rezero 入口；視覺擬合（lens、board）進 store 且 `cal status` 顯示 |
| 7 | 沒有孤兒、沒有重複 | `test_no_orphan_entrypoints`（189 個入口全登錄）綠；`tests/test_single_source.py` 的 `KNOWN = {}`；11 §3 每個概念只剩一個擁有者 |
| 8 | 安全 | 10 §3 的每道閘都有測試或使用者在場紀錄；`/api/simulate` 不在 real hub；fatal → exit 75 → launchd 重啟後煞車 |

## 10. 回報三件套（本輪整合）

**成果**：見 §5 的 31 條裁決與 12、13 兩個新章；03–11 章首都有「整合勘誤」方塊並已就地修正（schema、檔名、ID、退路、驗收、回退）。

**Deviations（偏離任務提示之處）**
- 任務提示寫「70 個 `__main__` 入口、36 個沒有處置」；實測 `git grep -l '__name__ == "__main__"' -- '*.py' ':!tests'` 是 **189** 個（設計稿只數了 host／bench／ident／vision），11 §2.O 全部登錄。
- 任務提示提議獨立變數 `SP2_DEVICE_SERIAL`；為了守住「`machsel.server_cli` 只讀一個變數」（00-R21），改成 `SP2_MACHINE=real:sn:<SN>` 的 spec 形式。
- 任務提示對 host 死掉給了「exit(75)」或「新增 `hub.restart` 動詞」兩案；採 exit(75)，只留一種機制。
- stamp-day 待辦原想編 S1–S8，與 08 的階梯 S1–S5 撞名，改叫 SD1–SD8。
- 09 §B、§C 與 10 §6 的重複內容直接刪除改為指標（不是加註），以免兩份版本再分歧。

**已替你決定（每項一句理由）**
- `cal`／`calrun` 兩個 type：hwc 的 `drives` 以 type 為鍵，觀察類與驅動類不可能共用一個 type。
- CLI 一律掛在 `cal` 群組下：使用者與 agent 只記一個字，type 拆分是內部的事。
- `--hub` 預設 `dev`：維持現行行為，又保證不會預設 real。
- `agentArm` 以同源 `Origin`＋`role` 判 GUI：瀏覽器必帶 `Origin`，是不靠 prompt 的最小可行閘；威脅模型寫明只防誤用。
- `/api/place` 留在行程內：0.1 ms 的成本不值得一個子行程，但要量 lateness 才定案。
- 不搬 `~/deploy/sp2-live`：搬了回滾就壞。
- `crank-level` 為 rig 名：照實命名，且現在改最便宜。
- 刪 `ext` need：沒有硬體與擁有者的 need 是未定義行為。

**真正屬於你的決定**：彙整在 10 §11（U1–U16、U-P2-*、U-P3-*），本輪新增 **U15**（單網址加切換器，或兩個網址互連；建議兩個網址）與 **U16**（sim 與 real 版本可差多少；建議 real 只能落後、不能超前）。U12 的答案不變，但現在由 `agentArm` 在系統內強制。

## 11. 基準漂移（計劃寫完後 main 前進了）

計劃以 `3ba6e417` 為基準；寫作期間另一個 session 推了兩個 commit，動工 P1 前要先吸收：
- `e197d335`：`host/legs/recover.py`，新增 legs 的 `recover` 動詞（supply 斷電後的 fault 自救階梯：reboot 無角度的腿 → release；驅動持扭矩時拒絕）。**P1 把 legs daemon 收進 host.server 時，`recover` 要成為 12 目錄的一列**（`power.recover`，lease＋off 前置、kinds real／emu、按鈕與 CLI 同列），不得留在 `lg` 專屬。
- `f0dc8ad8`：`host/linkwatch.py`＋HEALTH 帶 reset cause／uptime，fault 時凍結現場（health 時序、`g474_boot`、`fault_snapshot`、raw segment 以 hard link 釘住）。**屬 P4 錄製／診斷層**：P4.3 的 tape 與 13 的 `fw log` 觀察動詞要讀它，不另做第二份 fault 記錄。
- 兩者都在 link／legs 層，與本計劃各步不衝突；P1.0 動工時先 `git log 3ba6e417..origin/main` 重核一次所有 `路徑:行` 引用。

## 12. 已定的使用者決定（決定紀錄，依日期）

| 日期 | ID | 決定 | 落點 |
|---|---|---|---|
| 2026-11-28 | U1 | P0 與 P1.1–P1.9 在 sim／emu 全做完、emu 驗收綠燈後，agent 通知使用者約 1–2 小時時段做 P1.10；之前 felix 真機與 pid 18708 一律不動 | 10 §11、H1 |
| 2026-11-28 | U2 | GUI 可立即搶走正在續租的 agent 租約，兩段確認；只收 `role: "gui"`；Stop 不受影響 | 04 P1.3b（hw-console `Lease.hand` 必做）、12 `claim.take` |
| 2026-11-28 | U3 | force release 與校準簽核都只由使用者本人：force 只從 GUI（勾「手在板上」＋兩段確認），agent 送回 `force_human_only`、CLI 無 `--force`；簽核只走 GUI，P0 的 `calcli signoff` 以互動式 TTY＋手打 rev 為閘 | 04 §7、12 `gui_only` 欄、03 §12、10 §11 |
| 2026-11-28 | U4–U16、U-P2-1/2、U-P3-1/3/4/5 | **全部照 10 §11 的建議定案**：U4 延後（以 `cad/hardware.json` 為準）；U5 在 S3 前實量；U6 先試 app bundle；U7 工作區切換、U11 疊合 ghost＋殘差數字、U-P3-1 runbook 導軌（實作前仍給 2–3 張草圖挑）；U8 採 08 §4、從 S1 起、每次升階由使用者在聊天說；U9 冷藏碟封存＋sha 核對、7 天後刪；U10 刪；U12 不可以（agentArm 強制）；U13 現場看；U14 接受空窗；U15 兩個網址互連；U16 real 只能落後 sim；U-P2-1 等平板；U-P2-2 預設開；U-P3-3 做；U-P3-4 關；U-P3-5 使用者自己按 | 10 §11 |
| 2026-11-28 | 機構安全事實（使用者保證） | **任何姿態 release 都能靠摩擦 hold 住、不會坍塌、會自己恢復**：felix 的「drives on、link lost、stopped」不需人到場；P1.1 `powerrules` 的 release 守衛以此為輸入重新評估；master 2026-11-29 於 θ80 實測 hold 後，`not_at_pose0` 已刪（DV5 撤銷） | 04 P1.1、10 R06 |
| 2026-11-28 | 自主權（使用者） | 可恢復的決定 agent 全權決定、自動執行、先做後報（附理由）；不再問這類問題；felix 已給足操作權限，需要新權限一次申請完 | 全計劃 |
| 2026-11-28 | 轉圈連續性韌體 | agent 決定：獨立審查通過即合 main（只程式碼）；燒錄與 q_ref 協定版**合併成一次**，在 P1.10 前、release 後執行（一次 MCU reset，而不是兩次） | 03 P0.8、13 SD9 |
| 2026-11-29 | U1／U13／H1–H5 改定（使用者） | **P1.10 實機切換不需使用者在場，agent 可自行執行**（「機構本身非常穩定」）：取代 U1 的「通知使用者約時段」與「之前 felix 真機不動」——前置（P0 與 Lane A P1.1–P1.13 進 main、emu 驗收綠、108.6 assets 收割、Lane C sim 部署）一齊即由 agent 依 10 §4 runbook 執行 H1–H5（含停 pid 18708 舊 daemon、換 `com.stewart2.real`、燒錄轉圈連續性＋R38＋q_ref 韌體）；U13 的 rig 由 agent 依證據／相機判定並記錄；回滾路徑照 P1.10。不變：U3（force release 與校準簽核仍只由使用者本人）；上電期間 felix 不跑重運算 lane job | 04 P1.10、§16；10 §4、§11 |
| 2026-11-28 | CONFIG 帶 q_ref | P0 後、P1.10 前做（turn-continuity session 執行），切換時就用新韌體；host 連續性檢查（P0.8）降為驗證 | 03 P0.8 後續 spike |

## 13. 進度與偏離帳（每完成一步回來更新；最後更新 2026-11-29 02:08）

**狀態**（✓ 在 main；◐ 在分支等閘；… 進行中；⏸ 等前置）
| 里程碑 | 狀態 |
|---|---|
| M0 | ✓ 10-X1、P4.1a、P4.7、P1.0、P2.1；◐ P4.3a、P5.0、P5.1、P5.6a、P5.3a/b（`claude/busy-fermat-62f02b`，等 simhash 證據 ⇐ assets） |
| M1 | ◐ P0.1、P0.2、P0.4、P0.5、P0.6（`worktree-unify-u1-u3`，P0.6＝50f5c9dc，步驟閘依 X14）、P0.3、P0.7 ✓；04:4x P0 branch rebase 到 origin/main（4 處衝突：test_real_no_sim_imports 模組聯集、bringup.md／hostcalib 取 main 的 13 §A3 `can` 加 P0.4 sign-off、linksup 兩條件並存；lint／closure 綠，339d3ba7，純測試 168/168）；**P0.8 ✓ 2a79f13d**（`host/lastpose.py` Keeper：housekeeping 寫入看連續樣本、停機補寫、開機 seed 在 await_ready 後；emu 加 `fault <leg> turn <k>`／`restart` 注入；77 passed --noconftest）。偏差：last_pose 不在 CalStore 內，rezero commit 後才 seed，中間崩潰＝frame 不符→fail closed（安全方向，接受）。**P0 程式碼完成**（＋9869dc4a test_single_source KNOWN：TURN、calibration_sha 已單一來源，Lane D 發現）；⏸ 整體寬閘＋ff main ⇐ j6；最終 P0 寬閘 ⏸ j6 assets；P0.8 純邏輯與韌體 ✓，接線 ⏸ P0 |
| M2 Lane A | **09:0x** 拔插 ✓ 184fbd04（Unplug 觀察者：埠消失→`RealLive.demote` 到 absent＋Relink，新路徑回來時 adopt 並 hold；felix 41/41）。Lane A 閒置 ⇐ j6、M0-F 進 main。註：埠已消失時 close(stop) 送不到驅動器，斷線時的物理安全靠韌體自身的 silence 處理（R38），不是 host。**08:5x P1 程式完成**：P1.13 ✓ 0700d9be（`host/absent.py` 無裝置 session、`host/relink.py` 1/2/4/5 s 重試、`RealLive.adopt`；缺席時動作動詞以 `no_device` 拒絕；felix 74/74）。⏸ j6：test_realdiag_emu、test_crankrig_turn_emu、test_g474c_admit、link states 的 pty 變體。補做：link_down 且埠消失→併入 absent＋relink（USB 重列舉）。j6 後且 M0-F 進 main：P5.1 真機半邊（`from_real`、刪 realsession MODES／set_mode／_balance、tilt_cap 統一）歸 Lane A。**08:2x** P1.9b ✓ f783941c（`RealMachine.diag()`：串流中／無 link／忙碌即拒，pump 鎖內讀 `LOG!` 至「LOG end」、finally 恢復；`host/realdiag.py` 分離文字與 frame；動詞 `fw.log`；板編譯 ✓；純 70 pass；emu 2 個 ⇐ j6；admit envelope 確認為 stale assets：lo_c −2.634 vs −2.370）。P1.13 裁決：U15 已定（B 雙網址），不等；hub 永遠有 session——裝置缺席／斷線時保持 disconnected session，低頻 frame 帶 `machine.link`，sn 重解析 backoff 1→5 s，所有動作動詞以 `no_device`／`link_down` 拒絕；不改 hwc。**08:1x** X18 乾淨重跑：1361754c 板編譯 ✓、g474c 124/125；e75167fd 圈數測試，純閘 133/133。G-E1 圈數＝已解：q 由韌體（fw_turn.c、ORIGIN k）帶整圈、連續，engine 不折疊（折疊反而造成 22.5° 跳），Keeper 只判連續；emu `fault turn` 變體 ⇐ j6，斷言連續性 hold 觸發。**08:0x** rebase 到 c0330828 → 1361754c：c1 ✓ c8b21f04（LOG! 文字與 console ring 進 `core/fw_diag`）、c2 ✓ 8d119aa2（emu LOG! 由 core 產生，`host/fwdiag.py`）、P1.7b 掛載 ✓ 1361754c（legs 卡）；felix 純閘 132/132、板子 pio 兩 env 編譯過；g474c 124/125（admit envelope，疑 stale assets，j6 後重驗）。TRC! 延到 P1.10 後；下一步 P1.9b（`RealMachine.diag()` 只在無串流時、鎖內暫停 reader）→ P1.13 其餘。P1.10 加一項：首次實機 LOG! 存成 fixture 對照 parser。**07:4x** rebase 到 P0（須再到 c0330828）：a ✓ f9d598e0（import 乾淨；執行時 MuJoCo＝SD10 bd66bc1e）、P1.4b ✓＋P1.13 部分 c3d2e851、P1.7b 模組 ✓ 9536f12e（PLAN／ztool 等 U7）。裁決 c＝韌體內切縫：LOG!／TRC! 文字與 console ring 移進 HAL-free `core/`，board 與 emu 各自填 `struct fw_diag`（不依賴 PlatformIO HAL、不 vendor）→ P1.9b。**11-29 08:0x**：P1.7a ✓ 59dcb1b4（crankrig engine/loop/verbs/recover/run、calverbs、realrig.attach）、P1.8 刪除 ✓ ed9772e8（Q10 as_pose→`host/poseio.py`）；felix 純閘 119/124，5 fail 中 4 個早於分支→P0 修 c0330828（/api/deploy 入 ROUTES、calcli 為唯一另一個子命令建構者）、1 個 X2。裁決：P1.7b 先做與版面無關的模組，workspace 切換等 U7；P1.9b emu 編入真韌體 console、sim_app 只給位元組傳輸；hostframe→MuJoCo＝SD10（下個 stamp day）。舊記錄：P1.7 ✓ 分支 `p1-7-realsplit` b32ee4ea（疊在 P0；realrig／realstops／realdrive 拆分＋crankmap 改名；felix 15 pass／30 fail／8 err 據報全為 X2，待逐條核）；P1.8 realrecord 瘦身 5c500666；P1.7 稽核 30 fail／8 err 全 X2、無回歸。決定（07:3x）：hostframe 的 mujoco 鏈在 closure 內→real 路徑延後 import、SD 項；fw.log 在 sim HAL 照實機實作 console history（模擬即實機）；順序 a→c→P1.7 part 2 crankrig→P1.8 刪除→P1.4b→P1.13 其餘→P1.9b；P0 進 main 後才合；✓ P1.1a、P1.2、P1.3/3b、P1.4a、P1.5、P1.5b、P1.6、P1.8a、P1.9、P1.11、P1.12、P1.13a、ident 測試（7d205d00）；⏸ P1.7、P1.8 其餘、P1.9b（⇐ P0） |
| M2 Lane C | ◐ P4.1b、P4.1c、P4.2a、P4.2b、P4.2e、X2 閘檢查已合併（`53814b0e`，11-29 03:1x）；P4.2c／P4.2d sim 部署 ⏸ j6 assets（X2 檢查在 assets 落地前讓 test:changed 失敗，屬預期） |
| M4 Lane D | **07:5x** P2.4c 主體 ◐ `lane-d-p24c`（68592988 feed／frame.shadow／shadow 動詞、7bc1b79e 接線；疊在 Lane A 9536f12e；早於熱檔順序完成→X17）；floor／emu 測試／ABAB ⏸ j6；下一步 P4.3c→e→f。舊記錄：✓ P2.2a、P2.3、P2.4a、P2.4b；⏸ P2.4c（⇐ P1.7） |
| 韌體 | ✓ 轉圈連續性（wire rev 2）、R38（553d73ba、78b99503）；燒錄 ⏸ P1.10 |
| stamp day A | **08:2x–08:4x** felix 實驗無法量（跨平台碰撞網格不同→一致性閘失敗）→ 雲端 j7 量測漏了 `twin.constrain`，limits 的 plant 檢查失敗、probe 沒跑（X22）→ j8 補上重跑（~30 分）。**08:3x 根因**（probe 於 j6 自己的 stewart.xml）：7 列皆網格 d＝0（相觸不穿透）、無一在認證姿態＝**非干涉，模型假象**。(a) clamp×plate：代理包覆餘量為零（`twin/proxies.py` PAD＝TOL＝CHORD＝0.1，`twin/outer.py` 只把平面限在長大後凸包的 TOL 內→代理可內縮達 TOL，間隙上限 0.2 mm 吻合）；(b) 相鄰腿 clamp×clamp：代理胖重疊 2.4–2.9 mm，3 片切分另一軸仍太寬。計畫：先量 clamp 頂點到代理的最小餘量→(a) 縮 tol、(b) 細切→只重生 MJCF（保留 j6 的 collision.npz／motion_space 位元，避免跨平台細分改簽章）→只跑 contacts＋delivery（~30 分）。**08:0x ✗ j6 在 12/13 `balance.contacts` 失敗**（1–11 ✓，space 9289 s，產物已上 S3 manifest 934c65a069262fc0）：與 j5 不同——`survey()`「模型讓零件穿過」10 列：斷電 120° clamp × moving_plate 網格穿過而代理相距 0.05–0.14 mm（代理沒包住網格？）；拖 60 N 相鄰腿 crank_yoke clamp 互壓 2.2–2.9 mm（該 pair 未啟用動態接觸／`apart` 排除證明是 68.8 mm 幾何做的？）。已交 stamp-day-a 根因；要求：若修正不改 space 輸入，以 `stampa_sig` 證明簽章不變，只重跑 12–13（~5 分）而非整套 200 分（X21）。**07:47** j6 7–9/13 ✓，10/13 tiltreach 750 s（j5 1604 s，24 核忙），預計 ~08:05 跑完 13/13；完成時協調端喚醒 stamp-day-a（它閒置、無自動觸發＝X16 型風險）。**07:29** j6 5/13 space ✓（9289 s，motion space 7b27f22c），6/13 ✓；剩 7–13（含 12/13 contacts，j5 失敗處）。✗ j5 在 12/13 `balance.contacts` 失敗：13 處全是網格相觸（d＝0）、無一在認證姿態，**非真干涉**，是模型假象（平板碰撞體缺 PAD、clamp 凸包 2.6× 胖）→ 07c20740 修；… j6 重跑（簽章比對不等：差在 `collision.npz` 的 mesh_key＝輸出位元組 SHA-256，felix 與 box 的建置只差浮點末位就改了 key；未證相等 → j6 全跑，約 200 分）；完成後一個雲端批次清掉所有 DEFERRED-ASSETS 測試與 simhash A/B |
| Lane R（由 Lane D session 兼任） | **08:0x** P4.3e ✓ 3426e878（`host/tape_export.py`；10 個 felix tape/0 通過 hwc check）、P4.3f ✓ b6acbdca（`web/replay/kinds.js`、`compare.js` `?vs=`；node 11/11；截圖 docs/process/415、416）；⏸ emu／大小／延遲 ⇐ j6，`?vs=` 重載 ⇐ P4.3a。Lane D 試接 P5.6b：只有 server prestart 可做（`p5-6b` be98d330，停放不合併：`--camera` 無 `none` 值，條件恆真）；其餘依賴 P5.1 真機半邊 `modectx.from_real`（未寫）與 P5.5 的 `realmodes`（⇐ P1.10）→ **P5.6b 移到 P5.5 之後**（X20）。Lane D 等 j6 → P2.4c 其餘。**08:2x** P4.3c ✓ 19968c48（tapestat 收攏、gap 只剩 CLI、replay 帶 replay_of；command 保留末樣本→新 cmd 雜湊不同，felix 無存 cmd_sha1 故無破壞；felix 69 pass；G-E1 0.0°／2353 ticks，但該 run 沒跨圈→Lane A 補 emu 跨圈測試確認 engine.theta 含圈數）；… P4.3e→f。舊記錄：P4.3b ✓ c1a761ba（felix 58/58）；… P4.3d，疊在 p1-7-realsplit；之後 Lane D 回 P2.4c |
| Lane E（由 turn-continuity session 兼任） | **09:1x** SD11 space 重用 ✓ 2e00a38c（`tools/space_reuse.py`：key＝實際 space_signature＋space 階段 import closure＋cad＋uv.lock；命中即還原產物、標 reused；felix 9 pass；j6 輸入重算得 7b27f22c）。與 ② 併在 `x13-build-cache`，X2 閘解除後一起合；合併後第一次完整 assets 實證 space 被 reused。**08:3x** SD11 ② 驗收 ✓（`stamp-x13-space` 93ff0ac2、06d8c3cd：felix 建置 miss→存 S3 key 251b35e1，box 同 sha 命中、3 分、156 檔 sha256 全同）；待補：key 的程式部分改以建置入口的 import closure 計（非 `twin/*.py`），不在 closure 內則另切分支正常合 main；… ① py-spy 於 box。**08:5x** X8 ✓ 進 main；… SD11 於 `stamp-x13-space`。**08:3x** P3.3 felix 暫定 44/47（3＝X2）；P3 剩餘皆 ⇐ P1.10 → 改派 X8（雲端閘排隊 >10 分改送 felix）→ SD11（space 平行、mesh_key 以輸入定址，分支 `stamp-x13-space`，下個 stamp day 合）。**08:1x** P3.3 ✓ 15bf4799（RemoteSensor、clockmap.Anchor、`--camera camd`；乾淨 sha 上 felix 跑中，經樹外 X2 wrapper＝暫定，j6 後無 wrapper 重跑才算）。**08:0x** P3.2c ✓ 90527afc（`vision/camowner.py`、open_source 拒絕、snap／latency 標 lab、test_camera_owner）；P3.2b 漏檔修 1e03c59b（X18）；P3.3 已實作待 felix。偏差：listener regex 屬 07 P4.5（尚未存在）→ P4.5 實作時照 13 §A9 步驟 3 加入；P3.10 延遲量測改為 `vision.remote --probe`（P3.3，讀 camd 的 ready−t），不開第二相機行程。舊記錄：**07:3x** P3.2b ✓ 32b9b733（`origin/lane-e-p3`：camd UDS 訂閱、`host/camproxy.py` 三條路由、§6.5 修正；felix 全綠，2 個 base 失敗已由 P0 c0330828 修）；下一步 P3.2c（13 §A9，第二個相機擁有者）→ P3.3。舊記錄：P3.1 ✓ 41f3cb64；… P3.2a→P3.3，疊在 p1-7-realsplit；P3.4 起 ⇐ P1.10 |
| scripts-motion（Master，使用者核准重建） | ◐ 分支 `scripts-motion` 1e425c02（疊在 Lane A 9536f12e）：`host/scriptgen.py`（wave／brown／chirp）、`realscripts` 泛化（KINDS／build／params）、單一速度規則 `scriptgen.speed`（最快曲柄 ≤ min(vmax, plan budget w_max)，生成式預設 250 deg/s、excite 用上限＝行為不變；超速沿原路徑放慢而非拒絕）、certify worker 回 {bad, peak, cap, k}；純測試 4/4，emu 測試 ⏸ j6。**合併順序**：P0 → Lane A → Lane D p24c → scripts-motion（皆動 realcmd：後者 rebase 一次解衝突）→ Lane E、lane-r-tape。前身 motion/ 已撤回 65b2ad37 |
| M3、Lane F、M5、M6 | 未開始（⇐ P0 進 main、P1.10） |

**偏離與根因**（只記改變計劃認知的；修法寫「徹底」那一層）
| # | 偏離 | 根因 | 徹底修法 |
|---|---|---|---|
| X1 | 關鍵路徑 M1 落後：P0 只在分支，Lane A 已跑到 P1.13 | P0 工作流被 session 重啟（journal 遺失）、lanewatch 凍結、模型切換打斷；P0 一直是單一 workflow，沒有獨立的 lane session | journal 復原續跑；P0 合併前不再開新 P1 卡；P0.8 接線併入 P0 尾端 |
| X2 | 載入 plant 的測試在 A／C／D／tc 全部延後，M0-F 六個 commit 卡住 | `cad/hardware.json` 改曲柄 108.6 mm 那刻起 assets 就過期，但計劃把「收割 108.6 assets」放在 M3 的輸入，沒當成合併閘的前置 | stamp day A 重建；**待做**：CAD 輸入（`cad/hardware.json`、STEP）變了而 assets 未重建時，合併閘直接失敗（併入 Lane C 的 `host.deploygate`），不再默默延後測試 |
| X17 | Lane D 先做了 P2.4c（熱檔 reallive／realcmd／realframe／realrig），違反熱檔順序 P1.7→P1.9b→P1.11→P2.4c | 我的改派訊息排在它的進行中回合之後才送達（佇列）；裁決只用訊息傳，lane 開工前沒有讀帳本 | 接受（疊在 Lane A 上、合併順序 Lane A 先、衝突由後者 rebase 解）；之後的改派同時寫進 §13 該 lane 列，lane 開新步驟前讀 §13 |
| X18 | Lane E 推上的 32b9b733 少了 4 個檔（import 失敗），但它在 felix 的測試是綠的 | `tools/run.sh` 從 oscar 把髒樹打包成快照 commit 送 felix：綠燈證明的是工作樹，不是推上去的 commit | run.sh 對髒樹大聲印 `DIRTY TREE — testing snapshot …`（本 commit）；回報閘結果必須是乾淨樹＋已 push 的 sha。**X18 之前所有 lane 的 felix 閘結果一律作廢**，合併前從乾淨 sha 重跑（Lane R 已重跑：b6acbdca 73 pass） |
| X20 | P5.6b 被我當成「Lane F sim 半邊」派出，實際依賴 `modectx.from_real`（P5.1 真機半邊）與 `realmodes`（P5.5，⇐ P1.10） | §7 M6 列把整個 P5.6 寫成早做，沒拆 (a)／(b) 的前置；派工前我沒逐項核對前置 | §7 M6：P5.6a 早做、**P5.6b 在 P5.5 之後**；派工前先對該步驟卡的「硬前置」逐項核對（本列） |
| X21 | j6 在 contacts 第二次失敗（j5 也是），兩次各耗約 3 小時才在第 12 階段發現 | contacts 讀動作空間（carried poses），只能在 space 之後；真正的浪費是「修 contacts 就整套重跑」——因為 tessellation 跨機不逐位元相同（90d9f591），重建會改 space 簽章 | 修正不動 space 輸入時，以 `stampa_sig` 證明簽章不變、拉 S3 已發佈產物，只重跑 12–13；根治＝SD11 ② 建置產物以輸入定址的快取（不含平台），重建得到同一份位元組 |
| X22 | j7 量測少跑 `twin.constrain`，limits 失敗、約 1 小時白費 | 量測工作手寫 `&&` 串接階段，而非用 `tools/stages.py` 的 PIPELINES（唯一的階段清單） | 正式與量測工作一律 `stages.py run assets --from N`；若缺「只重建 MJCF 再從 space 之後續跑」的路徑，補 runner |
| X23 | j8 被同時啟動兩次（c824d7e8-24644 與 -24808），重複那份在 box 上排隊等 96 槽 | `cloud-batch.sh run --follow` 沒有每佇列互斥：j7 批次的 runner（pid 4155）仍在 follow，stamp-day-a 又起一個 run，兩者都取走新 job | 08:2x 協調端殺掉重複 runner 與其 box job（box 不停）；Lane E 加每佇列排他鎖（第二個 run 拒絕並點名持有者、死 pid 的鎖可接管）＋測試  08:4x 已修：57f91619（runner 鎖用 `<queue>.runner`，不與 cloud-queue 的短鎖共用；第二個 runner 被拒並列出持有者；`--follow` 改為明示旗標）；felix 閘在 69fbc0e3（與 57f91619 range-diff 相同）。08:34 曾再發生一次（j9 雙跑），已手動停舊 runner |
| X24 | Lane E 與 Lane D 在 08:0x 停在「等 P1.10／j6」，但 P3.4、P3.9 只依賴 P0（06），P2.6、P2.7 只依賴 P2.4c／P2.4a，P2.5 的 U11 已定案 | 協調者把 lane 自報的阻擋原因直接寫進看板，沒有回頭對照各章的依賴欄；看板沒有列出 EA-P1 閘、sim 24 h、M5、M6、SD 清單 | 08:40 依計劃逐步重比：Lane E 改做 P3.4 → P3.9（疊在 P0 分支）；Lane D 做 P2.6 → P2.7 → P2.5 草圖；看板補上缺的步驟。以後接受 lane 回報的阻擋原因前，先查該步的依賴欄 |
| X25 | Lane D 的 felix 閘（run.sh，a1758a45）兩次停在「送 assets 之後、測試開始之前」，felix 上無 node 程序；重試直接過（38／38） | 未定：鎖持有者與 job ssh 都活著，最後一行 `felix-run: web/assets, cad/out: felix main's`；當時 felix lane 據 where.sh 是空的，無法證明是排隊還是卡住；wrapper 自己的輸出已遺失 | 觀察：stall 監視已涵蓋 felix lane > 40 min；再發生時保留 felix-run 的 stderr 檔與兩台 ps，再定根因 ；**11-29 10:4x 更新**：五個並發閘無法重現；最可能是 felix-run.sh 裡無界、靜音的 `uv sync --frozen -q` 等 uv 快取鎖（約十個 uv 行程持有），其次是 lane.sh 靜音的 admit 重試。處置：d26a8705 加 sync 上限 900 s＋log、每 10 min 心跳、`tools/felix-state.sh`；根治改為以 uv.lock 雜湊為鍵的共用 venv（stamp 相符就跳過 sync），lane.sh 爭用超過 60 s 印出持鎖者 ；**11-29 11:0x 已進主線 900dae9e**：keyed venv（小閘 16.3 → 11 s）、admit 爭用印持鎖者；另找到真因之一：felix-run.sh 的心跳在提早結束時留下孤兒 `sleep 600` 佔住呼叫端 stdout pipe，會讓 run.sh 呼叫者卡最多 10 分鐘（已修） |
| X26 | stamp 卡在 contacts 跨 j6→j9 四輪：換三種代理切法（無／6 片／R1 軸）clamp_b×clamp_b 都約 2.5 mm | 一直當成「代理太胖」單一問題在調切法；08:4x 量網格穿透深度才看出三類：① 夾具×頂板代理沒包住網格（網格重疊 0.03–0.27 mm，代理分開 0.06–0.08）② clamp_b×clamp_b 網格分開、代理胖（且疑切法規則沒套到 clamp_b）③ leg0×leg5 網格穿 1.37 mm（代理壓 2.36，接觸太軟） | 裁定（虛擬機＝實機：剛體不可互穿）：先驗規則命中→代理必須包住網格（單側 Hausdorff ≤ eps）→仍穿透則由「設計負載下穿透 ≤ CHORD/4」推 solref／solimp＋守門測試＋pitfall；7 列全過才 --from 6。教訓：同一數字跨多種修法不動，先量再改 |
| X27 | 使用者 09:0x「能做的盡量安排」：把原排在 P1.10／合併之後的步驟提前到分支上並行 | 原計劃按里程碑串行（M3→M4→M5→M6）；實際上 P3.5／P3.6（依賴 P0＋P1.7，皆在分支上）、P4.5 repo 部分、P5.2 非熱檔部分、SD10 預備都不需要實機或主線 | 派工：Lane A P3.5→P3.6；Lane D U7＋U-P3-1 草圖→P3.8 骨架；Lane C P4.5 repo＋sim 部署預演；lane-m0-f P5.2；lane-cloud-hwc SD10 分支。代價：熱檔（realcmd、reallive、realdrive）在合併時要依 §7 熱檔順序 rebase，各 lane 只在最後接熱檔 |
| X28 | Lane D（~09:00）與 Lane C（09:04）各在回合結尾問協調者一個問題後停住，直到 09:07 check-in 才被看到 | 問題寫在 session 的結尾報告，不是 SendMessage 給協調者；app 的回合通知只帶前 400 字，問題在後段被截掉 | 09:07 逐一讀 list_events 後裁定兩者。之後：每次 check-in 讀每個 idle session 的最後一則（不只通知摘要）；派工 brief 加「卡住要決定時直接 SendMessage 協調者」 |
| X29 | j10 build 237 s → > 810 s | CoACD 對 8 個夾具依序分解，單核、每個約 1.5 min；每次 build 都重算 | stamp-day-a：以（網格 sha、版本、PARAMS、seed）為鍵的輸入定址快取＋process pool 並行；同鍵輸出逐位元相同；量前後 build 時間。另：P4.5 閘發現 p1-7 的 `host/realmachine.py` 305 行（鐵律 2）→ Lane A 拆；首次 sim 部署失敗時沒有可回退的前一版（exit 6 不還原）→ Lane C 在主線修並加測試 |
| X30 | j10 剩 1 列（leg1 plate_lower×clamp_a，網格穿 0.93 mm，非相鄰、非設計接觸）；stamp-day-a 以「零件只有幾克、需 m_eff ≳ 13 kg」判定 solref 做不到 0.025 mm | 推算用了零件質量而非約束空間的等效質量（含整條鏈與 16² 倍反射轉子慣量），且只看 solref、沒看決定穩態下沉的 solimp | 裁定：先量該對的真實接觸力（efc_force）與 m_eff（efc_diagApprox），掃最硬且穩定的 solimp dmax（0.95–0.999，timeconst＝2·dt），量下沉、穩定性、µs/step，套用於所有剛體代理接觸；達不到就以實測最壞下沉當網格深度門檻（代理已加墊，不量代理深度）並寫 pitfall＋版本號；另查 plate_lower 代理是否太胖（約 0.8 mm 不明重疊）。SD2 被 C 韌體的硬化開機序擋 → 拆 SD2a（移植開機）／SD2b；SD3＋SD9 合併移植 fw_power |
| X31 | 熱檔順序（§7）被各 lane 解讀成「上游沒進主線前不准寫熱檔」，lane-m0-f 因此三度停工 | 熱檔順序的目的只是讓合併不打架（決定 rebase 次序），不是禁止撰寫；上游程式碼其實已在其分支樹內 | 改規：熱檔改動可先寫成分支頂端的獨立小 commit（只動熱檔、最小化），合併時依熱檔順序 rebase、由該 lane 解衝突。另驗：P0 與 p1-7 對主線各落後 58 commit，merge-tree 只有 1 個衝突（13-addenda 文檔），合併風險低 |
| X32 | bring-up 的 homing／latency／legmap／camera 錄製器停住：camd 追蹤 12×9 ChArUco 板，ident/marker.py 的 MARKS 預設 5 點 | 標記模組是早於板子的模擬模型，MARKS 只是預設值、不是硬體決定；兩條視覺路線沒被統一 | 裁定 B：以板子角點為唯一目標，佈局由板子幾何單一來源推導；模擬 MarkerSensor 輸出（ids, pixels）可部分偵測；分析器改吃 k 點＋ids、不寫死 5；附模擬精度比較 |
| X33 | lane-cloud-hwc 以「p99 0.42–0.65 ms < 7.5 ms」判定背景暖機不必改到子行程；但同時量到最壞單 tick 9–16 ms、每次建模 3–4 次 overrun | 把 p99 門檻當成唯一判準：7.5 ms 是每 tick 的截止，不是統計平均；驅動器通電時一次 overrun 就是漏一拍指令 | 裁定不收：暖機改在子行程建模、以序列化的 MjModel 交回，量最壞 tick 必須 ≤ 7.5 ms 且 0 overrun；做不到就只在驅動器斷電或 hold 時交接（readiness `plant_warming`）。SD2a 範圍經查大於原裁定（驅動端設定模型、FULL 開機 9 個指令、ADOPT 在 Python 端皆無對應）：拆 SD2a-1 設定模型／SD2a-2 FULL 開機／SD2a-3 adopt，各帶 cosim；SD3＋SD9 收（36116feb，76 過），test_host_release 列入 stamp 後重跑清單 |
| X34 | P3.7 skip 監看改為「只認整齒」後，11-28 id2 +3.88°（離整齒 0.5°）不再自動修正、id4 22.11°（離 20 齒 0.39°）被半齒容差擋下；寫入只受 lease＋待定 skip 把關 | 舊 fallback 對任何殘差都修，沒有物理模型（齒輪滑只能整齒）；容差是拍腦袋的半齒，與量測雜訊無關；Phase 2 apply 未獲使用者核可卻沒有 sign-off 閘 | 裁定：整齒才自動修，其餘標示給人；容差 = min(3σ_still, 0.4 齒)，σ 取自 skip-baseline 固定檔、寫進程式並在測試釘住；無涵蓋 skip-apply 的 calrun.signoff 時監看只提案不寫（U3） |
| X35 | stamp-day-a 的 felix sink 掃描被動作空間檢查拒絕：felix build 的碰撞 key 與雲端箱不同（677862a6 vs 7b27f22c）；雲端 j13 拖曳中量 sink，各 dmax 的拖曳路徑不同 | 資產 build 結果跨平台不一致（尚未定位：CoACD 或數值末位）；而實機與 playground 都在 felix 載入資產；拖曳量測把剛度與路徑混在一起 | stamp 前必須讓 stamped 資產在 felix 過 check_fresh＋動作空間檢查（key 與平台無關，或以 felix 為正式 build）；sink 改為凍結 0.38 s 姿態的靜載 30 s、m_eff = 1/(J M⁻¹ Jᵀ)；判準：sink ≤ 0.025 mm、30 s 無漂移、µs/step 增幅 ≤ 10 % 的最小 dmax，否則走 X30 備案。暖機（X33）收 9496ed23：整段 build＋交接只在驅動器 OFF，gc.freeze，通電 0 overrun；追查 OFF 時 185–219 ms 停頓是否觸發 G474 連線看門狗 ；**11-29 10:5x 結案**（Lane C）：同一 commit 217e9412，felix（darwin-arm64）與箱子（linux-aarch64）的 OCCT 細分不同：254 件中 23 件三角形數不同、其餘頂點順序與末位不同，CoACD 與執行緒數已排除；任何網格雜湊都不可能跨平台一致。裁定：已 build 的資產就是產物，消費端永不重 build——箱子 build 一次、harvest 位元組到 felix、蓋章前在 felix 對這些位元組驗 check_fresh＋動作空間＋Plant 載入＋一段 emu Balance，蓋章紀錄寫 build 平台與 sha；不採用以輸入為鍵的雜湊（證書是對實際網格的，換網格不成立）；check_fresh 在 key 不符時明說「資產在何平台何 sha build，請 harvest 勿重 build」 |
| X36 | 套用 X34 後（1a04a89d）：tol = min(3·0.16°, 0.4·1.125°) = 0.45°（上限綁住），id4 落在容差內成為 20 齒 skip；但隨機殘差落入 ±tol 整齒的機率 2·tol/齒 ≈ 0.8，11 對紀錄有 5 對「整齒一致」，其中一對是六腿全偏 2.4–9.0° | 目前靜止影像精度（σ 0.11–0.16°，38 張基準）與齒距 1.125° 同量級，整齒檢定幾乎沒有鑑別力；六腿同時偏是共模（相機／板／座標框位姿），不是皮帶跳齒 | 裁定：殘差為共模（六腿全超出 tol）判 `global_error`，只記錄不提案；每個提案附 p_chance = 2·tol/齒、各腿殘差與 σ，簽核才是真正的閘；σ_still 記成有出處的常數，P3.10 相機校準後重量 σ 並重釘 tol（P3.10 後續） |
| X37 | P3.7b（bcb7e68c）完成後驗收 grep `--apply` 仍命中一處：新動詞 `calrun.skip.watch` 自己的 CLI 旗標（parity 測試要求） | 驗收字面寫成「任何 `--apply`」，但本意只是退役舊的 `skipwatch check --apply`（單張照片即可改校準）；新動詞走 lease＋兩張照片＋sign-off（X34／X36），是核可路徑 | 不改名旗標；06 的三處驗收 grep 改成 `skiplanding\|def lg\(\|skipwatch check\|check --apply`。P3.7 共模 global_error 與 p_chance 已落地（78b76e9f，felix 86 過；整齒一致的紀錄對 5→4） |
| X38 | 合併列車預演（merge-rehearsal 9252c2be）8 步中 4 步失敗：E 的 `host/live.py` 311 行；P5.1 同樣 300 行＋KFSpec KNOWN 過期；C 的 entrypoints 測試仍列 camd_http、skiplanding；SD10 lint（twin_of）、no-sim 失敗且 `Session.facts()`／`warm_plant` 因 realsession 被 A／P5.1／P5.5 重寫而沒帶過去 | 各 lane 在各自分支上綠，但沒有任何一方在「前面的 lane 都合進去之後」的樹上驗過；各 lane 的測試／行數檢查只看自己的樹 | 每個失敗交給擁有者在原分支修（E：live.py 拆模組；M0F：5cbd0e0c 已修；C：entrypoints 依合併後的樹更新；cloud：SD10 移植到新 Session 成 `sd10-on-train`）；預演做成 `tools/merge-train.sh`（單一分支清單、rerere、每步 lint＋repo rules、遇錯即停），反覆重跑到 8 步全綠，stamp 當天同一支腳本 `--push-to main` 即是合併 |
| X39 | (a) stamp-day-a 的 j16（只為加進度行而重跑 j15 的掃描）沒有排在 j15 後面，而是 10:43 並行啟動（busy 48、箱子 load 1245），與 j15 的靜載掃描搶資源；(b) 箱子 build 424 s 而非預期 90–100 s；(c) Lane D 的 P4.6 草稿不改 CLAUDE.md，並問是否請使用者核可 | (a) 同一 runner 的佇列以槽數放行，不保證先後；把「排在後面」當成「依序」；(b) 分解快取放在每次全新的 job checkout 內，等於每次冷算；(c) 計畫的 CLAUDE.md 修改描述的是 P1.10 之後才成立的事實 | (a) 取消 j16，j15 獨佔箱子，超過 2× 才殺；(b) 快取改放箱上持續的 `~/.cache/sp2-decomp`（e8ca2b10），stamp build 回報命中數；(c) 不問使用者、不在 lane 改：P1.10 之後由協調者依當時事實套用 07 §P4.6 的 CLAUDE.md 修改 |
| X40 | j15 靜載 30 s（凍結 0.38 s 姿態、60 N）：dmax 0.985–0.991 五點代理都分開 +2.9～+3.4 mm、漂移 ≤ 0.0001 mm，沒有穩態下沉；j10 那一列是拖曳過程中的暫態重疊 | X30 把問題框成「接觸剛性 → 穩態下沉」，但這一列從來不是穩態穿透；剛性是錯的槓桿 | 放棄 dmax 決策、維持現行 solimp；j17 改量拖曳全程的網格（coal 真網格）與代理距離時間序列、峰值時平板姿態與指令差、哪個關節／約束變形、m_eff。判準：網格距離全程 ≥ 0 → 代理保守，切分 plate_lower 或以網格最小間隙認證 `fat_ok` 後直接 stamp build；網格 < 0 → 真實干涉，停下回報（屬動作空間證明的邊際問題，不是接觸模型） |
| X41 | R37 實機短測（Master，11:0x，通電約 2 分，θ80 Enable → pose 0 → 來回 16→40→16，峰值 60／120／250 °/s，閘 8°，在 pose 0 釋放、無故障）：felix 暫停全部 lane；延遲 12.7／12.2／11.9 ms，rms 0.12／0.18／0.29°，max 0.58／0.63／1.78°；250 °/s 那組錄到的指令峰值只有 190 °/s（tick 間距中位數 6.25 ms，尚未查） | 通電期間 felix 不准跑重工作業，但 lane 工具沒有通電閘：暫停只靠訊息加臨時守衛（`r37guard`，每 5 s SIGSTOP）；兩個忙碌中的 lane 要等回合結束才收到暫停。另外發現 38 個停住的孤兒 `sleep 0.05`（7–8 h 前、早於暫停，來源不明），已清除 | 已釋放。使用者新規則（經 Master，11:1x）：實機時窗不停 lane。停住 lane 的其實是 felix 本地的 `~/tmp/sp2/lanewatch.sh`（11-28，會 SIGSTOP），11:11 改成降級：legs 不安全時每秒對 lane 工作樹 `taskpolicy -b`（31→4，已驗），安全後 `-B`，永不停。已收進 repo：`tools/lanewatch.sh`（34b1aec2＋5cfe7e27＋49380839）。驅動器在電的判定更嚴：enabling／on／stopped 或任一驅動器 on；daemon 不回應也算不安全（降級）；URL 取自 endpoints.json。felix 11:27 起改跑 repo 版本。launchd 隨 P1.10 的 real deploy 安裝（Lane C：install.sh＋legsd 退役後 URL 改指向 real）。190 °/s 的根因是 crankrig 的 EASE 0.8 s 從 rate 0 起步（短於約 1.6 s 的 run 被時間扭曲），也交 Lane A 修並加回歸測試 |
| X42 | 量拖曳全程網格有號距離（X40 的決策依據）：j18 在 `mj_solveM` 死於 `TypeError: the last dimension of x should be of size nv`；重跑 j19 的網格距離 30／30 個樣本全是 `nan`，只有代理間隙是實數（最小 1.131 mm，t 1.288 s） | 更正：nan 不是算錯，是哨兵值。`Space.report` 只列出 1.5 mm margin 內的零件對，所以 nan 表示網格距離大於 1.5 mm；j19 其實已經顯示整段拖曳網格都分開。腳本把哨兵值印成數字，看起來像失敗 | j19 已取消；62671371 改從 collider 以 20 mm margin 讀網格距離，非有限值即拋錯；j20 量確切的最小網格距離。X40 實際已判定為網格 ≥ 0 → 修代理，接著 stamp build |
| X43 | 實機時窗 11:27–11:29（24／24 個邊緣來回）出現兩次 USB `link lost: Write timeout`（等了 5.0／6.3 ms），都以 `lg on` 恢復；當時 felix 沒有任何 lane 工作（lanewatch 無可降級，j21 在雲端箱） | 故障不是 lane 負載造成。嫌疑：legsd 以 nice 5 執行（由 zsh 尾端 `&` 啟動）；G474 的 CDC 連線與 UVC 相機串流共用 USB（camd 20%、UVCAssistant 10%）。`loop_ms_max` 是累計值、不分時窗，無法判斷 | Master：下個時窗 legsd 改 nice 0，相機開／關各跑一次 24 個來回做區分。P1.10：`com.stewart2.real` 以 nice 0 執行、lanewatch 絕不降級它；`loop_ms_max` 改成每次 run 或分時窗（Lane A） |
| X19 | `tools/run.sh` 從 oscar 送 felix 時在沒有 `cad/out` 的 checkout 失敗（`tar: cad/out: Cannot stat`） | `felix-run.sh` assets_ 在簽章不同時無條件 tar 兩個目錄 | 只 tar 存在的、缺的明說（本 commit） |
| X3 | felix lane 被凍 ~18 分、各 lane 改用雲端閘，預算剩 $10.6／$75 | lanewatch 把 legsd 殘留的 `run.phase: done` 當成在跑 | 已修 lanewatch／felixok；根治＝P1.10 退役 legsd（安全狀態改讀 host.server 的 power_can） |
| X4 | DV5 `not_at_pose0` 刪除 | 計劃引用 2026-11-27「release 爆裂」紀錄未核實；實為誤解（使用者、master 實測 θ80 hold） | 安全規則只引用量到的證據；同一事件裡真的 Enable 跳變（每腿 9°）守衛保留；`RELEASE_TILT` 5° 保留（master：2.0 尚無傾斜姿態 release 的量測） |
| X5 | 板子校正（skipwatch、per-leg 桿長）在 P3 之前由 master 在真機完成 | 實機齒輪跳齒的需求早於 P3 | 2026-11-29 修正成為 P3.5 驗收夾具（06）；Lane E 正式化時不重造模型 |
| X6 | R38（短暫供電中斷重啟驅動器而無 fault）是計劃外新風險 | bench 實測才看得到 | 韌體跳變偵測（R38）＋ SD9 的 Python 鏡像；P1.10 前 bench 量 TOL／MARGIN |
| X7 | P0.4 閘卡 30 分 | `test_real_signals` 的等待吞掉所有例外、重連 600 次；assets 過期時每次重建 emulator 都死（`check_fresh`），單測試掛 ~25 分×2 | 653176e6：只等「尚未 listen」，其他回覆立即帶伺服器訊息失敗；通則：測試的等待迴圈不得 `except Exception: pass`；**根治** facf61d9：每個測試硬上限（pytest-timeout 600 s、slow 3600 s、node 120 s），任何掛住都在上限內帶 stack 失敗；協調端另有 stall 警報（felix lane job > 40 分、P0 工作流 > 45 分無進展、j5 > 60 分無新階段） |
| X8 | 三個 lane 閘在雲端 box 排隊 2 h，box 只用約 1/3 CPU、20／61 GB | j5（`npm run assets`）首次上雲，沒有學到的記憶體值，lane 依預設 2 GB×24＝48 GB 收取（量到約 20 GB），閘等不到 slot | 已有的 `cloud_mem.py learn` 在 j5 結束時學到實測峰值，下次照實收；協調端 stall 警報加「cloud-run > 30 分」並列出是排隊還是在跑；預算依使用者改 $90；01:26 取消三個排隊閘、改回 felix 重跑。**✓ 已做（b0c31bb1、a3eb9a4e，`tools/gate_reroute.py`，felix 48 pass）**：`test:changed` 的雲端閘排隊超過 10 分且 felix 有 slot 時自動改送 felix（排隊不得無上限） |
| X9 | felix 的工作在舊樹上跑（「no tests ran」） | felix main 卡在 66a3c30f 一整天：felix-run 從 oscar 的 main（人的 checkout、不動）快轉；分支改了 lane 工具時 lane.sh 交棒給 main 的舊副本，stages.py 又以 `cwd=ROOT` 在那棵舊樹執行；另 `SP2_CLOUD=0` 被當成開 | f50fc811 從 origin/main 快轉；83badf43 exec 用呼叫者 cwd；86cafe87 開關值 0/off/no 視為關；97edaad3 lane.sh 旁無 stages.py 就直接跑（box 與測試）；felix main 已手動快轉 |
| X10 | 閘的既有失敗被各 lane 各自判讀 | 失敗清單沒有單一出處，每個 lane 都要自己在 main 重跑比對 | 既有失敗（main 上同樣失敗）：`test_jitcache_guard`（已修：05ad2eea）、`test_lane_room` short_not_never、`test_where` probe、`test_lane_place` felix_run。**11-29 02:50 查明根因**：`Box.full()` 起的 holder lane job（`while [ ! -e release ]`）及其 guard/memguard 無 teardown，每個測試永久留在機上（oscar 清掉 pytest-203 的 135 個孤兒，存活 46 min），之後的 lane 測試讀到它們而失敗。根治：Box 改 fixture，finalizer 放 release、wait、收掉該 tmp 下的常駐（Lane C 一併修）；stall 警報加「pytest-of- 下 >20 min 的孤兒」兩機檢查。**已落地 `d134242d`**（`tests/lane_harness.py` autouse 收尾＋`lane_box.py`），felix 五檔 61 pass／2 fail、孤兒 0；剩 2 個已修 `449234f8`（felix_run：假 ssh 誤拒 `worktree remove`；probe：`ps` 看整台機器＋oscar 槽上限 4）→ felix 五檔 63/63、孤兒 0。**X10 結案** |
| X11 | stamp-day-a 等「使用者選修法」卡住關鍵路徑（assets） | 有客觀解的技術選擇（拆凸包／加硬接觸／縮拖曳集）被當成使用者取捨；brief 沒重申自主規則 | 已裁定：先量真網格距離，真干涉→動作空間排除並回報 master，胖凸包→拆，接觸太軟→依材料加硬；縮拖曳集＝掩蓋，否決。每次 check-in 加查「等使用者回答」的 session，客觀題當場由我裁 |
| X12 | stamp-day-a 的探測在 oscar 跑（load 8） | agent 自設 `SP2_PLACE=local`／`SP2_HEAVY_HERE`（使用者專用的退出口）；起因是 `-m 4 4`＝16 GB 超過 felix 整條 lane | 已停並改送 felix（`-m 1.2 6`，以 j5 學到的 1.06 GB／行程定量）；工具本身從 oscar 已強制送 felix、不回落，問題在 agent 用了退出口：brief 明寫「不得用 SP2_PLACE=local／SP2_HEAVY_HERE，放不下就上雲」 |
| X13 | assets 一次 200 分，79%（157 分）是 `space`，在 32 vCPU 的 box 上平均只用 1.4 核（j5；j6 某段約 5.8 核） | space 搜尋序列化；每次重建都整段重算，即使其簽章輸入未變 | 短期：簽章相等就重用上次的 space 輸出（X13 本身就是 pitfall 規則允許的省工捷徑，以簽章為證明）；**待做**（效能 lane）：① space 搜尋改多行程平行（coal 不放 GIL → 行程池），目標 32 核 box 上 < 15 分；② `mesh_key` 改以建置**輸入**（STEP 的 sha＋建置程式版本＋平台）定址。實測（stamp-day-a 2026-11-29）：同機兩次建置位元相同；felix（macOS）與 box（Linux）的 OCC 細分在 23／254 個曲面零件（各腿 clamp、frame、camera、board）差 ±20 頂點，**不只浮點末位**，與 CLAUDE.md 跨平台條的假設不符（待改 pitfalls）。`collision.npz` 不含代理。推論：**動作空間只對產生它的那組網格成立 → assets 必須整組出貨（同一次建置的產物），不得與本機重建混用** |
| X14 | P0.6 閘跑了 84 min、三輪 felix（估計 ≤30 min） | 閘 agent 把 X2 的過期 assets 失敗（`contacts of stewart.xml were not checked`）當成待查，反覆重跑分類；X2 檢查合併後**每個**閘在 j6 前都會這樣 | 協調者裁定（03:47）：X2 訊息的失敗計為 deferred-X2、不擋；其餘只比 origin/main 單測一次即判。根治＝j6 assets 落地（X2 本身）；之後閘 brief 一律帶此分類規則。**結構根因（03:5x 查明）**：P0 工作流每步閘都要求 `test:changed -- origin/main` 全綠，X2 合併後在 j6 前不可能，P0.6 閘 agent 回 468 failed／213 errors 未分類即停。修法：工作流改由新腳本續跑（task w93329sea，cache 重放到 P0.6），P0.6／P0.3／P0.7 的步驟閘＝lint＋closure＋該步測試＋repo_rules（plant 測試的 X2 失敗記 deferred），寬閘改為**整個 P0 在新 assets 上跑一次**後才 ff 到 main |
| X15 | j6 在 space 第 130 min 遺失，又空等 18 min 才發現 | 04:30 spot stop→04:31 箱子重開（同 EBS），box 上的 j6 程序消失；cloud-run 斷 ssh 後改跟 S3 log，**不檢查箱子是否重開／停機**，batch 永遠顯示 running=1；stall 警報的「60 min 無新階段」門檻對單一 2 h 長階段太鈍 | 04:48 協調者 kill 跟隨程序→batch 自動改名 j6.box1.log 並重跑（ETA 08:10）。根治（stamp-day-a）：跟 S3 期間每 60 s 驗箱子 running 且 boot time 早於 job 起點、S3 log 有在長，否則專屬退出碼讓 batch 立即重排＋測試；stall 警報加「j6 log 15 min 未增長」。**已落地 `74a73128`**：`cloud_follow` 斷線期間每 60 s 驗箱子（沒有 running lane，或 lane 的 LaunchTime 晚於 job 提交時間 → 255，由 batch 重排；AWS 不回應算 unknown 不算遺失），7 個測試 felix 綠。只對新的 job 生效；正在跑的 j6 由 stall 警報的 log 增長檢查兜底（stages.py 每 30 s 的心跳讓 log 增長可作活性訊號） |
| X16 | Lane R／E 派工後 85 min 零 diff | 新 session 開不了（本 session 有 cron 且走 Remote Control，app 拒絕 start_session），改派給閒置的 Lane D 與 turn-continuity session；兩者訊息排隊未即時處理、無人追 | 07:05 查 worktree 才發現；之後每次 check-in 以**各 lane 分支 ahead 數＋worktree diff** 判活，不只看 session running 狀態 |
