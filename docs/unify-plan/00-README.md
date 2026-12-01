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
| 00-R2 | `cal.*` schema 只以 10-C2 為準：`calrun.zero.apply{source:"manual"\|"board"\|"skip",legs,truth_deg?,expect_rev,keep_fraction?}`、`calrun.trim{leg,deg}`、`calrun.current{ma:[6]}`；P1.7 只建 `source:"manual"`；**`calrun.zero.apply` 是唯一呼叫 `host/cal/rezero.py` 的入口**；11-C4 刪除；無別名 | 12 §3.5、04 §7.4／§7.6／P1.7、06 §6.3、11 §4 | 零點是不可逆的寫入，兩個動詞都能改零點是最糟的「略有不同」 |
| 00-R3 | 就緒文件從 P1.4 起就是 08 §4.3 的頂層 `hello.readiness`（`{type:'readiness'}` 廣播、`readiness.get` 重送）；`hello.modes` 只帶詞彙；`needs` 只用 08 的 code 表；`{type:"record"}` 刪除，錄製走 `script`／`mode` 的 `record` 欄位 | 04 P1.4／P1.5／P1.6、08 §4.3、P5.5 | 格式只定義一次；照舊 04 做，P5 要拆掉重做 |
| 00-R4 | **唯一的完整動詞目錄是 12**；05–08 只描述處理器行為；刪除所有「P1.2 未落地就直接改 `host/policy.py`」的退路（P2.4c、P3.5、P5.5 硬依賴 P1.2）；校準拆成 `cal`（觀察、免租約、不 drives）與 `calrun`（寫入／驅動、要租約、drives），由 `test_type_level_flags_are_uniform` 守 | 12、04 §7.4、05 §3、06 §6.3、08 §0.3 | 目標 2 的「同一層」就是這張表；散在四章就無法驗證對等 |
| 00-R5 | CLI 由目錄的 `cli` 字串與 `args` schema **自動產生**（`host/client/cli.py` 是唯一的 argparse）；不寫 `host/client/cal.py`、`modes.py`，刪通用 `send`；每個 `missing[].hint` 必須能被 parser 解析；`ladder` 是 ws 觀察動詞 `ladder.status`（client 不讀檔） | 12 §5–§6、04 P1.3、06 P3.5、08 P5.5 | agent 照主機提示打字若失敗，第一優先目標直接受損 |
| 00-R6 | agent 介面補齊：HTTP 路由進目錄（12 §4）；新增 `camera status`、`camera snap -o F.jpg`、`runs ls\|get`、`deploy`、`geom …`、`place`、`fw log [--trc]`；parity 測試涵蓋路由 | 12 §3.6、§4；13 §A4 | GUI 看得到、agent 卻拿不到的東西不能存在 |
| 00-R7 | playground 每個可操作控制項加 `data-verb="type.action"`，元素 id＝目錄的 `widget`；`tests/control_verbs.test.mjs` 掃 DOM，含負向案例 | 04 P1.6、12 §6 | 沒有掛鉤，GUI 那一半的對等測試寫不出來 |
| 00-R8 | `--hub` 預設 `dev`（127.0.0.1:8710，與現行相同），**永遠不預設 real**；連上 real 而沒有字面 `--hub real` 時租約動詞在 client 端拒絕；輸出先印 `[REAL <device> rig=… sha=…]` | 12 §5、04 P1.3 | 少打一個旗標就驅動真機，正是 ADR-01 拒絕方案 D 的那類人因錯誤 |
| 00-R9 | `/api/simulate` 只在 sim 掛（`host/server.py:114` 現在對 real 也掛，`host/simulate.py:75` 在行程內建 MuJoCo）；`/api/place` 留行程內（約 0.1 ms）但量 lateness；`inspect` 已在 worker | 13 §A2（P1.5b）、12 §4 | 唯一沒設閘、又可能讓真機在 Enable 時因 GIL 被搶而 fault 的 CPU 來源 |
| 00-R10 | `/api/camera/stream` 只轉 camd `/stream?fps=10&w=640`，最多 2 個客戶端；P3.10 驗收：兩分頁看串流時 tick p99 增加 ≤ 10 %，否則退成 `/snap` 輪詢 | 06 P3.2b、P3.10 | 串流與 800 Hz tick 在同一行程，不能拿真機安全換畫面 |
| 00-R11 | 相機擁有者檔 `~/sp2-state/run/camera.owner`；camd 活著時 `usb:` 開啟一律拒絕並點名；`vision/snap`、`vision/latency` 標 lab；延遲從 camd tap 量 | 13 §A9（P3.2c）、06 P3.3／P3.10、11 §2.O | 「每個資源一個擁有者」不能只停在文件上 |
| 00-R12 | 序列埠的所有第二開啟者都先 `owner.read()`：`bench/fwlog.py`、bridge 類 bench 工具、`ident/camlatency.py`；`ident/live.py` 的 `record_can` 刪除，改 `calrun.record{step:"can"}` | 13 §A3、04 P1.9 | 否則切換後變成無法解釋的 EBUSY，或成為第二擁有者 |
| 00-R13 | bring-up 12 步都經 hub 錄製：`calrun.record{step}` → `sp2.tape/1` → `Run.from_tape` → `ident/step_*.py`；**P4.3b、P4.3d 移到 P3.5 之前、進關鍵路徑**；`--analyse` 不存在，用 `--real` | 13 §B（P3.5c）、07 P4.3b、06、08 P5.8 | 校準是使用者強調的重點；沒有這條路，S1–S5 永遠到不了 |
| 00-R14 | 影子與 sim hub 可選 `calibrated` plant（`Applied.plant()`，`ident/apply.py:125-127`）；hello `calibratedSim`；floor 依 plant 版本分記；`ident.validate --real` 定為離線擬真度閘，經 `calrun.step.run{step:"validate"}` | 13 §A8（P2.10）、11 §2.O | 只對標稱模型量殘差，會把模型誤差誤當 drift（記憶 virtual-machine-fidelity） |
| 00-R15 | 每服務一條 symlink 的代價：pill 並列兩個 hub 的 sha，不同就警告；影子記兩邊 sha；部署閘預設拒絕 real 比 sim 新；容許幅度＝**U16** | 07 §13 第 6 項、13 §A7 | 版本不同時兩邊不是同一系統 |
| 00-R16 | `agentArm`：只能由 GUI（同源 `Origin`＋`role:"gui"`＋二段確認＋可見分頁）武裝 ≤ 30 min；kind=real 時 agent 的租約動詞未武裝即拒（`agent_not_armed`）；`power stop`、`stopScript`、觀察類永遠免；武裝事件進 tape | 13 §A5（P1.11）、12、10 U12 | 安全閘應在系統裡，不在 prompt 裡；也讓第一優先目標在使用者授權下安全成立 |
| 00-R17 | host 致命錯誤：先 stop 驅動器、廣播 `fatal`、`exit(75)` 交 launchd 重啟（開機一律煞車）；沒有裝置不是 fatal；plist 一律 `KeepAlive{SuccessfulExit=false}`，`ThrottleInterval` real 30、sim／camd 10 | 13 §A6（P1.12）、07 P4.2b | 使用者與 agent 都不該需要 ssh 跑 launchctl 才能恢復 |
| 00-R18 | machine pill 顯示連線生命週期（`REAL · connected`／`link down (why)`／`no device`／`EMU`／`SIM`）與另一個 hub 的連結；裝置以 USB 序號解析（`SP2_MACHINE=real:sn:<SN>`）；單／雙網址＝**U15** | 13 §A7（P1.13）、04 P1.6 | 目標 4 要求清楚的「已連上真機」狀態；`/dev/cu.*` 依 USB 埠位置而變 |
| 00-R19 | P1.8 **停用而非移植** 8740 消費者：刪 camd `legs_status`、刪 boardrun／skipwatch／skiplanding 的網路路徑，入口 `SystemExit("disabled until P3.6 (U14)")`；E4 的前置改為 P1.7＋10-C5 | 04 P1.8、11 E4 | 否則 P1.8 永遠過不了自己的 `:8740` grep 驗收，且與 E4 互鎖 |
| 00-R20 | `web/control/main.js`（300 行）只有一次預拆：P1.0（M0，只搬、行為不變）；P2.1、P1.6 都依賴它；05 的另一套抽法作廢 | 13 §A1、05 §3 | 兩種拆法會在熱檔互撞，`tests/test_repo_rules.py:41-51` 會擋 |
| 00-R21 | 環境與部署名稱的唯一規格是 07 §8：`~/sp2-state/env/<svc>.env`；變數 `SP2_MACHINE`（唯一，`machsel.server_cli` 只讀它）、`SP2_RIG`、`SP2_SHADOW`、`SP2_ALLOW`、`SP2_STATE_DIR`；不設 `SP2_CALIBRATION`（只留作測試覆寫，`host/cal/calib.py:142`）；指令 `deploy-felix.sh <svc> <sha\|main>`、`install.sh <svc>` | 02 ADR-09、04 P1.10、07 §8.1 | 切換日在使用者在場、時間有限的窗口照錯名稱操作代價最高 |
| 00-R22 | rig 名稱定為 `crank-level`（照實命名）：線路值、`SP2_RIG`、套件 `host/crankrig/`、常數 `CRANK`、測試 `test_crankrig_emu.py` | 全資料夾（已替換） | rig 名是線路值、env 值和套件名，之後再改就是第二次搬遷 |
| 00-R23 | 去除命名重載：`verbs.kinds()`→`message_types()`；`host/readiness.py`→`host/safety/modegate.py`（避開既有 `host/ready.py`）；`ready` 動詞→`readiness.get`；`legsrig/limits.py`→`crankrig/crankmap.py`（避開 `host/limits.py`、`space/limits.py`）；錄製統計只叫 `tapestat` | 全資料夾（已替換） | 同一個詞多種意思就會誤用（目標 6） |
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
| [`07-p4-records-deploy-docs.md`](07-p4-records-deploy-docs.md) | P4：`core/paths.py`＋`endpoints.json`、部署工具與 launchd 範本、`sp2.tape/1`、回放、資料遷移、刪孤兒、文件重寫 |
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
| **M0 前置**（全部平行） | 10-X1 `tests/test_single_source.py` ∥ P5.0 `simhash --mode` ∥ P4.1a `core/paths.py`＋`endpoints.json`（camd loopback）∥ P4.3a hw-console 原子寫入＋升 pin ∥ P4.7 bench 衛生 ∥ **P1.0 `main.js` 預拆 → P2.1** | lint、test:changed 綠；記下四個基準 digest |
| **M1 校準** | P0.1 → P0.2 → P0.4 → P0.5 → P0.6 → P0.3；P0.7 在 felix `--dry` | 09 EA-P0 |
| **M2 擁有者與部署** | **Lane A**：P1.1 → P1.2 → P1.3 → P1.4 → P1.5 → P1.5b → P1.6 → P1.7（需 M1）→ P1.8 → P1.9 → P1.9b → P1.11 → P1.12 → P1.13 ∥ **Lane C**：P4.1b → P4.1c → P4.2a → P4.2b → P4.2c → P4.2d → **P4.2e（stamp-day lane 一綠就收割）** ∥ **Lane R**：P4.3b →（等 Lane D 的 P2.2）→ P4.3d | EA-P1、EA-RC；sim 服務 main ≥ 24 h |
| **M3 切換**（agent 執行，2026-11-29 使用者改定） | P1.10，依 10 §4 runbook（H1–H5）；需 Lane A、Lane C、收割好的 108.6 assets、U1、U13 | 穩定 7 天 |
| **M4 影子與視覺** | **Lane D**：P2.2 → P2.3 → P2.4a → P2.4b → P2.4c → P2.6 → P2.5 → P2.7 →（P3.9 後）P2.10 → H-P2／P2.9 ∥ **Lane E**：P3.1 → P3.2a → P3.2b → P3.2c → P3.3 → P3.4 → P3.9 → P3.5a → P3.5b → **P3.5c(a–c)**（需 Lane R）→ P3.6 → P3.7 → P3.8 → P3.10（使用者在場） | EA-P2、EA-P3；H-P2、H-P3-* |
| **M5 記錄** | P4.3c → P4.3e → P4.3f → P4.4（M3＋7 天後）→ P4.5（註冊表上線）→ P4.6 | EA-P4；`test_no_orphan_entrypoints` 綠 |
| **M6 模式** | **Lane F 提早（sim 半邊，從 M0 起）**：P5.1 sim ∥ P5.3 ∥ P5.6a。之後 P5.2 → P5.4 → P5.5 → P5.6b → P3.5c(d) → H-S1 → H-S2 → P5.7 → H-S3…S5 → P5.8 → P5.9 → P3.11（受閘） | 各階 EA-P5-Sk；`KNOWN = {}` |
| **stamp day**（使用者宣布時） | 13 §C 的 SD1–SD8 | `closure-guard --stamp-day`、四個 digest 的變化逐項有理由 |

