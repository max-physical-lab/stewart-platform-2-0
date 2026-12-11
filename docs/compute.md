# 運算資源：lane、放置、felix、RTF 量測

> 由 CLAUDE.md 的〈運算資源〉展開。指令與工具清單見 [`workflow.md`](workflow.md)。

## 分工

- **oscar（M4 Air，10 核 16 GB，主力筆電）與 felix（M3 Air，8 核 16 GB，常駐）都是記憶體閘控的 lane**（使用者 2026-10-23：兩台可 24 h 全載，只要記憶體不爆）。**重工作**（`npm run space`／`assets`／`delivery`、研究掃描、未標 `timing` 的 pytest 扇出、balance 蒙地卡羅）一律 `sh tools/run.sh`（見〈放置：`tools/run.sh`〉）。要自己挑時：`sh tools/where.sh`（兩台的空槽、可用 GB、load、在跑的 lane 工作與其他吃記憶體的 process；對面連不上就說連不上，不重試），本機 `sh tools/lane.sh <n> <指令>`，felix `sh tools/felix-run.sh [-m GB] [-i 路徑] <n> <ref> '<指令>' [路徑…]`（見〈felix〉）。兩邊的 lane 都是同一支 `tools/lane.sh`：記憶體閘不只看自己的槽，也看機器真正還剩多少（RL 訓練、Claude session 這些 lane 外的 process 同樣吃記憶體）。
- **重工作只在 felix**（使用者 2026-10-29）：oscar 是使用者在用的筆電，`tools/run.sh` 從 oscar 起一律送 felix（見〈重運算只在 felix〉）。
- RTF／計時量測一律 `sh tools/rtf.sh <cmd>`（見下，等安靜機器）；`timing` 測試不在預設層（pyproject addopts 排除，#507），只在計時 lane 跑：`sh tools/rtf.sh uv run pytest -m timing <檔>`；伺服器指令永遠本機。

## `tools/lane.sh`

```
sh tools/lane.sh [-m GB] <n> <指令…>
sh tools/lane.sh --room [-m GB] <n>      # 一行判決：現在放不放得進，不啟動任何東西
```

這台的重工作 lane（npm run space／assets、模擬、診斷腳本、pytest…）。n = 它跑幾個載入模擬堆疊的 process（匯出成它的 SP2_WORKERS；pytest -n 2 算 2）；**載入模擬堆疊的 process 一律走 lane，單檔 pytest 也是**（2026-10-19 七個 agent 各在 lane 外跑 pytest -n 2，16 GB 爆掉、連 Claude 一起被殺）。複合指令包 `sh -c '…'`。

**槽數與容量**（由記憶體定）：lane 共 RAM − `SP2_LANE_RESERVE` GB（預設 4：系統與 session 留的），切成半 GB 的槽（SP2_LANE_SLOTS，預設 2·(RAM − reserve)，16 GB 的 Mac 是 24 槽；`SP2_LANE_CAP` 設了才封頂，測試用）；一個工作佔 ⌈2·n·GB⌉ 槽。GB = 每個 process 的峰值：`-m GB` 指定，否則 SP2_LANE_GB，否則看呼叫者的 checkout（$PWD）：HEAD 有 plant/visual.py 取 1（plant 不含 visual meshes；含相機的即時 session 峰值 0.66–0.73 GB，含 meshes 時 1.5–1.6 GB），否則取 3。槽 = /tmp/sp2-lane-gb/<i>.lock（lockf，崩潰或被殺即釋放），nice 10（oscar 上 19）。

**真實記憶體閘**（槽之外再加一道）：槽只數 lane 自己的工作，但機器上還有 lane 外的東西吃記憶體。一個佔 n 槽（n/2 GB）的工作，要「可用記憶體 − n/2 GB ≥ `SP2_LANE_FLOOR_GB`（預設 2）」才放行；否則留在佇列等，並只印一次原因（`lane: waiting for memory: …`）。可用記憶體是 `plat_availgb`（`tools/plat.sh`）：macOS = `vm_stat` 的 (free + inactive + speculative + purgeable) 頁 × 頁大小，Linux = `/proc/meminfo` 的 MemAvailable；測試用 `SP2_PLAT_AVAIL_GB=<GB>` 或 `SP2_PLAT_AVAIL_FILE=<檔>` 覆蓋。閘只擋新放行的工作，不動已在跑的。

**永遠放不進的請求不排隊**：可用記憶體 + 所有在跑 lane 工作的**計費** GB（`charged`，不是 RSS）仍 < n/2 GB + 下限，就連 lane 清空也放不進（只有 lane 外的記憶體釋放才可能）；這個狀態**連續** `SP2_LANE_NEVER_S`（預設 60）秒就 **exit 76**（刻意不用 75：它在 lockf 下是「槽被佔」），訊息給數字與可放得下的最大請求；等的期間先印一次 `WARNING`，外部壓力在界限內解除就照常放行（`tools/lane-mem.sh` `never_gate`）。`SP2_LANE_NEVER_S=0` 立即失敗。`lane.sh --room` 的 `fit` 多一值 **2**（= 此機永遠放不進，score = 還差的 GB）；`tools/run.sh` 把 fit 2 當「去對面」。

**lane 的退出碼 76／77／78**：76 ＝ 永遠放不進（上）；77 ＝ 磁碟低於 `SP2_LANE_DISK_FLOOR_GB`；**78 ＝ 專案 python 不能 `import hwc.ops`**（`UV_PROJECT_ENVIRONMENT` 或 checkout 的 `.venv` 缺／壞：lane 在排隊前拒絕並說「先 `uv sync`」，不會裸跑丟掉 stages 紀錄；`SP2_NO_STAGES=1` 是明說的出口）。續跑（`stages.py resume`）把原 run 的 `UV_PROJECT_ENVIRONMENT`／`UV_FROZEN`／`UV_NO_SYNC` 存在 `state/jobs` 紀錄的 `env`，relaunch 時還給它（felix-run 的 worktree 沒有 `.venv`，#464）。

**讀不到行程表**（`ps` 失敗）：有登記的工作時，lane 無法計數它們，所以**不放行**任何新工作（不盲目放行）。等待者等 `SP2_LANE_PS_WAIT_S`（預設 60）s，逾時 **exit 75**（忙碌，同 `run.sh` 的忙碌拒絕），訊息列出登記的 pid；等待期間每分鐘重印一次通知。`lane.sh --room` 對應 **fit 3**（score 99，行程表讀不到＝無法判斷），`tools/run.sh` 把它說成「process list unreadable」並排在最後。沒有登記工作時 ps 失敗不影響放行判斷。

**讀數與 `--room`**：`lane.sh --room [-m GB] <n>`（`lane-mem.sh` 的 `room_report`）用准入同一組讀數——`scan`（空槽 − 舊 lane − 超出宣告的槽）、隊首的需求（`ahead`）、`memok`（可用 − unreal − n/2 ≥ 下限、沒在換頁）——只出一行 `room <fit> <score> <p> <GB> <n> <N> <spare> <queued> <unreal> <avail> <swapping>`，不啟動任何東西、不拿鎖。`score`＝放不下時還差的 GB（槽數缺與記憶體缺取大，至少 0.1；放得下為 0；fit 3 為 99）。`fit` 0 還沒放得下、1 放得下、2 此機永遠放不進、3 行程表讀不到；這一行永遠是 12 個欄位（`nv_gap` 在每條路徑都有值）。`scan` 兩次取大（別的等待者探測鎖的瞬間會讀成被佔）。

**兩個看門狗（名字相近，動作不同）**：

| 看門狗 | 何時觸發 | 做什麼 |
|---|---|---|
| `tools/lanewatch.sh`（felix 的 launchd `com.stewart2.lanewatch`，每 1 s） | 腿通電中（G474 為 enabling／on／stopped，或任一驅動器 on）、有 run 在跑、或 real hub 不回應 | 把 lane 工作樹降為背景 QoS（`taskpolicy -b -p`）；安全後還原（`-B`）。**不停、不殺**；唯一訊號是 `--continue-stopped` 啟動時對 lane 工作送一次 `SIGCONT` |
| `lane.sh --memguard`（由 `tools/lane-mem.sh` 提供，每 lane 一個，每 10 s） | 可用記憶體 < 下限、機器在換頁、或 swap 60 s 內長 ≥ 512 MB | `SIGSTOP` 最新放行工作的行程樹；有空間就 `SIGCONT` 最老的停住工作。只碰已登記的 lane 行程樹 |

**實測記帳與記憶體看門狗**（`tools/lane-mem.sh`）：放行時的「可用記憶體」看不到事後成長（工作是放行*之後*才長大的）。**記帳**：每個在跑的工作登記 `$SP2_LANE_DIR/jobs/<lane.sh pid>`（槽數、放行時間、行程啟動時間；pid 被回收或已死的條目丟掉），每次 scan 對每個工作收 max(宣告槽, 量到的記憶體)（lane.sh 行程樹加總，折成半 GB 槽；macOS 用 `phys_footprint`，見〈放置〉）；放行後前 `SP2_LANE_RAMP_S`（60）s 的工作至少收「宣告 + `SP2_LANE_RAMP_PCT`（50）%（至少 1 槽）」——載入 numba／plant 要數十秒，RSS 一路在爬。超出宣告的槽（`over`）從空槽扣；收了但還沒真正佔用的 GB（`unreal`）從可用記憶體扣。**scan 到登記是一個臨界區**（`$SP2_LANE_DIR/admit.lock`，fd 7，perl `flock(2)`，`SP2_LANE_ADMIT_S` 5 s 拿不到下一輪再試）：沒鎖時兩個等待者各自 scan、各自通過、一起進。