**熱檔擁有順序**（10 §8.3，已更新）：`web/control/main.js` P1.0 → P2.1 → P1.6 → P2.5；`host/served/reallive.py` P1.3 → P1.7（一次拆成 `realrig`／`realstops`／`realdrive`，10-C9）→ P1.11 → P2.4c → P3.7 → P5.2／P5.4；`host/served/realcmd.py` P1.2 → P1.3 → P1.4 → P1.7 → P1.9b → P1.11 → P2.4c → P3.5 → P5.5；`host/verbtable.py` P1.2 建立，之後各步只追加列；`host/server.py` P1.3 → P1.5b → P1.12 → P3.2b；`host/served/realrecord.py` P1.8（import 瘦身，10-C10）→ P2.2 → P4.3d → P5.5（11-C12）。

**關鍵路徑**：M0 → P0.1／P0.2／P0.4 → P1.1…P1.13 ∥ P4.2a…P4.2e → [U1、U13] → **P1.14a–c（必做）** → P1.10 → P1.14d → P4.3b／P4.3d → P3.4、P3.9、P3.5a–c、P3.6、P3.10 → P5.2、P5.4、P5.5 → H-S1。Lane D 與 Lane F 不在關鍵路徑上，應在 M3 之前把純邏輯與 emu 部分合併完，讓切換之後只剩硬體閘。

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
| 6 | 校準整合 | `~/sp2-state/calibration.json` 只經 `calstore` 寫（`git grep` 寫檔點只剩 `host/cal/calstore.py`）；12 個 bring-up 步驟都有 `calrun.record` 路徑並在 emu 判 `done`；`calrun.zero.apply` 是唯一 rezero 入口；視覺擬合（lens、board）進 store 且 `cal status` 顯示 |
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
- `f0dc8ad8`：`host/link/linkwatch.py`＋HEALTH 帶 reset cause／uptime，fault 時凍結現場（health 時序、`g474_boot`、`fault_snapshot`、raw segment 以 hard link 釘住）。**屬 P4 錄製／診斷層**：P4.3 的 tape 與 13 的 `fw log` 觀察動詞要讀它，不另做第二份 fault 記錄。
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

## 13. 進度與偏離帳（每完成一步回來更新；最後更新 2026-12-01 01:xx）