**看門狗**（`lane.sh --memguard`，每個 lane 一個、自成 session、由任何工作或等待者啟動，lane 清空 `SP2_LANE_WATCH_IDLE_S` s 後退出）每 `SP2_LANE_WATCH_TICK`（10）s 讀可用記憶體、換出率（`plat_swapping`）與已用 swap（`plat_swapused`）；可用 < 下限、或機器在換頁、或 swap 在 `SP2_LANE_SWAPWIN_S`（60）s 內長了 `SP2_LANE_SWAPGROW_MB`（512）MB，就對**最近放行**的 lane 工作的整棵行程樹 SIGSTOP（兩輪，抓中途 fork 的；兩次停之間隔 `SP2_LANE_SETTLE_S`（30）s）；可用 ≥ 下限 + 要換回來的量（停住時的 RSS 減現在的 RSS，下限 0）且沒在換頁時，對**最老**的停住工作 SIGCONT；停滿 `SP2_LANE_MAXPAUSE_S`（900）後，只要可用 ≥ 下限就繼續（工作不該在不是它造成的壓力下永遠等；但可用一直低於下限時仍停著）。只停已登記的 lane.sh 行程樹，**不殺、不碰 lane 外的任何行程**；lane.sh 被 -9 殺掉而留下孤兒時，看門狗對它記錄的（pid＋啟動時間相符、仍是 stopped 的）行程 SIGCONT。`paused/<pid>` 記停了誰與原因（每個 pid 與它的啟動時間都取自同一次行程快照，讀不到就不記；放行時同一快照判斷：快照裡沒有的 pid 已經不在，啟動時間不同的是被回收的 pid，兩者都不送訊號），`sh tools/where.sh` 顯示 PAUSED 與原因；只有送了 SIGCONT 或每個記錄的 pid 都確定不在了，紀錄才會刪；記錄的 pid 還在、卻沒有記下啟動時間，無法判斷，紀錄留著、`job_resume` 回 2；`$SP2_LANE_DIR/memguard.log` 記每個動作。**對停住的工作取消**要等它被繼續才生效；**工作裡的牆鐘計時器**（`timeout`、`sleep` 倒數、heartbeat 逾時）在停住期間照走，繼續後立刻觸發，別對可能被停的工作用緊的牆鐘逾時。lane.sh、lane-mem.sh、plat.sh 任一個與主 checkout 不同就移交給主 checkout 的 lane.sh。

**排隊**：等待者依到達順序排隊（`$SP2_LANE_DIR/queue`）：最老的一等到槽就拿，較晚的只能用扣掉最老者需求後剩下的（寬工作不會被窄工作餓死）。

## 放置：`tools/run.sh`

`sh tools/run.sh [--dry] [-m GB] [-i 路徑]… [-o 路徑]… <n> <指令…>`（參數同 `lane.sh`，加輸入／輸出清單）在兩台之間放置，**felix 優先**（使用者 2026-12-02：「改盡量felix，滿了才oscar」）：

1. **felix 現在放得下 → felix**（`felix-run.sh`：已推的 commit 在 `/tmp/sp2-run-*` worktree，跑在 felix 自己的 lane 與記憶體閘）。
2. 否則**oscar 現在放得下 → oscar**（就是本機 `lane.sh`，不多印一行）。
3. 兩台都滿 → 排在 felix；只有 felix 還要釋放的 GB 比 oscar 多出 `SP2_PLACE_MARGIN_GB`（2）以上，才排 oscar。排進去就不再搬。

從 felix 起跑則兩台對調（本機先、再 oscar、再排本機）。`SP2_HEAVY_HERE` 已移除：felix 優先已取代它，設了也不影響放置。

**素材先於放置**（`tools/assets-pull.sh`）：任何放置前先判斷本 checkout 的 `web/assets`、`cad/out`（gitignored 建置產物）。過期時，felix 的副本若對本 checkout 的程式是新鮮的，就先拉過來：先只拉四個小檔判斷（leaf judge），過了才拉整份並跑 pair 檢查，暫存後才換入，本地新鮮的從不覆寫。本地新鮮就不取鎖直接返回；要拉的才在 `design/out/.assets-pull.lock` 下序列化（同一 checkout 一次只一個，等待最多 `SP2_ASSETS_PULL_WAIT_S` 秒，預設 600）；等待逾時 exit 74（對面的副本沒被判斷）。對面的副本「沒被判斷」還有另一類 exit 73：lockf 的其他錯誤（非忙碌，例如鎖檔開不了）、`$TMPDIR` 建不出標記檔（在取鎖前就檢查）、`SP2_ASSETS_PULL_WAIT_S` 不是非負整數（最先檢查，本地新鮮也拒絕）、`design/out` 或暫存目錄建不出、對面副本傳輸或解開失敗；run.sh 把 73 與 74 一樣拒絕（`--dry` 也一樣）。felix 沒有 `cad/out` 時，本機的 `cad/out` 連同 `web/assets` 一起換掉；被拿出的本機 `cad/out` 保存在 `design/out/cad-out.replaced`，較舊的一份改名為 `design/out/cad-out.replaced.<UTC 時戳>`（絕不刪除；判決行印出兩個路徑）。換入後若保存失敗，拉取不算失敗：exit 0、判決行的 WARNING 指出暫存目錄裡的 `cad/out`。兩邊都過期則本機跑，理由寫在 `--dry` 的 `place:` 行（`assets stale here`）。對面的副本新鮮、但本 checkout 有 lane 工作在跑、換不進來（exit 75）時，工作改放對面（felix 有空就跑、滿了排隊）；對面也接不了（不可送、沒回應、永遠放不下、起不來）就拒絕（exit 75，stderr 印原因），不在本機用過期素材跑。鎖等到逾時（exit 74）同樣拒絕（exit 74，`--dry` 也一樣），不跑、也不說對面沒有新鮮副本。

**怎麼讀「放得下」**：用 `lane.sh --room`（上節），不另外重造。對面則把**本 checkout 的** `lane.sh`、`lane-mem.sh`、`plat.sh` 以 tar 經 ssh 丟到它的暫存目錄執行（`SP2_LANE_MAIN=1`）。

**不搬**（本機 lane，不問對面）：`SP2_LOCAL=1`、既非 oscar 也非 felix 的機器（`plat_machine` 依 Tailscale IP）、計時／伺服指令與可能跑 `timing` 測試的 pytest（`tools/lane-pin.sh`）。**送不出去**（工作樹有未 commit 的變更——對面拿的是 commit 不是檔案；HEAD 不在任何 remote——oscar → felix 例外，felix 依 sha 向 oscar 取；`-i` 的檔案不存在）→ 排本機並說原因；對面起不來（`felix-run.sh` 在工作開始**前**失敗，以 `SP2_RUN_STARTED` 標記檔判斷）→ 本機跑一次，標記已在則絕不重跑。`SP2_PLACE=local|felix|oscar` 強制一台（對面時不退回本機：退 69）。

**遠端跑與本機跑的差別**：跑的是 HEAD commit（不是本機檔案），在同一個相對目錄；呼叫者的環境變數**不轉發**（`env FOO=1 cmd`）；gitignored 的輸入要 `-i` 才會送，`web/assets`、`cad/out` 照舊（簽名同就連到對面 main 的）；`-o`（相對 repo 根）回到 `design/out/<felix|oscar>/<短 ref>/`，不在原處。從 felix 送到 oscar（`SP2_REMOTE=oscar`）不會快轉 oscar 的 main——那是人的工作 checkout。

**記帳補一刀（macOS）**：`ps rss` 不含被壓縮的頁面（實測 footprint 1.5 GB、其中 1.3 GB 已壓縮，RSS 讀得更低）。`lane-mem.sh` 對每個行程收 max(RSS, phys_footprint)：`plat_footprint`＝`top -l 1 -stats pid,mem` 的 MEM 欄（與 `footprint(1)` 一致），一次呼叫約 0.4 s 含全部行程，由 `foot_snap` 快取 `SP2_LANE_FOOT_TTL_S`（5）s 於 `$SP2_LANE_DIR/foot.snap`。Linux 不變（RSS）；看門狗的「換回來要多少」仍用 RSS（停住的工作 footprint 不會隨壓縮下降）。測試：`tests/test_lane_place.py`（假 ssh、假 felix-run）、`tests/test_lane_room.py`。

## 續跑與登記：`stages.py jobs`／`resume`（`tools/jobrec.py`）

- 每個 pipeline run（`stages.py run NAME`，即 `npm run assets` 等）在 `$SP2_STATE_DIR/jobs/<NAME>-<sha12>-<時間>-<pid>.json` 留一份持久記錄（每個 stage 轉換寫一次）：checkout、sha、lane 請求（lane.sh 匯出 `SP2_LANE_REQUEST`）、各 stage 結果、runner 的 pid／啟動時間／開機時間。`exec` 是一次性指令，不記、不續跑。
- `uv run python tools/stages.py jobs [--json]`：全部記錄一張表（狀態、runner 是否活著、目前 stage、耗時、心跳、CPU、閒置、log）。
- `uv run python tools/stages.py resume [--dry]`：runner 已死（pid 不在或開機時間變了）且狀態 running／queued 的記錄，在原 checkout、同一 sha 下，從第一個未以 rc 0 完成的 stage 起，分離執行（lane 請求照舊）；舊記錄標 `resumed`。checkout 已換 sha 或 stages 變了 → `interrupted (stale …)`，不跑。只續跑 PIPELINES 內的名字。
- felix 每次登入時由 `com.stewart2.resume`（`deploy/launchd/com.stewart2.resume.plist.in`，RunAtLoad）跑一次 `resume`。LaunchAgent 只在使用者登入後才起；felix 設自動登入 `chenliangyu`（`defaults read /Library/Preferences/com.apple.loginwindow autoLoginUser`），所以開機後即跑。安裝：`sh deploy/install.sh resume`（felix 上由管家執行）。