**狀態**（✓ 在 main；◐ 在分支等閘；… 進行中；⏸ 等前置）
| 里程碑 | 狀態 |
|---|---|
| M0 | ✓ 10-X1、P4.1a、P4.7、P1.0、P2.1；◐ P4.3a、P5.0、P5.1、P5.6a、P5.3a/b（`claude/busy-fermat-62f02b`，等 simhash 證據 ⇐ assets） |
| M1 | ◐ P0.1、P0.2、P0.4、P0.5、P0.6（`worktree-unify-u1-u3`，P0.6＝50f5c9dc，步驟閘依 X14）、P0.3、P0.7 ✓；04:4x P0 branch rebase 到 origin/main（4 處衝突：test_real_no_sim_imports 模組聯集、bringup.md／hostcalib 取 main 的 13 §A3 `can` 加 P0.4 sign-off、linksup 兩條件並存；lint／closure 綠，339d3ba7，純測試 168/168）；**P0.8 ✓ 2a79f13d**（`host/safety/lastpose.py` Keeper：housekeeping 寫入看連續樣本、停機補寫、開機 seed 在 await_ready 後；emu 加 `fault <leg> turn <k>`／`restart` 注入；77 passed --noconftest）。偏差：last_pose 不在 CalStore 內，rezero commit 後才 seed，中間崩潰＝frame 不符→fail closed（安全方向，接受）。**P0 程式碼完成**（＋9869dc4a test_single_source KNOWN：TURN、calibration_sha 已單一來源，Lane D 發現）；⏸ 整體寬閘＋ff main ⇐ j6；最終 P0 寬閘 ⏸ j6 assets；P0.8 純邏輯與韌體 ✓，接線 ⏸ P0 |
| M2 Lane A | **09:0x** 拔插 ✓ 184fbd04（Unplug 觀察者：埠消失→`RealLive.demote` 到 absent＋Relink，新路徑回來時 adopt 並 hold；felix 41/41）。Lane A 閒置 ⇐ j6、M0-F 進 main。註：埠已消失時 close(stop) 送不到驅動器，斷線時的物理安全靠韌體自身的 silence 處理（R38），不是 host。**08:5x P1 程式完成**：P1.13 ✓ 0700d9be（`host/absent.py` 無裝置 session、`host/link/relink.py` 1/2/4/5 s 重試、`RealLive.adopt`；缺席時動作動詞以 `no_device` 拒絕；felix 74/74）。⏸ j6：test_realdiag_emu、test_crankrig_turn_emu、test_g474c_admit、link states 的 pty 變體。補做：link_down 且埠消失→併入 absent＋relink（USB 重列舉）。j6 後且 M0-F 進 main：P5.1 真機半邊（`from_real`、刪 realsession MODES／set_mode／_balance、tilt_cap 統一）歸 Lane A。**08:2x** P1.9b ✓ f783941c（`RealMachine.diag()`：串流中／無 link／忙碌即拒，pump 鎖內讀 `LOG!` 至「LOG end」、finally 恢復；`host/served/realdiag.py` 分離文字與 frame；動詞 `fw.log`；板編譯 ✓；純 70 pass；emu 2 個 ⇐ j6；admit envelope 確認為 stale assets：lo_c −2.634 vs −2.370）。P1.13 裁決：U15 已定（B 雙網址），不等；hub 永遠有 session——裝置缺席／斷線時保持 disconnected session，低頻 frame 帶 `machine.link`，sn 重解析 backoff 1→5 s，所有動作動詞以 `no_device`／`link_down` 拒絕；不改 hwc。**08:1x** X18 乾淨重跑：1361754c 板編譯 ✓、g474c 124/125；e75167fd 圈數測試，純閘 133/133。G-E1 圈數＝已解：q 由韌體（fw_turn.c、ORIGIN k）帶整圈、連續，engine 不折疊（折疊反而造成 22.5° 跳），Keeper 只判連續；emu `fault turn` 變體 ⇐ j6，斷言連續性 hold 觸發。**08:0x** rebase 到 c0330828 → 1361754c：c1 ✓ c8b21f04（LOG! 文字與 console ring 進 `core/fw_diag`）、c2 ✓ 8d119aa2（emu LOG! 由 core 產生，`host/link/fwdiag.py`）、P1.7b 掛載 ✓ 1361754c（legs 卡）；felix 純閘 132/132、板子 pio 兩 env 編譯過；g474c 124/125（admit envelope，疑 stale assets，j6 後重驗）。TRC! 延到 P1.10 後；下一步 P1.9b（`RealMachine.diag()` 只在無串流時、鎖內暫停 reader）→ P1.13 其餘。P1.10 加一項：首次實機 LOG! 存成 fixture 對照 parser。**07:4x** rebase 到 P0（須再到 c0330828）：a ✓ f9d598e0（import 乾淨；執行時 MuJoCo＝SD10 bd66bc1e）、P1.4b ✓＋P1.13 部分 c3d2e851、P1.7b 模組 ✓ 9536f12e（PLAN／ztool 等 U7）。裁決 c＝韌體內切縫：LOG!／TRC! 文字與 console ring 移進 HAL-free `core/`，board 與 emu 各自填 `struct fw_diag`（不依賴 PlatformIO HAL、不 vendor）→ P1.9b。**11-29 08:0x**：P1.7a ✓ 59dcb1b4（crankrig engine/loop/verbs/recover/run、calverbs、realrig.attach）、P1.8 刪除 ✓ ed9772e8（Q10 as_pose→`host/poseio.py`）；felix 純閘 119/124，5 fail 中 4 個早於分支→P0 修 c0330828（/api/deploy 入 ROUTES、calcli 為唯一另一個子命令建構者）、1 個 X2。裁決：P1.7b 先做與版面無關的模組，workspace 切換等 U7；P1.9b emu 編入真韌體 console、sim_app 只給位元組傳輸；hostframe→MuJoCo＝SD10（下個 stamp day）。舊記錄：P1.7 ✓ 分支 `p1-7-realsplit` b32ee4ea（疊在 P0；realrig／realstops／realdrive 拆分＋crankmap 改名；felix 15 pass／30 fail／8 err 據報全為 X2，待逐條核）；P1.8 realrecord 瘦身 5c500666；P1.7 稽核 30 fail／8 err 全 X2、無回歸。決定（07:3x）：hostframe 的 mujoco 鏈在 closure 內→real 路徑延後 import、SD 項；fw.log 在 sim HAL 照實機實作 console history（模擬即實機）；順序 a→c→P1.7 part 2 crankrig→P1.8 刪除→P1.4b→P1.13 其餘→P1.9b；P0 進 main 後才合；✓ P1.1a、P1.2、P1.3/3b、P1.4a、P1.5、P1.5b、P1.6、P1.8a、P1.9、P1.11、P1.12、P1.13a、ident 測試（7d205d00）；⏸ P1.7、P1.8 其餘、P1.9b（⇐ P0） |
| M2 Lane C | ◐ P4.1b、P4.1c、P4.2a、P4.2b、P4.2e、X2 閘檢查已合併（`53814b0e`，11-29 03:1x）；P4.2c／P4.2d sim 部署 ⏸ j6 assets（X2 檢查在 assets 落地前讓 test:changed 失敗，屬預期） |
| M4 Lane D | **07:5x** P2.4c 主體 ◐ `lane-d-p24c`（68592988 feed／frame.shadow／shadow 動詞、7bc1b79e 接線；疊在 Lane A 9536f12e；早於熱檔順序完成→X17）；floor／emu 測試／ABAB ⏸ j6；下一步 P4.3c→e→f。舊記錄：✓ P2.2a、P2.3、P2.4a、P2.4b；⏸ P2.4c（⇐ P1.7） |
| 韌體 | ✓ 轉圈連續性（wire rev 2）、R38（553d73ba、78b99503）；燒錄 ⏸ P1.10 |
| stamp day A | **19:2x** felix 預檢少了 space（X66）→ j27 改在雲端跑（batch 110845Z，19:09 開始），build 已 17.5 分，接著 space → constrain → probe。 **18:4x** 4dddd12f build 18:40 才真正開始跑（之前在佇列卡了 17 分，X65；改成 `-m 5 1`）。 **18:2x** 根因修正 4dddd12f（切割面放在縫隙內 0.02 mm，不貼牆面）；全量 build＋constrain＋probe 已在 felix 排隊，等前面的 stampa_clean 讓出記憶體。 **18:0x** 新程式（182613fd＋，manifold3d 切割＋`uncovered()`）felix 全量 build 818c812a 失敗：切割後清理讓一半變成不封閉（3230 mm³，`_clean` 依設計擋下），probe 作廢；X56 靜態定位：三個 probe 姿態 0 代理接觸，質心對齊 2–3 mm，還沒重現 probe 的重疊；逐零件清理檢查在 felix 跑；j27 未排。X25 已 cherry-pick（3fba4eaa，X60）。 **12:3x** X50 分類：等式殘差 ≤ 0.058 mm（不是柔度）；網格只碰到、不互穿；(a) leg3×leg4＝代理外凸 ~2 mm（cut hull 漏過胖檢查）→ 拆凸塊，j23 清掉；新列 leg0×leg1 clamp_b 同類；(b) 頂板拆成球用的精確盤＋leg 用的 PAD 代理。批次 a98574ef：胖檢查改涵蓋所有代理、判準改為代理到網格的單向 Hausdorff ≤ PAD+TOL → j24（X52：外凸改為警告；13:0x 第一次跑到 10 min 箱子消失，batch 自動重排、開箱中）。合併列車：X51 修完；run 22 第 1–6 步全綠（第 6 步合併 550a08c8＝`origin/train-step6`；main 上 accept 兩檔補進 entrypoints 登記 1d8c8366），第 7 步 sd10-on-train 由雲端 lane 把它自己的 2 個 commit rebase 到 train-step6 → run 23 為 stamp 前最後一次。**13:4x** j24 剩相鄰腿 crank_yoke × clamp_b 3 列；CoACD 掃描與主軸切都降不到 5 mm 以下（X54）→ 13:5x 根因在量尺（內部介面面被當外凸，X54）→ 量尺已修；平面切整類 24 件過（cf04c75a）→ 15:3x j25 失敗（trimesh 平面切蓋面在 linux 需要 networkx，沒宣告；felix 環境剛好有）→ 79f7073a 補宣告 → j26 進了 stamp 工作樹自己的佇列，而 runner 已退出，空等 4 分鐘 → 協調者起 runner（c8g.8xlarge），**15:38 j26 開跑**；16:05 被箱子的 needrestart 殺掉後從頭重跑（X55），16:38 跑完（exit 0）→ 探測不乾淨（X56：leg_5 clamp_a 代理覆蓋缺口＋原 3 列不變）→ felix 修正中；之後 stamp 工作只用這一個佇列 |
| Lane R（由 Lane D session 兼任） | **08:0x** P4.3e ✓ 3426e878（`host/tapes/tape_export.py`；10 個 felix tape/0 通過 hwc check）、P4.3f ✓ b6acbdca（`web/replay/kinds.js`、`compare.js` `?vs=`；node 11/11；截圖 docs/process/415、416）；⏸ emu／大小／延遲 ⇐ j6，`?vs=` 重載 ⇐ P4.3a。Lane D 試接 P5.6b：只有 server prestart 可做（`p5-6b` be98d330，停放不合併：`--camera` 無 `none` 值，條件恆真）；其餘依賴 P5.1 真機半邊 `modectx.from_real`（未寫）與 P5.5 的 `realmodes`（⇐ P1.10）→ **P5.6b 移到 P5.5 之後**（X20）。Lane D 等 j6 → P2.4c 其餘。**08:2x** P4.3c ✓ 19968c48（tapestat 收攏、gap 只剩 CLI、replay 帶 replay_of；command 保留末樣本→新 cmd 雜湊不同，felix 無存 cmd_sha1 故無破壞；felix 69 pass；G-E1 0.0°／2353 ticks，但該 run 沒跨圈→Lane A 補 emu 跨圈測試確認 engine.theta 含圈數）；… P4.3e→f。舊記錄：P4.3b ✓ c1a761ba（felix 58/58）；… P4.3d，疊在 p1-7-realsplit；之後 Lane D 回 P2.4c |
| Lane E（由 turn-continuity session 兼任） | **09:1x** SD11 space 重用 ✓ 2e00a38c（`tools/space_reuse.py`：key＝實際 space_signature＋space 階段 import closure＋cad＋uv.lock；命中即還原產物、標 reused；felix 9 pass；j6 輸入重算得 7b27f22c）。與 ② 併在 `x13-build-cache`，X2 閘解除後一起合；合併後第一次完整 assets 實證 space 被 reused。**08:3x** SD11 ② 驗收 ✓（`stamp-x13-space` 93ff0ac2、06d8c3cd：felix 建置 miss→存 S3 key 251b35e1，box 同 sha 命中、3 分、156 檔 sha256 全同）；待補：key 的程式部分改以建置入口的 import closure 計（非 `twin/*.py`），不在 closure 內則另切分支正常合 main；… ① py-spy 於 box。**08:5x** X8 ✓ 進 main；… SD11 於 `stamp-x13-space`。**08:3x** P3.3 felix 暫定 44/47（3＝X2）；P3 剩餘皆 ⇐ P1.10 → 改派 X8（雲端閘排隊 >10 分改送 felix）→ SD11（space 平行、mesh_key 以輸入定址，分支 `stamp-x13-space`，下個 stamp day 合）。**08:1x** P3.3 ✓ 15bf4799（RemoteSensor、clockmap.Anchor、`--camera camd`；乾淨 sha 上 felix 跑中，經樹外 X2 wrapper＝暫定，j6 後無 wrapper 重跑才算）。**08:0x** P3.2c ✓ 90527afc（`vision/camowner.py`、open_source 拒絕、snap／latency 標 lab、test_camera_owner）；P3.2b 漏檔修 1e03c59b（X18）；P3.3 已實作待 felix。偏差：listener regex 屬 07 P4.5（尚未存在）→ P4.5 實作時照 13 §A9 步驟 3 加入；P3.10 延遲量測改為 `vision.remote --probe`（P3.3，讀 camd 的 ready−t），不開第二相機行程。舊記錄：**07:3x** P3.2b ✓ 32b9b733（`origin/lane-e-p3`：camd UDS 訂閱、`host/camera/camproxy.py` 三條路由、§6.5 修正；felix 全綠，2 個 base 失敗已由 P0 c0330828 修）；下一步 P3.2c（13 §A9，第二個相機擁有者）→ P3.3。舊記錄：P3.1 ✓ 41f3cb64；… P3.2a→P3.3，疊在 p1-7-realsplit；P3.4 起 ⇐ P1.10 |
| scripts-motion（Master，使用者核准重建） | ◐ 分支 `scripts-motion` 1e425c02（疊在 Lane A 9536f12e）：`host/scriptgen.py`（wave／brown／chirp）、`realscripts` 泛化（KINDS／build／params）、單一速度規則 `scriptgen.speed`（最快曲柄 ≤ min(vmax, plan budget w_max)，生成式預設 250 deg/s、excite 用上限＝行為不變；超速沿原路徑放慢而非拒絕）、certify worker 回 {bad, peak, cap, k}；純測試 4/4，emu 測試 ⏸ j6。**合併順序**：P0 → Lane A → Lane D p24c → scripts-motion（皆動 realcmd：後者 rebase 一次解衝突）→ Lane E、lane-r-tape。前身 motion/ 已撤回 65b2ad37 |
| 運動控制（[`16`](16-motion-control.md)，使用者目標經 Master） | **23:2x 使用者改方向**：目標＝一套數位孿生（離散 move/script、連續 stream、可插換控制模型），其餘大幅刪除（記憶 goal-digital-twin-core）；雲端凍結（上限＝已花 $75.16）；刪除批次 A `prune-a` 92f2ebd1（−39.7k 行：rl、design、bench 實驗台、研究腳本），tag `pre-prune-2026-11-29`；B＝Catch/Return/Rally 出 host、C＝stamp/closure/雲端改為輸入雜湊重算，都在列車上 main 後；stamp 這次在 felix 跑（build 中，contacts 照跑）。 **23:1x** stamp：X72 checker 修正後重跑 contacts，抓到相鄰腿 crank_yoke/clamp_b 互穿約 2.4 mm（代理缺口）→ stamp-day-a 修；列車與 P1.14 的 emu/sim 閘仍等「assets stamped」。 **22:2x** P1.14b2：腳本執行器只剩一個（c841e5a9）；平台實機 stream 經唯一的 stream 動詞接上 budget 表（3688363b、72e42162）；剩 stamp-engine（Lane A 進行中）、real* 收斂（Lane C，排在 Lane A 之後）；j27 space ✓（serial reseed 尾段使 32 核只用 1 核，記為下一個 stamp day 的效能項），現在 8/10。 **21:4x** P1.14b2：每個動詞一個處理器（sim／emu／real × 兩個 rig 為後端）——move（speed＝rig budget 的份額，915391ad）、script 4273cc7d、stream e8f166fb、power 98182a6a；P1.14c 相機來源 ✓ `p1-14c-camera` c6d58bbe；P1.14f ✓ `p1-14f`（一個序列埠開啟者、bench console 退役、守衛 ac283c35）；P1.14g／h ✓ `p1-14g-registry`（守衛 27 綠／13 strict-xfail 各附列號）；平台實機 stream 的 budget 表 ◐ `p1-14budget` 19ae8757（誤差上界等 stamp，在 felix 量）；剩 stamp-engine、real* 收斂、emu／sim 閘（等 j27，space 3/10 7,653 s）。 **21:0x** P1.14：e ✓ 稽核（19-one-implementation.md，39 項，c5b96b10，D1–D4 已裁定，新列 f→Lane C、g→Lane D、h→下個 stamp day X71）；a ✓ `p114a-accel` 05408d00（腳本認證／way home／每 tick 偵測器共用 `accel_bound.within`）；b2 ◐ Lane A：一個 Refused、一個 StreamFilter（FOLLOW_* 刪）、一個 ladder、一個腳本時鐘、一個 power 處理器（b2a3c47f）；引擎／move 規劃器／min_jerk 走 stamp-day 分支（X69 擴充）；X70：crankrig 定義數是被改名滿足的代理指標，改為逐角色驗收；平台實機 stream 用 StreamBudget 產生的 budget 表（stamp 項）；emu／sim 閘等 stamp（j27 space 3/10 進行中）。 **20:0x** P1.14：b／c ✓ `p1-14b-legs` 096eed4f（host/legs 退役、fold_zero 經 calrun.zero.apply）；協調者驗出 crankrig 仍是第二個運動堆疊 → P1.14b2（52cc0a72）◐ e17f6d5e（min_jerk 只剩 plan.py、限制成資料、crank 移動經 accel_bound.within）；接著 Engine→Host mode（RealRunner 單一 tick）、動詞改名 move／script／stream／power.recover、腳本表合一（Lane A 一手包頁面）；emu 閘等 stamp；Lane D 稽核 P1.14e 進行中；平台斷電。 **19:5x** 使用者「這份一定要處理」：**P1.14（必做，04 §8）** legsd 完全收攏到 host.server——a 單一加速度規則（Lane E）∥ b 運動模型併入（Lane A，P1.7／P1.8 改為硬條件）→ c 校正動詞（Lane A＋E）→ P1.10 → d 實機驗收（Master：24 個邊緣 roundtrip ≤ 2.7°、傾斜序列 ≤ 1.64°、z 脈衝 5k 相機乾淨）；legsd 的 A_LIM 副本撤回（d723dfd2），Master 已停掉所有 legsd 實機運動，實機時窗等 P1.10。 **19:4x** X68 更正：相機判定 z 脈衝 5,000 乾淨、6,000／6,500／9,500 滑（摩擦夾緊，隨機；弱腿 0／3／1）；「9,719 已驗證」只靠編碼器→作廢；使用者定上限 5,000 → legsd ✓ main 07def9d3（17-limits 第 37 列，4e4214bb）；Master 重部署 legsd 後做 step-up（只升速度，加速度 ≤ 5,000）；host.server 實機路徑的加速度檢查給 Lane E（P1.10）；emu SOF 前提不成立→不改，emu-lock-test 8fe57922 上列車。 **19:2x** X67：實機 EN／TRIP 幾乎沒在讀（只走鎖定路徑；實機沒鎖定）→ FW-next 修；X68：步階測試讓 leg 0 皮帶跳齒 29.5°（已用視覺歸零救回）→ legsd／host.server 每個取樣都限加速度（Lane E hotfix），之後每個時窗的規格都要寫最大加速度並做 skip check。 **18:4x** M8 對帳完成：差 1.5× 是本地 rig 過期（X64），Master 的數字對；z+ 在 250 超出自己的餘量；過渡 guard＝`wc-frac.json` v2（yaw+ 250 沒有 FRAC）。(c) 偵測器 ◐ `limits-envelope` b09f9879；(d) ◐ `motion-d` 0bc1b2fe（EASE 依扭矩、MIN_PEAK 13.7、SPEEDS 標 (b)）；chatter 模型和 W-C 矛盾 → 標成未驗證；X58 改成只用 ack（x47b-rtt 82a3244c）；FW-next＝PING＋0x39 電流代理（Lane A，P1.10 之後燒）；逐姿態 headroom 設計交給 Lane C（下一個 stamp 日）；assets 新鮮度根治交給雲端 lane。 **18:2x** M8 ◐（`motion-m2a` 3f047a08）：τ 13.0 ms、殘差 0.0045°/(deg/s)；還差兩件：用共同 lag 的偏離路徑量測對照（Master 量到 z+ 7.7 mm，模型 3.6）；certificate 缺逐姿態的間隙餘量輸出（下一個 stamp 日）。`17-limits.md` ✓ d3482115：(c) 給 Lane D、timeout 給 Lane A、動作那組給 Lane E。legsd X62 已部署（launchd Interactive）。 **18:1x M3 ✓（實機，`motion-m2a` 689257f3）**：W-C 78 run，60／150／200／250 實際對規劃中位數 1.07／1.05／1.03／1.01；對齊 lag 後最大誤差中位數 0.45／1.00／1.14／1.32°（250 最大 1.71，比 roundtrip pin 2.497 低 0.8°），60–250 沒有拐點 → vmax 250 是真正生效的上限、而且達得到；250 以上沒測，沒有裕度數字。 **18:0x** M2a／vmax／M6＋scripts certify＋settle pin ◐ `motion-m2a` 642b99bf（X59 扭矩約束雙份到下個 stamp 日）；W-A／W-B 實機 ✓（17:57–18:00）：M3 在 150／200 實際對規劃 ±5%，250 未判 → W-C 已請 Master；X47／X61 ✓ `x47-perleg` 7459b18a（pins 依逐腿 lag 重算）；X58 ✓ `x47b-rtt` 3ec5140e。 **12:3x** 計畫 ✓；M1 ✓（host 路徑無整形，移動由轉矩綁住）；M7 ✓ 17f1986d（26 個動作、lag 判定）；M5 ✓ 1128032c（不採用新規劃器；M6＝只加 StreamFilter 換號煞車，Lane E 接在 M2 後）；⏸ M2a→M2→M4 ⇐ 列車上 main；M3 ⇐ SD-motion；W-M：Lane A 指令已備（未提交），等 P1.10、M2a（無 vmax 時以 dry 峰值換算每個動作的 ratio） |
| twin-core playground（11-30，Master） | **14:0x** X76 ✓ main e7ab685a、SIM＋REAL 已部署：stream 濾波器每步依守衛的算法（平台 IK 的二階差分）檢查曲柄加速度並回縮（host/safety/accel.py），60 條隨機 stream 峰值＝上限（1.000000），原本 kernel 的 \|J·a\| 只是預測、單用仍超 3.9%（速度項）；twin-core 已合併並刪除。退役 Python 韌體：測速（oscar，保持靜止）Python 0.38、C core＋MuJoCo 0.53 牆鐘秒／模擬秒（1.9× 實時）→ 不做 batch 接口，改走「SIM＝emu 機器、走實機路徑」，一次完成退役與 session 合一（retire-pyfw）。另修：lane 測試的孤兒 `sleep 0.05`（reap 未收子孫，即 X41 的 38 個來源）、被殺 run 的工作樹一小時清；flash.sh 只送 `DFU!`（bridge 已刪）；rl 群組與雲端殘留由「系統技術債分析」清。待：felix 的 SIM 改由 com.stewart2.sim（現為 twin）、補裝 com.stewart2.backup。 **13:0x** main＝7d13936c，三處同步；SIM＋REAL 部署 93c7816b。X80 已燒進 G474（46ed50b 門檻 0.5°；途中 FW_FOLLOW_SPAN 寫成運算式使 host/link/reads.py 無法解析→SIM 起不來，93c7816b 修回純數字；flash.sh 找不到 dfu-util 誤報「沒進 DFU」，7d13936c 改用 pio 的 tool-dfuutil）。X81 ✓ fdac54f5（根因：並行 felix-run 共用 FETCH_HEAD）；X82 ✓ ad5a3a64（Go 等待滑桿新姿態判定，待 SIM 部署）。X76 ◐：emu 端到端失敗的根因＝stream 濾波器只受驅動器 room 約束、不受 X68 曲柄加速度上限（emu 出現 12,744 deg/s²→host 停）；已在 kernel 加 |J·a| ≤ a_crank，剩 0.04% 超出（5,002）在量測 J 失配／J̇v 的邊際。 **12:0x** main＝4ee11ba9（refactor/integrated ff ＋ twin-core ＋ X79 ＋ X76），origin／oscar／felix 三處同步，SIM＋REAL 已部署。**REAL 5 姿態驗收通過**（CLI 6 段、GUI 5 段，≤ 0.052 mm／0.033°；process 441）。途中 X79（主導者離開時 move 被瞬停→host 死，已修）、X80（leg 1 靜默掛起、偵測門檻缺口）、X81（run.sh 快照落在 felix main）、X82（GUI Go 送舊草稿）。合併閘測試由 Master 負責（fix/post-merge-tests）。**06:3x** emu 閘綠（run m 27 passed）；SIM＋REAL 部署 b1a94a77、REAL 開 shadow；Both 視圖（`?view=both`，使用者 11-30）實機驗收截圖 process 440。途中修：U16 gate 讀不存在的 `~/deploy/sim`（a584745c，改讀 SIM hub /api/deploy）、雙生沿用比較 ghost 的 GONE 而關機不畫（f4046df8）、X78 P2.6 因 felix lane 負載永遠暫停（關機時不設閘）。待：REAL 5 姿態驗收（CLI＋GUI，動前口頭告知）、X76 Stream 重設計、X74。**05:4x** emu 閘從 10 項失敗收斂中：X75 ident HOME 抄了舊 z 30（e2edbf05）；測試讀到等待前排隊的舊 frame（frame_where）；X76 實機 Stream 從未能用（mode 閘、無 budget 表已修；表格設計 0 格有效→改牆逐目標算精確預算，下一項）；X77 守衛晚一 tick 讀 1.5×、腳本無加速度認證（a4b710b8）；Both 檢視（REAL＋shadow 並排、共用一個 console、意圖 ghost 兩台同畫，ef8e968a）；camd ✓（SSD 卡死修 ssd-env）；REAL 部署 ⏸ emu 閘（run h）。 **03:5x** 已推 a3d81e1a…d080ef9f、SIM 已部署：規劃器自己守 X68（A_LIM 100%，連續峰值、tick 讀 4986–4998）；real／emu 的 stream 與 ranges 走模擬的牆（RealWall）；Pose control（Hold｜Streaming｜Position｜Auto）、console 7→5 列、Collision 進 Calibration（Live｜Off）；校正 Manual｜Vision（VisionCal、cal.vision*，real／emu 兩 rig）；REAL 部署 ⏸ emu 測試（b2）；camd ⏸ X73；sim 既有回歸 X74；MIL 缺口：script.pause/resume、ladder.status、cal.vision 不在 sim |
| 退役 Python 韌體（SIM 改跑 emu；Master 指派，11-30） | **12-01 02:xx** ①C 送達尖峰修好（5d4d2d23）：讀只放在 F5 後回覆不會撞上的空隙（`fw_slots.c` reply_clear／next_clear）、旗標讀避開夥伴的下一拍（partner_due）、FW_STAGGER_BEAT 1.2→0.9；48 組（3 seed×16 相位）chatter 最差 712→328、spread 6.88→2.50 ms；旗標讀 15–16.5/s（原 19.5）；`test_emu_fifo` 的 11-26 停頓已無法重現，改以深度 2 的 FIFO 驗重試與年齡界。②SIM 與 REAL 共用 `~/sp2-state`（calibration.json、last_pose.json）：SIM 的 Vision Follow 會寫實機的校正檔 → SIM 改用 `~/sp2-state/sim/`（3845998b，`deploy/sp2-host.sh`）。③REAL 11-30 17:23:37Z 的 X68 停機根因：move 規劃到 A_LIM，Vision Follow 的 trim ramp 再加 RAMP_ACC 1 rad/s²（57 deg/s²），guard 讀 5,057＝5,000＋57 → host 死、launchd 重啟、平台停在 z +31.6 mm。修：`host/safety/accel.py` 把上限拆成 A_TRIM（trim 的份）與 A_PLAN＝A_LIM−A_TRIM（所有規劃、admit、認證、stream room），guard 仍讀 A_LIM（`tests/test_accel_bound.py` 重現：A_LIM 規劃＋trim 必觸發、A_PLAN 不觸發）。先前以為的 release 時「框架移位 ±12.6°」不存在：raw STATUS 從 hub 啟動到 release 不變、cal rev 54 開機載入後未改，±12.6° 就是 z +31.6 mm 的真實姿態。④`test_host_motion` full-speed move 4 顆驅動 load 1.0：不是 C 送達也不是 batched plant（步進／批次逐位元相同），是測試在 G474 開機後 0.17 s 就起步，各驅動的 tick 還在擷取（未鎖的驅動每 FW_UNLOCKED_EVERY tick 才一個 F5）；量測 seed 4：休息 0 s 1.0、0.1 s 0.90、≥0.25 s 0.70（文件值）。chatter 預算本來就是鎖定後量的（delivery REST 2 s），測試改同樣先休息。實機含意：G474 開機（hub 連線）或 tick fit 重啟後約 0.3 s 內的 move 不在預算內（實務上 Enable 遠晚於此）。`test_host_wayout` 仍失敗（2.997 vs 下界 2.984 mm，幾何，另案）。⑤G474 燒錄（02:3x，實機）：新韌體 skips 每顆 ~180/s（舊 0.3/s）→ 實機二分（52744c8e：2–4/s；52b161a4：180–215/s）→ 根因 52b161a4 的 tick 下包絡讓槽期限提前，模擬器無派送延遲看不到 → 拿掉（tick 回擬合直線），實機 skips 1.6–2/s、slips 0.1/s、f5_deferred 22.5/s（讀槽修正前 268/s）、全速 move 到位 0.05 mm；scenario／app golden 重錄，`test_emu_fifo` 深度 2 的對照已無法重現 11-26 停頓（含 mutant），改只驗板上深度 3 與 FIFO 模型存在，`tests/g474c/mutant.py` 無人用刪除。另：每次 G474 重開機，腿 0、4 的整圈依校正檔 `turns`（在哪個姿態寫的就只在那附近對），continuity 攔住 Enable，zero.apply keep_fraction 修回（rev 56、58）；`fw log` 的回覆不帶 id，host.client 讀不到 → 改回答慣例（5cb01e51）。⑥**05:5x 部署 SIM＋REAL 04023b2a**（G474 韌體＝3aa06210 的核心）：REAL 煙霧：Enable、全速 move 到位 0.06 mm、skips 1.1–1.6/s、slips ~0.1/s、無 fault，`fw log` 可讀；SIM 煙霧：[10,−5,3,4,−3,6] 到位、z 下垂 0.08 mm、SIM 狀態在 `~/sp2-state/sim`。偏離：felix 的 `deploy-felix.sh --build-assets` 被 lane 永久拒絕（6 槽＝6 GB，felix 可用 6.9 GB 扣 2 GB 下限不夠；兩個 hub＋CI 佔記憶體）→ assets 在 oscar 全跑（build 全重建 ~60 min、space ~85 min）後 `--assets-from` 部署；delivery 用直線 tick：spread 2.49 ms、peak 328（下包絡在模擬器裡也沒有改善）。⑦**06:4x Vision Follow 實機（天亮，67 角點）**：home 附近 Follow 一次增量把 leg 1 由 −0.48° 修到 −0.06°，之後六腿 ±0.1° 內不再動作（372/375 列可用）；開著 Follow 跑 5 個全速 move：無 X68、無 fault、回 home 0.04 mm（A_PLAN 生效）。**新發現**：停在 home 以外的姿態時 Follow 會追「視覺模型的姿態相依偏差」：14 次增量、單次達 ±0.9°、幾乎互相抵消（leg 4、5 淨 −0.007／0.022°）。靜止量測：home 0.03–0.08°（重複）、z +15／−10 0.28°、[10,−8,5,4,−3,6] 0.43°、[0,0,−10,0,8,−10] 0.78°（rms 0.5–0.7 px）。現行 board.model（38 stills、rms 0.65 px）以每桿長度修正 0.5–9.3 mm 吸收幾何誤差，9 mm 不是實體，表示是關節位置等運動學誤差未建模；`board-record` 只在 crank-level rig 可用，平台上無法重拍重擬。**下一步**：平台 rig 的運動學辨識（關節位置，非只桿長）＋外參重擬，目標各姿態 |e| < 0.15°；在那之前 Follow 只在 home 附近可信。⑧**07:2x 偏差地圖（24 個 CAM_POSES，靜止量測）**：有效 21 姿態 max|e| 0.36–2.34°（最大在 [−30,30,52.5,0,0,−20]，home 0.51°；rms 0.33–0.69 px，角點 62–75）。**新的未解問題**：實機兩次 `host silent for 250 ms` fault（t 5288、5841，新韌體 3aa06210 首見；前 39 個 link log 舊韌體皆無）。機制已確定：主機在 STATUS 停 > LINK_TIMEOUT 50 ms 時丟 TARGET（`realmachine.send`），G474 250 ms 沒收到就 fault；`lost: USB receive hears nothing` 是誤判（其後的 TARGET 是 G474 已在 fault 才到）。主機 tick 最長 0.70 ms、寫入無 > 35 ms 停頓、主迴圈 0 次被餓 ≥ 30 ms、USB 服務最長 2.7 ms；何者讓 STATUS 停 ~290 ms（link max_gap 0.29 s）未明。重現：41 次 move 無視覺 0 次、25 次靜止 vision-measure 0 次；兩次都在『move＋停留＋measure』序列中。 ⑨**08:2x 幾何參數辨識試點**（60 姿態：40 A-optimal 訓練、16 驗證、4 次 HOME；camd 原始角點直讀，~4 分鐘，**0 次 host-silent**，1 點在邊界被拒）：模擬中 76 參數（每腿 11＋相機 6＋標靶 4）有 66 可辨識，完整辨識的驗證誤差 0.025° rms（現行只解相機＋連桿長／零點 0.2° rms、最大 0.7–1.3°），手動 90° 不改善精度。實機驗證 median |e| 現行 0.63° → 完整辨識 0.23°，但參數不合物理（軸傾 5–9°、樞軸偏到 11 mm）、擬合撞 200 次評估上限未收斂；視覺模型底線 0.6 px（偵測雜訊 0.02 px）。 ⑩**09:xx 重複性驗證（使用者設計：5 姿態、100 次隨機往返）推翻⑨原先『傳動打滑』的判斷**：相機靜止基準 0.001–0.005°；同姿態各次間每腿 sd 0.02–0.10°，大部分由來向解釋（背隙 0.1–0.2° 峰對峰），100 次無累積漂移；大誤差可重複（k53 腿 4 −4.40±0.03°、k38 腿 1 3.92±0.06°），只有腿 3 在曲柄 ~63° 較散（sd 0.2°）。**偏離根因**：試點用最近鄰巡迴，時間與姿態相關，把姿態區域效應誤讀成『卡住一段再恢復』。→ 2–4.4° 是系統誤差，可校正；下一步：求解收斂＋鏡頭內參與機構聯合擬合，採集固定來向（或加背隙項）。 **12-01 E4 ✓**：模擬機器全面改跑 G474 的 C 韌體（`host/emu/cmachine.py` CMachine：C 核心＋`host/emu/world.py` 的驅動器與 CAN＋MuJoCo plant，行程內、可 pickle），Python 韌體退役（3f31b2b5：78 檔 −3,665 行；68486eb6：plant 核心的韌體路徑 25 檔 −1,484 行）。退役前 C 與 Python 逐位元對照（cosim 17/17、dsp 8/8）後錄每平台 golden（`tests/test_g474c_scenarios.py`、`test_g474c_app.py`、`test_g474c_dsp.py`）。delivery 改量 C（0f376dfc，REST）：chatter 典型 460、最差 712（Python 320）；C 送達下球在 3 Hz ±8° 搖擺時 37 % 的步離板跳動（Python 7 %）→ 下一項：修 C 送達的尖峰。fit_lag 在 C 上 τ 5.55 ms、增益 1.006；shadow 改 C（`ShadowMachine` 以 C 的 calib.zero 為框）；C 機的即時 RTF 1.66（Python 2.64）。伺服 P 下垂 z 0.082–0.084 mm 兩種韌體相同（plant 的性質）。**偏離**：Live 未刪，改用 CMachine（刪 Live／`sim` kind 改走 emu 列為後續）；cosim 改成 golden；`host/link/fwdiag.py`（C 韌體 LOG! 的解析器，不是 Python 韌體）被誤刪，已還原；`test_powerrules` 改對 C 核心（`FwC.force_state`）；`tools/stages.py` fw-test 改跑 scenarios。SIM 已部署 68486eb6（煙霧：enable、home 0.215 s、[10,−5,3,4,−3,6] 0.238 s 到位、z 下垂 0.08 mm、release）；REAL 8c5b5a2a。既有失敗：test_host_wayout（origin/main 亦然）、test_contacts（只在 oscar worktree 的本地 assets）。 **18:2x** Stream 效能（使用者：「也把 Stream 的效能推高」）：串流 filter ωn 25→50（rig budget 實測：落後 81→45 ms、1 Hz 增益 0.936→0.983、10 mm 階躍 90 % 158→85 ms）；ωn 50 讓 room 截住的大階躍衝過目標（30 mm 衝 9.4 mm），改用 √(2A·|e|) 逼近（ArduPilot sqrt_controller，`setpoint_kernel.shape_accel`，SHAPE 0.8 掃出）→ 各 ωn、3–100 mm 階躍皆 0 衝過，room 200 的翻轉收斂 2.5→0.82 s。已部署 SIM＋REAL d290a7fd；felix SIM 端到端實測：1 Hz ±8 mm 正弦（60 Hz 送）setpoint 落後 58 ms、增益 0.981（filter 45＋hub 約 13 ms，幀率 56 Hz 的半格 9 ms 佔大半：hub 路徑已近下限）、0.5／2 Hz 落後 58／56 ms。部署途中兩個坑已修：deploy-felix.sh 在 oscar 也照跑（在 oscar 建 ~/deploy 並在 oscar 的 lane build）→ 只准 felix；harvest-assets.sh 複製 lane 的 assets 連結而非檔案（SIM 曾經由連結服務主 checkout 的 assets）→ `cp -H`。**未量**：REAL 路徑（realwall POLL 5 ms、credit）。 **17:3x** 視覺校正實機可用（使用者：「完整做完、效能推高」）：實機上每次 Measure 都是「the plate moved」、Live 333/333 列無讀值 → 兩個時鐘 bug（X87 讀值時鐘、X88 θ 單側守衛）修好後 Live 94/102 列判定；偵測器單一閾值窗（黃昏 4.7→60 角點、白天每幀 56→19 ms）、camd 15 Hz（X89 wake 繞過速率上限）、判官子行程隨 hub 預熱（Live 首列數秒→0.10 s）、τ 存進校正檔並顯示於頁面、τ 未量時靜止列可信；main cc05f3d3 已部署 SIM＋REAL。**未做**：τ 實機量測與 Measure 重複性（17:30 後板子平均灰階 17，任何偵測器 ≤ 9 角點，需補光）、emu 視覺端到端（emu 沒有 camd 對應的偵測來源）。 **18:0x** 首次使用的卡頓移到載入畫面（X85，7c54d88a）：冷 hub 首個 Go 4.98→0.10 s、目標檢查 5.80→0.005 s、首次 stream 2.87→0.49 s；8 個 emu 測試失敗修正（5 個是本線的參數變更、2 個測試早於 X79／emu 靜止規則、1 個真 bug X86 calmarks）→ felix 逐檔 12/12；視覺串流（subagent）6 commits 已併入並部署，τ 待實機量測；SIM＋REAL b8e38f24。 **17:0x** 實機頁面（使用者回報，均已在 main 並部署 SIM＋REAL 5256a618）：Move 的 planning 由 2.85 s 降到約 0.1 s（每次 Go 重建 Dynamics＋stream filter 2.8 s → 每行程一個 planner，e473a2bd），且 REAL hub 開 session 時就啟動 certify worker（冷啟動的第一個 Go 曾花 11.75 s，其中 11.65 s 在建 worker；5256a618）；planning 依階段顯示進度（frame `certifying`）；視覺 Calibrate（calrun.vision.apply，9cefe8be）實機用過：continuity hold 由 rev 7 解除；FOV 試鏡頭列與 disturb 閒置提示移除（54de3c75、15da4c53，hwc pin d365166）。視覺串流校正由 subagent 進行中（f8e3a67e、87f558be、8cef8a5f、f8bca644）。E2–E4 未動。 **18:xx** B 完成：球動作、disturb／undisturb／stream 由模擬器的 Disturber 執行，世界資料每 1/30 s 以 EMU_WORLD 回報 f1329c0c（模擬器拆成子行程 `host/emulator.py` 與主機端 `host/emu/process.py`）。D preview（`sim.preview` 由模擬器回答，只回給發問頁面）。C reset／kind：hub 記住 session 的開啟參數（`host/opening.py` Opening，relink、unplug 共用），reset／kind 改開新模擬器並以 demote→adopt 接手、保持 hold（`host/emureset.py`；X84）。emu 閘有 3–8 項只在並行負載下失敗、單跑通過（同一份 main 程式碼），已交 Master。E1 server 的 emu 參數（`--ball`／`--booted`／`--camera`，`machsel.server_cli` 回傳 Opening；SIM 的 `--camera` 不再從 argv 挖出）；emu frame 的 rt／rtMax／behind 由模擬器量自己的節奏（Emulator.pace：rtMax＝扣掉等時鐘後的 plant 秒／牆鐘秒）。E 其餘：E2 本機 emu hub 跑 control.html 驗頁面功能 → E3 felix SIM hub 換 `--machine emu --camera emu` → E4 刪 Live／Runner／Python 韌體：實機路徑仍從 Python 韌體取常數（REST、TICK、CLEAR_WAIT、QUIET、RISE、SILENCE，改讀 `fw_cfg.h`，同 `host/link/reads.py` fw_const），shadow／delivery 用 Runner、simulate／warming 用 Live（改跑模擬器）。 **16:xx** A 共用 link 時鐘 ✓ d10b7417（`Clock(path)`：主機與模擬器同一時間，scale 改變不跳、0＝暫停）；B 暫停／倍速 ✓ 80fce7e3（`sim.pause`／`sim.timescale` 也在 emu：`host/emutime.py`，暫停時只收暫停中的 SIM 也收的指令，Stop／Release 先解除暫停；端到端量到模擬器世界隨主機暫停）。下一步：B 續（flick／push／disturb 到模擬器）→ C reset／kind → D preview → E SIM hub 換 emu、刪 Python 韌體。X83 **21:0x** E2 emu hub 假 deaf fault 根因：oscar load 80 下模擬器 step 停頓 60–190 ms，backlog STATUS 帶舊 tgt，超過 `DEAF_STALL+EMU_LAG` 0.19 s；已修：模擬器以 `Target.tag`＋單程 0.5 ms 當到達時刻、推進世界前先讀乾 pty（`Emulator._drain`）；deaf 以 `Status.now`（G474 時間）判停滯；EMU_LAG 退役（`tests/test_emu_stall_deaf.py`）。hub fatal 原因寫 stderr（先前只廣播頁面，launchd log 無字）。emu 路徑 Stream 1 Hz setpoint 落後 92 ms（30 Hz frame、負載下）。**實機（燈恢復）**：視覺 τ＝58.1±0.6 ms（381 rows，入校正檔）；靜止 Measure σ≤0.004°（10 次，範圍≤0.013°）；誤差隨姿態（落地 1.1–1.9°、home≤0.44°）＝模型／外參，非零點；真機 Stream 1 Hz setpoint 落後 106 ms、增益 0.92。新偏差：continuity 參考在 Stream 後停在運動中途、下次 Enable 被 hold（zero.apply landing 恆等 rezero 解，相機確認無整圈錯）。根因：參考的連續性以相隔 0.1 s 的 housekeeping 樣本判（< 半圈＝112°/s），2 Hz Stream 超過一次後 trail 卡住、整個 session 不再寫（stop 那次也不寫；第一輪最後寫入 21:01:24 在 1 Hz 段）→ 已修：LinkCore 逐 STATUS（1.25 ms）判重標（`jumps`），Keeper 只看兩樣本間有無 jump；home 附近短 move 被加速度 5,278>5,000 拒 → 根因：認證只取樣到 int(T·rate)，比幾個 tick 短的移動（0.03 mm、speed 1、T 6.24 ms）最後一段被切掉、讀成一 tick 停下；runtime 在 ≥T 的 tick 已站在終點 → 已修（`accel_check.ticks`，600 次 fuzz 0 超限）；Live 開著的第三輪 Stream hub 停 0.68 s → leg 3 F5 follow fault＝已知的靜默掛起（controller-g474.md：讀數凍結、無旗標；hub 的 max_gap 0.68 s 是開機以來累計，非本輪），依程序 Release 到 off。oscar load 277：另一 session 在 oscar 跑整套 pytest -n 4（felix 24 槽全空），已砍。 **21:4x E3 ✓**：felix SIM hub 改跑模擬器（`~/sp2-state/env/sim.env` SP2_MACHINE=emu、SP2_CAMERA=emu；sp2-host.sh 傳 `--camera`，link log 只留 real），SIM＋REAL 部署 688bf728。036115e5 的接收順序讓落後時鐘的模擬器一口氣追到 packet、其間不寫 uplink → SIM hub 每次 Stream 都 link lost（無 STATUS 416–477 ms，oscar 閒置也會）→ 改 inbox：每輪最多一個 CHUNK、停在下一個 packet、之間寫 uplink（688bf728）。felix emu SIM 實測：Enable 3/3、Stream 1 Hz setpoint 落後 72 ms 增益 0.982（Python SIM 58 ms；差在 30 Hz frame）、10 mm 階躍 99 % 0.20 s。另：我送了帶 `dry` 的 power enable 試探，REAL 實際被致能（未知欄位照常忽略，非 bug），已 Release；斷電後平台靠減速箱反驅摩擦停在原位、不落下。下一步 E4：SimMachine 改跑 C 韌體、刪 Python 韌體。 **23:xx 動態增量校正（使用者：「把這套動態增量校正系統全部跑通跑順」）✓ 實機**：Vision Follow（`calrun.vision.follow`，`host/camera/visiontrim.py`：Live 的可信列每 6 列取中位數、3σ 死區、曝光早於上次增量的列不算、無自設上限）＋平台 rig 的 `calrun.trim` 任何狀態可用（`host/cal/caltrim.py`：增量即刻進 host.cal、檔案寫「當下的 running zero」）。實機被外力打歪：leg 1 −18.1°，通電保持中 Follow 修回，9 s 內六腿 ±0.09°，回 pose 0 後 ±0.06°，zero.apply 併入整圈後 ±0.013°（process 446）。途中三個真 bug 已修：①host 在修正 ramp 中平台偏 > 6 mm／4° 就丟掉整份校正（SENT 移除，只在無解時丟）②trim ramp 每 tick 固定步長＋起步速度階躍，tick 抖動讀成 8,015 deg/s²，X68 停機（改依實際 dt、加速度 1 rad/s²，`host/level.py`）③caltrim 在 restart 後疊在舊 trim_pending 上（−44.5°；改寫 running zero）。host.client 的 cal／calrun 現在印回覆（Client.ask）。韌體 tick lock FW_LOST_N=3（待燒錄 G474）。 **E4 阻擋**：delivery 改量 C 韌體（b18c3f18，已 revert cdc02172）：C 的 chatter 典型 470、最差相位 896（Python 各相位 320）；成因：bench 的 50 µs 回覆抖動讓某些 G474 相位的 F5 晚一 tick（去掉抖動 896→319），且無抖動時兩個相位仍 446–482（F5 hold 3 tick 約 98 %，其餘 2／4 成對）。直接採用會讓所有 plan 速度降 ~2.8×，故先修 C 的送達（工具：scratchpad f5holds.py）再接上。test_host 兩個 SimMachine 精度測試在改動前的 main 就失敗（0.084／0.081 mm），屬 E4 範圍。 |
| M3、Lane F、M5、M6 | 未開始（⇐ P0 進 main、P1.10） |

**Session 編制與決定** → [`15-roster.md`](15-roster.md)

**偏離與根因** → [`14-deviations.md`](14-deviations.md)（X1–X43 及之後；因 00-README 已到 300 行上限而移出）