## felix

felix（M3 Air 常駐機，8 核 16 GB，`chenliangyu@100.118.39.104`）是第二條 lane：與 oscar 同一支 `tools/lane.sh`（24 槽、記憶體閘），所以 RL 訓練等 lane 外的 process 也算進它的可用記憶體。即時 sim hub（Playground，:8730）常駐 felix（launchd，見 [`entrypoints.md`](entrypoints.md)）。

- `sh tools/felix-run.sh [-m GB] [-i 路徑]… <n> <ref> '<指令>' [路徑…]`（`-i`：送過去的 gitignored 輸入；`tools/run.sh` 自動呼叫它）：`<ref>` 要是 oscar 上有的 commit。felix 用它的 `oscar` remote 依 sha 取（取不到才試 origin），建 `/tmp/sp2-run-<sha>-<pid>` worktree，在那裡跑 felix main 的 `tools/lane.sh [-m GB] <n> sh -c '<指令>'`（工作的記憶體閘與槽都由 felix 自己的 lane 管），輸出即時串回，結束後把 `<路徑>` 複製回 oscar 的 `design/out/felix/<短 ref>/`（絕不覆蓋原處），worktree 與 ref 清掉。取消（INT/TERM）會殺 felix 上整個 process group。
- **工作與客戶端脫鉤（2026-12-02）**：工作在 felix 自己的 session 裡跑（`tools/felix-job.sh`，紀錄在 `~/sp2-state/runs/<id>/`：`log`、`rc`、`meta.json`），筆電睡眠、斷線、關終端（HUP）或 kill -9 都不殺它；客戶端從本機鏡像（`<git dir>/sp2-runs/<id>.log`）接著看，斷線 2→60 s 退避重連，`SP2_ATTACH_GIVEUP_S`（21600）後 exit 75。`sh tools/felix-run.sh --attach <id> [--from-start]` 從任何客戶端接回輸出、拷回路徑、清 worktree；`--jobs` 列兩台的工作（running / done rc / `lost (rerunnable)`）。**重開機會殺掉工作**（process group 隨機器消失，不寫 rc）：紀錄顯示 `lost (rerunnable)`，不自動重跑；`sh tools/felix-run.sh --rerun <id>`（或 `labctl rerun <id>`）以同一 commit、指令、輸入從頭重跑成新工作。一次性指令沒有 stage 可續，從頭重跑是唯一正確的續跑。`felix-gc.sh` 不掃仍在跑或未收的紀錄（3 天後才清），紀錄 14 天後修剪。測試：`tests/test_felix_job.py`（假 ssh 在假 HOME 跑遠端指令）。
- 每次跑之前，felix main（`~/project/max-physical-lab/stewart-platform-2-0`）乾淨且在 main 就快轉到 oscar 的 main：lane.sh 會把工作交給 main checkout 的那份，這樣 felix 的 lane 隨 main 更新。
- 建置產物：呼叫者的 `web/assets` 與 felix main 的資產簽名（`space/signature.py` 的 `assets_signature`）相同就把 run worktree 的 `web/assets`、`cad/out` 連到 felix main 的（`SP2_FELIX_ASSETS=ship` 強制改用 `tar | ssh` 傳呼叫者的：會改寫它們的工作，例如 `npm run assets`，必須這樣，否則寫進 felix main）；簽名不同就 `tar | ssh` 傳（macOS openrsync 推不過去）。venv 在 worktree 裡 `uv sync --frozen --group rl`（`felix-venv.sh ensure`，依 `uv.lock` 的 key 放在 `~/.cache/sp2-venv/<key>`）。`node_modules` 同樣依 `package-lock.json` 的 sha256 放在 `~/.cache/sp2-node/<key>`（`felix-venv.sh ensure-node`，`npm ci`，以 `node_modules/.package-lock.json` 與 `.sp2-stamp` 校驗），run worktree 的 `node_modules` 連到它，不再連 felix main 的（#367：主 checkout 的 three 版本未校驗，`web_imports` 會紅）。兩個 cache 都由 `felix-venv.sh gc` 清掉兩天未用的。
- `sh tools/felix-gc.sh [-n]`：清 felix 上 cleanup 沒到的殘留（沒人持有的 run worktree、`refs/runs/*`、舊鎖）；跑著的 run 持有 `/tmp/sp2-lock-<id>`，不會被掃。`sh tools/where.sh` 同時看兩台的空槽與可用記憶體。

## `tools/labctl.py`：agent 手動調度（2026-12-02）

- 一個指令看／控兩台（oscar、felix）的運算，JSON 輸出（非終端機或 `--json`）：`status`（RAM、load、lane 槽、排隊、執行中的 lane 工作；連不上的一台 `{reachable: false, why}`）、`jobs`（lane、stage、detached run 三來源合併，含 id、機器、stage、最後一行 log）、`log <id> [--follow]`。
- 控制一律呼叫擁有者：`run --on felix|oscar|local` = `SP2_PLACE=… sh tools/run.sh`；`pause`／`resume` = `lane.sh --pause/--resume`（手動暫停的 hold 讓 memguard 不自動續跑，`tools/lane-mem.sh` `manual_hold`）；`cancel` = `felix-job.sh cancel`、stage runner 的 tree、lane tree；`prio` 把排隊 ticket 改名為 key 0（lane.sh 每輪跟著 pid 走）；`move` 只動未開始的排隊請求（讀 ticket 裡的 cwd、GB、命令，乾跑通過才撤回、以 `SP2_PLACE` 重投）。`cloud status|submit|log|fetch|cancel|capacity` = `tools/cloud.py`（〈雲端〉）。
- 讀取：`lane.sh --report`（機器與 lane 事實，格式即 `tools/lane-mem.sh` `report` 的契約）；遠端時把 lane 四個檔 tar 過去，不需要該版 checkout。實作：`tools/labctl_hosts.py`（讀）、`tools/labctl_ctl.py`（控）、`tools/labctl.py`（CLI）；測試 `tests/test_labctl.py`。

## 雲端（手動層，2026-12-02）

- `tools/cloud.py`（`labctl cloud …` 同義）：`submit [--vcpus N] [--mem-gb G] [-o path …] -- <cmd…>`、`status [id]`、`log <id> [--follow]`、`fetch <id>`（產物回 `design/out/cloud/<id>/`）、`cancel <id>`、`capacity`。只跑「塞滿一台」的工作；飽和調度與 `run.sh` 自動放置尚未做。
- 基礎設施 `deploy/cloud/batch.yaml`（AWS Batch，Spot，`c8g`／`c7g.8xlarge`，minvCpus 0，ap-northeast-1）：`deploy/cloud/up.sh` 是唯一的部署路徑（`SP2_CLOUD_ALERT_EMAIL` 必填，為預算通知信箱）；`MaxvCpus` 是模板參數，預設 32；`down.sh` 以 `MaxvCpus=0` 部署同一個 stack 來歸零，`up.sh` 把它設回 32（`--delete` 刪 stack）。maxvCpus 的正常來源是模板；唯一的例外是花費防線的 Lambda `mpl-park-queue` 在超支時把它設成 0（帶外）。CloudFormation 不會因為 deploy 內容未變就改回去，所以解除要照下面的重新武裝步驟做，不能只重跑 `up.sh`。
- **重新武裝（花費防線觸發後，人工決定後才做）**：(1) `aws iam detach-user-policy --user-name MaxChen228 --policy-arn <mpl-spend-guard 的 ARN>`；(2) `aws batch update-job-queue --region ap-northeast-1 --job-queue mpl-cloud --state ENABLED`；(3) `SP2_CLOUD_CREDIT_BALANCE_USD=<新餘額> SP2_CLOUD_ALERT_EMAIL=… sh deploy/cloud/up.sh`（把 maxvCpus 與模板拉回一致）。部署後要刪掉舊的預算 `sp2-monthly-30usd`（`aws budgets delete-budget --account-id <id> --budget-name sp2-monthly-30usd`），它沒有 gross 量測，且其動作仍指向同一政策。
- 錢（使用者：只花 AWS credits，實付必須 0）：Spot 限定；無 NAT、LB、按需、EIP；S3 與 log 14 天過期；資源皆 `lab=max-physical-lab`。`capacity` 看月初至今 net（扣 credits）與 gross。
- **花費防線（硬，不靠人讀）**：預算 `mpl-credit-guard`（`CreditBudget`，`batch.yaml`）量 **gross**（`IncludeCredit: false`，不扣 credits），limit＝參數 `CreditBalanceUsd`（`up.sh` 要 `SP2_CLOUD_CREDIT_BALANCE_USD`，取自 Billing 主控台的剩餘 credits）。gross 花費達 `GuardThresholdPercent`（預設 90%）即 ACTUAL 觸發；FORECASTED 達 100% 也觸發。在 credits 用完前就會觸發，所以實付不會開始。觸發兩件事：(1) `BudgetsAction`（`SpendGuardActionActual`／`…Forecast`，內建 `APPLY_IAM_POLICY`）把 `mpl-spend-guard` 附到提交者（`SubmitterUserName`，預設 MaxChen228），拒絕 `batch:SubmitJob` 與 `ec2:RunInstances`；(2) 預算的 SNS 主題 `mpl-spend-alert` 觸發 Lambda `mpl-park-queue`：job queue 設 DISABLED、ComputeEnvironment `maxvCpus` 設 0、終止 SUBMITTED／PENDING／RUNNABLE 的工作（Batch 的擴充走它自己的 service-linked role，IAM 政策碰不到，所以需要這一步）。已在 RUNNING 的工作靠 attempt 時限（≤ 6 h）收尾。預算資料延遲數小時，90% 的餘裕就是為此。**Budgets 動作只會附加、不會自動解除**（`ActionType` 只有 apply）；解除要人工（下面「重新武裝」）。
- **閒置成本（量測值）**：目前 bucket 含 1 個 bundle 共 103 MB；log group 0 bytes。S3 Standard（ap-northeast-1，約 $0.025/GB-月）→ 約 $0.003/月；CloudWatch Logs 儲存（約 $0.033/GB-月）每個工作的 log 數 KB 至數 MB，14 天過期。兩者皆低於一美分/月，保留。`down.sh --delete` 後 bucket（Retain）仍在，但其物件在 14 天內過期；要歸零得手動刪 bucket。最壞情況（14 天內 10 個不同 commit 的 bundle，約 1 GB）約 $0.025/月；以 credits 支付。
- `fetch` 只在工作已結束（SUCCEEDED／FAILED）且 `runs/<id>/exit_code` 存在時成功；工作被 timeout 殺掉而沒有最後上傳時，fetch 拒絕（非零結束），不回報成功。已申報產物卻 out/ 為空也拒絕。**已申報產物缺任一個，工作以 exit 66 結束**（工作腳本在上傳 exit_code 前判定，exit_code 非零，fetch 回傳它）。部分產物的 trap 上傳尚未做：timeout 的工作目前是「大聲失敗」，不是「回收部分產物」。
- Bundle：HEAD（`git archive`）＋ `web/assets`、`cad/out`，S3 key `bundles/<sha>-<產物摘要>.tar.zst`，同一組只上傳一次；需本機 `zstd`。容器內 `uv sync --frozen` 後以 venv 為 PATH 執行 cmd，`-o` 產物與 exit code 寫回 `runs/<id>/`。
- **接受的風險**：工作角色 `mpl-batch-job` 可寫 `runs/*`，因此能覆寫別的工作的產物與 exit_code（IAM 無法指名 Batch job id）。威脅模型是意外覆寫，不是惡意工作；要堵就得改成每次嘗試一個不可猜的 run token。
- 限制：≤ 32 vCPU、≤ 60 GB、3 次嘗試（spot 收回重試；指令非零結束不重試）；每次嘗試的時限預設 3600 s（`submit --timeout-s` 可調，上限 6 h），hung 的工作到時即被 Batch 停掉。測試 `tests/test_cloud.py`（fake `aws`，不連 AWS）。

## 重運算只在 felix（使用者 2026-10-29）

oscar 是使用者在用的筆電：`tools/run.sh` 從 oscar 起先看 felix，felix 滿了才用 oscar 的 lane（見〈放置〉；使用者 2026-11-30、2026-12-02）；計時與 serving 指令從 oscar 一律送 felix（`SP2_PLACE=local` 仍可強制在 oscar 跑）；`tools/plat.sh` `plat_laneslots` 讓 oscar 的 lane 最多 `SP2_OSCAR_SLOTS`（4）槽，`SP2_OSCAR_UNCAPPED=1` 解除；`tools/lane.sh` 在 oscar 上以 nice 19（felix 10）。dirty tree 由 `tools/run.sh` 以快照 commit（追蹤＋未追蹤、不含 gitignored，`refs/sp2/snap/<pid>`，跑完刪）送過去，所以不必先 commit。計時／serving 類與可能跑 `timing` 測試的 pytest 留在本機（`tools/lane-pin.sh`，見上〈不搬〉）；要量精確 RTF 用 `sh tools/rtf.sh`。即時 sim hub 常駐 felix，優先權高於批次（Interactive vs nice 10）。

## 分片：`evals.montecarlo --shard i/k`（`space/shard.py`）

`evals.montecarlo --shard i/k`（0 ≤ i < k）只做工作清單的第 i、i+k、i+2k… 個試驗（試驗先抽完再分，k 個分片＝整個 run），寫 `montecarlo.i-of-k.json`（不畫圖、不寫 Markdown）。**合併步驟目前沒有對應工具**，分片結果要自己合。

## RTF／計時量測

- `sh tools/rtf.sh <cmd>`（獨占、不 nice、等安靜）：`lockf /tmp/sp2-rtf.lock` 全機一次一個（等待者印持有者）、以 `taskpolicy -t 0 -l 0` 要最高 QoS（nice 10 會被排到效率核，同一核心 110 µs/step 對 P 核 56）、等 load < P 核數（`--quiet-min`，預設 5 分鐘，逾時警告後照跑）、stderr 與環境記錄 load 前後與其他 sim process、固定 `SP2_LOCAL=1 SP2_WORKERS=1`。例：`sh tools/rtf.sh uv run python -m evals.fidelity`。
- 計時指令（`evals.fidelity` 取時間、`evals.record` 量 RTF）一律經 `tools/rtf.sh`，別的 CPU 會讓數字失真；`timing` 測試不進預設層（負載下會失敗的界限不能擋正常測試，#507），只在計時 lane 經 `tools/rtf.sh` 跑；伺服器指令永遠本機。

## 估時（`tools/estimate.py`，`tools/estimate_history.py`）

- 每個 stage（`stages.py` 的 run/exec，含 `npm run build／space／lag／delivery／lint`）開始前印一行 `est. ~12 min (p90 18, 9 runs on felix)`；pytest 的 header 與 `host.client` 的 cal 動詞同樣印；`lane.sh` 排隊時印 `queue: est.`；`deploy-felix.sh` 開頭印部署時間；`stages.py status` 對照估計顯示進度。
- 來源：每次跑完寫一筆 `design/out/estimates/runs/*.json`（主 checkout 的 design/out，worktree 與 felix 的 /tmp 執行都寫到那裡）；另一台的紀錄 `mirror/<peer>/` 由 `pull` 背景拉（每 15 min）。每台只寫自己跑的，不會重複計算。
- 算法：同指令（去掉 wrapper、`-n`、`-q`、repo 路徑）、同台、最近 30 次成功執行的 median 與 p90；同台不足 3 次時退到另一台，再退到同類（每個 pytest 檔案一類）並在行內註明；行內寫 `rough` 表示樣本少。
- 量測與回測：`uv run python tools/estimate.py show`（各指令的 n／median／p90）、`backtest`（每筆用它之前的紀錄預測，回報實測誤差）、`backfill`（把既有的 stage 紀錄轉成 runs，可重跑）。

## 認證走查（`space/walkcover.py`＋`space/walkbatch.py`，`SP2_WALK_THREADS`）

routine 的認證（compile 的 walk、Script 起跑的檢查：`host/safety/admission.py` `script` → `Space.first_stop`）要對軌跡的每個樣本（800 Hz，去重後 20 s ≈ 14.8 k 個）問 FAST 牆。兩個互補的省法：

**誤差球覆蓋**（使用者 2026-12-07 接受的語意）：`space/box.py`、`space/project.py` 用的引理——檢查點姿態通過半徑 E = e·2^k 的球（`ladder`：2e、4e），則每個 m(y − c) ≤ E − e 的樣本 y 自己的 e 球落在其內，不必自己檢查（m = `ball_measure`，是範數）。每 4096 個樣本一段：先規劃 4e 球（盡量多的連續樣本落在檢查點 3e 內），檢查點失敗的 span 改規劃 2e 球，兩者都蓋不到的才逐點以 e 問，且逐點被擋的由 `Space.check` 自己確認：**被擋的第一個樣本永遠不早於逐點走法的**（相等處＝逐點走法的拒絕不在任何通過的球內）。語意與逐點走法的差別（模組 docstring 寫明）：(1) 自己的 e 檢查因界太鬆會擋的樣本，若被通過的大球蓋住就放行；(2) 倚賴 e 以上的梯級，`space/climbaudit.py` 取樣審（現併入每次 `space.audit`，`--ladder-poses`）但未證明（同 `space/box.py` 的 ASSUMED）。IK 分支仍由先導（prepass：依序解每個樣本、記下每個的 `(qs, last)`，~11 µs 一個）追蹤；`speed()`／曲柄加速度檢查仍逐點。實測（oscar，負載見 PR）：中段工作空間的 sweep 14.8 k 個樣本全被 4e 球蓋住（561 個檢查點），貼牆的軌跡降回逐點成本。

**批次執行緒**：被問的姿態（檢查點或逐點）成 ≤ 64 個一塊：每塊的 numpy 膠水用「姿態」多一軸一次算完（`space/errbatch.py`），每個核心都是一次 nogil 呼叫跑完整塊（`space/walkkern.py`，呼叫 `check` 用的同一批核心），`SP2_WALK_THREADS` 個 Python 執行緒（預設＝閒置核心數，上限＝核心數）各領一塊。**不開行程**（行程各帶 ~650 MB 的引擎）、**不用 numba `parallel`**（macOS 只有 `workqueue`，不能同時進兩個平行區）；引擎的常數唯讀共用，每塊自己的 Gilbert 暫存；第一塊在呼叫的執行緒上跑（numba 從多執行緒同時首呼一個核心會 segfault）。通過＝`check` 通過的證明在 `walkbatch.py` docstring，`tests/test_walkbatch.py` 逐姿態比對判定與每個中間量的位元；走完後抽樣 `Space.check` 複查，不一致就整趟逐點重走。短於 256 個樣本、批次不接手的引擎（無網格、無誤差球、設計變體）逐點走。一個引擎同時只走一趟（`Space.first_stop` 持有引擎的鎖）。`tools/walktime.py` 量一個 routine 的走查（`--threads 0` ＝ 逐點）。
