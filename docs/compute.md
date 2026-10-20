# 運算資源：lane、雲端、RTF 量測

> 由 CLAUDE.md 的〈運算資源〉展開。指令與工具清單見 [`workflow.md`](workflow.md)。

## 分工

- **oscar** 只跑即時 `twin`（port 8710）、RTF／計時量測與輕工作，保持不被搶 CPU，所以 RTF 在這裡量才乾淨。重工作不放 oscar。
- **重工作**（`npm run space`／`assets`／`delivery`、`space.audit`、battery、研究掃描、未標 `timing` 的 pytest 扇出）一律走雲端：經 `tools/lane.sh` 自動轉發（單一工作），或經主 session 的 `tools/cloud-batch.sh` 佇列（多個工作，「開機→灌滿→關機」）。
- `SP2_LOCAL=1` 是唯一的本機 opt-out（RTF／計時量測必設：host.perf、timeline）；`timing` 測試、伺服器指令永遠本機。
- 預算：`tools/cloud-state.sh` 的 `CLOUD_DAY_BUDGET`，預設 $20／天（使用者 2026-10-20 由 5 調到 10、再到 20）；單日估算花費到上限即拒開，工作不退回本機（`SP2_ALLOW_LOCAL=1` 才在本機跑）；AWS Budgets 月預算 $30（`tools/cloud.env` 的 `CLOUD_BUDGET`）會寄信到 max970228@gmail.com。

## `tools/lane.sh`

```
sh tools/lane.sh [-m GB] <n> <指令…>
```

這台的重工作 lane（npm run space／assets、模擬、battery、診斷腳本、pytest…）：n = 它跑幾個載入模擬堆疊的 process（匯出成它的 SP2_WORKERS；pytest -n 2 算 2）；**載入模擬堆疊的 process 一律走 lane，單檔 pytest 也是**（2026-10-19 七個 agent 各在 lane 外跑 pytest -n 2，16 GB 爆掉、連 Claude 一起被殺）。複合指令包 `sh -c '…'`。

**槽數與容量**（由記憶體定）：lane 共 RAM − 6 GB，切成半 GB 的槽（SP2_LANE_SLOTS，預設 2·(RAM − 6)，但本機（無 SP2_LANE_CPU）上限 8 槽 = 4 GB，`SP2_LANE_CAP` 可改；一個工作佔 ⌈2·n·GB⌉ 槽。GB = 每個 process 的峰值：`-m GB` 指定，否則 SP2_LANE_GB，否則看呼叫者的 checkout（$PWD）：HEAD 有 balance/visual.py 取 1（plant 不含 visual meshes，含相機的即時 session 峰值 0.66–0.73 GB，含 meshes 時 1.5–1.6 GB，`footprint` 量），否則取 3（3d3dc1f 之前的分支每個 process 2.1–2.6 GB，或不在 checkout 裡）。槽 = /tmp/sp2-lane-gb/<i>.lock（lockf，崩潰或被殺即釋放），nice 10。

**排隊**：等待者依到達順序排隊（`$SP2_LANE_DIR/queue`）：最老的一等到槽就拿，較晚的只能用扣掉最老者需求後剩下的（寬工作不會被窄工作餓死）。

**舊 lane 相容**：舊 lane 有人持有時照算（3 GB 槽 /tmp/sp2-lane/<0-9>.lock 每個 6 槽、單鎖 /tmp/sp2-heavy.lock 24 槽）；舊 worktree 裡的舊版 lane.sh 看不到本 lane，所以本 lane 騰不出一個舊工作（6 槽）加上隊首的需求時，守衛（`--guard`，每個 lane 一個、自成 session、由任何工作或等待者啟動、lane 清空 5 s 後退出）佔住舊 lane 的空槽檔，讓舊版看到自己的 lane 已滿；守衛的佔用（`$SP2_LANE_DIR/guard/<i>`）不計入，它從不等鎖（不會死結）。

**預設自動轉發到暖機 AWS 箱**（`tools/lane-remote.sh`）：
- RTF／計時量測（`mech.sim`、`host.record`、`balance.fidelity` 取時間時、`host.perf`）要在前面加 `SP2_LOCAL=1` 留在本機，別的 CPU 會讓數字失真。
- timing 測試、整套 `npm test`、無檔名或目錄的 pytest 自動留本機。
- 本機 lane 上限 8 槽（4 GB），超過的工作自動縮 process 數（`SP2_WORKERS` 為縮後值）。
- 箱未就緒會等它開機，不轉本機。
- copy-back 不覆蓋轉發後本機改過的檔（副本放 `design/out/cloud/<ref>/`）。
- lane.sh 見計時指令（host.perf、perfmodes、perfsplit、timeline）會提示。

## RTF／計時量測

- RTF/計時量測一律 `sh tools/rtf.sh <cmd>`（獨占、不 nice、等安靜）：`lockf /tmp/sp2-rtf.lock` 全機一次一個（等待者印持有者）、不 nice 並以 `taskpolicy -t 0 -l 0` 要最高 QoS（nice 10 會被排到效率核，同一核心 110 µs/step 對 P 核 56）、等 1 分鐘 load < P 核數（`--quiet-min`，預設 5 分鐘，逾時警告後照跑）、stderr 與環境記錄 load 前後／twin :8710 是否閒置／其他 sim process、固定 `SP2_LOCAL=1 SP2_WORKERS=1` 不轉雲端。
- 成對的速度 A/B：`SP2_LOCAL=1 sh tools/rtf.sh uv run python -m host.perfab <base ref> [mode …] [--sessions 2] [--window 0.05]`（`host/perfab.py`）：小改動（幾 µs/tick）要用它證明，不要拿兩次 perfmodes 的數字相減——load 2–3 時同一模式跑兩次就差 ±5 µs/tick。base 是 ref 的暫時 worktree（共用本工作樹的 web/assets），兩邊各一個常駐行程、同一個確定性的 session，perfmodes 計時的 3 s 切成 0.05 s 的窗、ABBA 輪流跑，每窗的差 B − A 是一個樣本；印出兩邊的 µs/tick、差，與各窗差的中位數及其 95 % 區間（sign test，分布無關）；total、kernel、Python 分開，並比對兩邊結尾的 digest。解析度（2026-10-20，load 2.1–3.6、twin 忙）：A/A 空跑的 total 區間 ±2.5 µs、kernel ±1 µs（120 窗）；c6c8c1f 的 Balance Python −2.4 [−5.0, −0.7] µs/tick 可分辨。每多 4 倍 sessions 區間約減半。

## 雲端箱（AWS Graviton）

- `bash tools/cloud-up.sh`：重工作的預設通道（停箱的限制見〈箱子的生命週期〉：`--down` 在有工作時拒絕）。開一台暖機 AWS Graviton（東京 ap-northeast-1，spot c8g.8xlarge，32 vCPU／64 GB；帳號資源記在 `tools/cloud.env`）；已有就沿用。閒置 5 分鐘（`--idle-min`，預設）自動終止，硬上限 240 分鐘（`--max-min`）；`--down` 立刻終止；`--dry-run` 只驗證 launch spec、不花錢。成本約 spot $0.63/小時（8xlarge）+ EBS/IPv4 約 $0.013/小時。**不要預先開機、不要在 session 開頭跑**：`tools/lane.sh`（所有重工作的入口）與 `npm run test:changed` 預設自動轉送雲端，沒機器時才為這個 job 開（約 40 s boot，一次一台，已有就沿用）。手動測試時開機後立刻用完就 `--down`。
- `bash tools/cloud-run.sh <ref|@work> '<指令>' [路徑…]`：把指令送上雲端（`bash tools/cloud-run.sh HEAD 'npm run space' web/assets design/out`）：暖機在就用它，多個工作透過箱上的 `tools/lane.sh`（依 RAM 定槽數）同時跑、各有自己的 worktree＋venv，共用 `~/.cache/sp2-numba`。**沒有跑著的 lane 箱時，先把停著的 lane 箱開回來（`cloud_lane_or_resume`：同一時間只有一個呼叫者在開，其餘等它），只有「完全沒有 lane 箱」才另開一台自己的（跑完終止）；停著的那台開不起來就退 69，不另開**（見下〈箱子的生命週期〉）。程式碼與建置產物走〈資料路徑〉（GitHub／S3，不經 oscar 上行）；工作 detached，ssh 斷了不影響；`@work` = HEAD＋工作樹變更（patch）。結果從 S3 取回 `design/out/cloud/<短 ref>/`。測試指令預設拒絕（標 `timing` 的測試只留在本機），不適合量 RTF／計時。
- `bash tools/cloud-gc.sh [-n]`：掃殘留的 sp2 標記實例／spot 請求／磁碟。`npm run test:changed -- --remote` 把未標 `timing` 的測試檔送上雲端。`~/.secrets/sp2-cloud.pem` 是 SSH 金鑰。
- 雲端 linux-aarch64-openblas 的 golden 在箱上錄（見 [`pitfalls.md`](pitfalls.md#cross-platform)）。

## 箱子的生命週期（鐵律）

**誰能停 lane 箱：只有閒置看門狗與 `cloud-batch run` 自己的收尾。Agent 與 session 一律不准停或終止它**（不跑 `cloud-up.sh --down|--terminate`，不用 aws 直接 stop/terminate）。2026-10-20 一個 session 在主 session 的 batch 跑 4 個工作時停了箱子，工作全死（exit 255），之後 cloud-run 的 cold 路徑對每個工作都另開新箱，撞上 `MaxSpotInstanceCountExceeded`（停著的 persistent spot 仍佔配額、帳號只能有一台 32 vCPU spot），20 多個工作 10 秒內 exit 69。對策（`tools/cloud-guard.sh`、`cloud-lib.sh`、`cloud-batch.sh`）：

- **停箱前守衛**：`cloud-up.sh --down|--terminate` 在有 cloud-batch 在跑（本機 `design/out/cloud/batch-*/status` 120 s 內寫過且 running/queued 非零、或 `cloud-queue.tsv.run` 的 pid 活著，本 checkout 與 main 都看）、或箱上有東西在忙（`cloud-job.sh busy`：active 的 `sp2-job-*` unit、`~/jobs` 下的行程、新鮮的 lease）時**拒絕（exit 3）**；`--force` 才蓋過。batch 收尾（`--batch-finish <lease 名>`）放掉自己的 lease，**本機檢查照做、只排除自己的 batch 目錄（status 與 run 檔）**：另一個 batch（含沒有 lease 的舊 runner）、箱上別的工作／lease、還在 ship/prep 的工作（箱上 `~/jobs/<id>.shipping`，ship 的第一個 ssh 建、submit 移除、`SP2_SHIP_MIN`＝30 分鐘後過期；ship 到 submit 之間箱上沒有 unit 也沒有行程，只有它看得到）都擋；擋下時箱子留給看門狗。**問不到箱子（ssh 失敗）不等於空閒**：重問一次，仍失敗就拒絕（要停壞掉的箱子用 `--force`；箱上看門狗與硬上限本來就會讓它停）。
- **lease**：batch 每分鐘（`SP2_BATCH_LEASE_S`）背景呼叫 `cloud-up.sh --lease batch-<stamp>` 在箱上 `~/lease/<名>` 更新一個檔；閒置看門狗（`cloud-idle.sh`）與 `busy` 把 10 分鐘（`SP2_LEASE_MIN`／`SP2_IDLE_LEASE_MIN`）內的 lease 當工作，所以 batch 工作之間的空檔不會被當閒置而停機；batch 死了 lease 自己過期，看門狗照常接手。`--keep` 結束時 `--release`。
- **`cloud-gc.sh` 不終止跑著的 lane 箱**（只清孤兒的 one-shot 箱、超過 24 h 的停著的 lane 箱、spot 請求、磁碟）；要硬終止用 `cloud-up.sh --terminate --force`，且只在確認沒有工作時。
- **oscar 的 IP 變了**：`ssh_`（`cloud-lib.sh`，所有 cloud-* 與 lane-remote 共用）遇到連線失敗（255 且在 connect timeout 內，此時呼叫者的 stdin 還沒被讀）就查安全群組有沒有現在的 /32（`cloud_door_open`），沒有就 `cloud_open_door` 重開並重試一次；規則在卻失敗（拒絕、遠端自己 exit 255）原樣回傳；查詢結果快取 15 s（`SP2_DOOR_CACHE_S`），箱子已不在時不會每次多花一輪。
- **ship 失敗不會讓 `test:changed` 把測試搬回筆電**（2026-10-20 事故：上傳 115–150 MB 的產物組時 cloud_ship 退 69，test-changed 在 oscar 本機跑了 927 個測試 7 分鐘）：(a) `cloud_ship_retry`（cloud-run 與 lane-remote 用）失敗後再試 `SP2_SHIP_RETRIES`（2）次，間隔 `SP2_SHIP_BACKOFF_S`（5 s，之後 ×3），重試前先清掉半成品 job 目錄；建置產物是 S3 內容定址的一組物件、manifest 最後才放，所以重試只補 S3 還缺的物件（以物件為單位可續傳，不重傳已在 S3 的）。(b) cloud-run 退 69 時另印 `@@SP2 unavailable=<nokey|budget|ship|box>`；`lane-remote.sh --available` 退 0／2（沒金鑰）／3（今日預算用完）。test-changed 只在「沒金鑰」且非 timing 檔 ≤ `SP2_LOCAL_MAX_FILES`（20）時才本機跑；其餘（ship／box／budget／未知）一律失敗、印原因與 `SP2_LOCAL=1 npm run test:changed`（明確要在本機跑的指令）；預算用完 timing 檔與 node 測試照跑、非 timing 檔拒跑；明確的 `SP2_LOCAL=1`／`--local` 不設上限。(c) 失敗行帶 cloud-ship 自己 stderr 的最後一行（例如 `ssh: connect to host … Operation timed out`）。測試 `tests/test_cloud_ship_retry.py`、`test_test_changed_unavailable.py`。
- **停著的 lane 箱因 spot 配額滿而起不來時，不再另開第二台**（2026-10-20 e2e 發現：8xlarge 起不來、cloud-up 在旁邊開了一台 4xlarge，留下兩台停著的 lane 箱）：`cloud_resume` 對 `MaxSpotInstanceCountExceeded`／`VcpuLimitExceeded`／`InstanceLimitExceeded` 回 2，cloud-up 直接失敗（訊息含配額錯誤，batch 的 give-up 讀得到），容量不足等其他原因才照舊開新的。測試 `test_cloud_stop.py`。
- **`npm run test:changed` 遠端 pytest 失敗**：整份 log 留在 `design/out/gate/<UTC>-remote.log`（含每條 E 行）並印出路徑；終端機只看得到尾巴。
- **先開回來再說**：cold 路徑與 `cloud_start` 遇到停著的 lane 箱一律 `cloud_resume`（含 `IncorrectSpotRequestState` 重試），不另開；`cloud_start` 的 launch 撞 `MaxSpotInstanceCountExceeded` 時改開停著的那台（`resumed=1`，呼叫者把它當 lane，不終止）。
- **batch 對箱子掛掉的處理**：每個工作開跑前（每 `SP2_BATCH_CHECK_S`＝20 s 至多一次）`cloud-up.sh --check`（lane 在跑且 ssh 通），不通就 `cloud-up.sh`（resume）；開不起來就暫停排程、每 `SP2_BATCH_RETRY_S`＝20 s 重試，不把佇列當失敗清空。工作 exit 69／255 且（不到 60 s `SP2_BATCH_INFRA_S`，或此刻箱子不通）視為基礎設施失敗：放回佇列重排（每個工作至多 2 次 `SP2_BATCH_RETRIES`，舊的 log 存成 `<id>.tryN.log`），不寫進 done。

## 資料路徑（S3＋GitHub，oscar 上行只有 ~150–270 kB/s）

oscar 只送意圖（commit SHA＋指令＋manifest ≈ 10 KB）；重的 bytes 全在 AWS 內產生、存放、消費；慢線或斷線只會延後結果出現，不會卡住或失敗工作。S3 `sp2-artifacts-<account>`（`bash tools/cloud-infra.sh` 冪等建立：bucket、lifecycle、IAM role＋instance profile `sp2-box`，開機時掛上）：`objects/<sha256>`(zstd)、`manifests/<asset hash>.json`、`pointers/main.json`、`jobs/<id>/{log,status.json,out/}`。

1. **建置產物** `web/assets`＋`cad/out`：oscar 只把 S3 缺的物件直傳 S3（`aws s3 cp`，每檔重試；`tools/cloud-s3.sh`，已知集合快取 `~/.cache/sp2-cloud/s3-known`），箱子在區域內從 S3 取（`store.sh s3get`）。`bash tools/cloud-seed.sh [--bg] [checkout]` 把 main checkout 灌進 S3 並設為 `main`（冪等、可續傳、首次 ~3 min，之後 worktree 複製 main 的產物上傳 0 bytes）。
2. **程式碼**：箱子用唯讀 deploy key（SSM `/sp2/deploy-key`）直接從 GitHub fetch（規則 8 已 push），未 commit 變更是 `git diff --binary` patch（KB，>256 KB 走 S3）；GitHub 沒有該 commit 才退回 git bundle。
3. **工作是 detached 的**：箱上 systemd 單元 `sp2-job-<id>`，log 每 30 s 同步 S3，結束時結果與 `status.json` 進 `jobs/<id>/`；呼叫端（`lane-remote.sh`、`cloud-run.sh`）用短 ssh `poll` 跟 log，ssh 斷了就讀 S3 的 log／status 繼續，結果從 S3 取（ssh tar 為備援）；閒置看門狗把執行中的 `sp2-job-*` 與 lease 算活動。
4. **工作寫了建置產物**，箱子在結束時發布成 manifest（`tools/cloud-publish.sh`），lane-remote 不把它們當結果拷回，而是背景跑 `bash tools/cloud-pull.sh <main|job id|asset hash> [--to dir] [--bg]`（下行、可續傳、不覆蓋轉發後本機改過的檔；`SP2_PULL_WAIT=1` 等它）；main 的乾淨 build 會更新 `main`。

**S3 取不到就讓 ship 失敗（lane.sh 退 69），不退回 tar over ssh**；測慢線：`SP2_S3_MAX_BW=100KB/s`；逃生門 `SP2_SHIP_LEGACY=1` 用舊 tar-over-ssh＋attached 協定（`tools/cloud-ship-legacy.sh`，下個版本移除）。測試：`tests/test_lane_remote{,_forward,_s3,_code}.py`、`test_cloud_{job,pull,idle,stop,batch}.py`（假 ssh／假 S3）；改這條路徑必須真的送一次 `sh tools/lane.sh 1 …` 上雲端（假 ssh 的測試曾讓兩個 bug 溜過去）。

## `tools/cloud-batch.sh`（批次執行器）

```
bash tools/cloud-batch.sh add [--dir <checkout>] [--prio gate|urgent|normal|filler] [--mem GB] <owner> <ref> <n> <est_min> <路徑,逗號分隔> '<指令>'
bash tools/cloud-batch.sh cancel|hold|release <id…>     prio <id> <等級>     edit <id> [--n N] [--est M] [--cmd C] [--paths P] [--prio X] [--ref R]
bash tools/cloud-batch.sh list [--running|--done]     run [--slots S] [--keep] [--follow M]     kpi [<batch 目錄>] [--queue <base>] [--usage <jsonl>]
```

「開機→灌滿→關機」批次執行器：重工作不各自開箱，一律經主 session 加進佇列（`design/out/cloud-queue.tsv`，ref 入列時解成 SHA）；**佇列是活的**：`run` 每個 tick 重讀佇列，執行中 `add` 的工作照 LPT/槽上限接著排；`--follow M` 佇列空了還等 M 分鐘新工作才收尾（空佇列則等到第一個工作才開機）；`add --dir` 讓該工作以那個 checkout 為 cwd 跑 cloud-run（它的 web/assets、cad/out 從那出貨，預設 add 所在 checkout）；`list --running` 列執行中工作的已跑時間與 busy/槽數（同數字在 `batch-<UTC>/status`）；busy < 60 % 槽數超過 3 分鐘 log 印 `box underused`，這時該再 add。`run` 開一次暖機（`cloud-up.sh`），依 est 由長到短（LPT）以 `cloud-run.sh -w n` 平行送出、小工作補空檔，同時跑的 n 總和 ≤ S（預設 1.25 × 箱 vCPU，讀 `$CLOUD_STATE/vcpu`，否則 32）；20 分鐘 log 沒新輸出就殺掉標 stalled，失敗不擋其他工作，Ctrl-C 殺子行程後仍寫摘要並關機；佇列清空即 `cloud-up.sh --down --batch-finish <lease>`（守衛：箱上還有別的工作／batch 就不停，留給看門狗；`--keep` 不關、只放掉 lease）。**寬工作不挨餓**（與 lane.sh 佇列同一招，保留給隊首）：連續 ≥ 2 個 tick 放不下的工作裡最寬的那個是 head；head 放不下時，後面的工作只能用「扣掉 head 需求後剩下的槽」（S − busy − need），除非它的 est 短於 head 預計可開跑的時間（跑著的工作各按 est 釋放槽位推算；保守回填，它會在 head 要槽位前結束）。例：40 槽、一個 n=24 加十個 n=8，n=24 在前五個 n=8 之後（約一個 n=8 的時長內）就開跑，而不是等十個全跑完。工作 id＝佇列與 done 檔裡最大的數字 id＋1（不是列數＋1：列數在列離開佇列後會撞號）。箱子掛掉的處理與 lease 見〈箱子的生命週期〉。完成或失敗的工作記成 journal 的 done 事件（exit、wall、status）；log 與 `sar -u` 在 `design/out/cloud/batch-<UTC>/`，摘要 `batch-<UTC>.md`（各工作 exit／wall／copy-back 目錄、買的 vCPU·h 對用掉的、本批花費）。測試 `tests/test_cloud_batch.py`、`test_cloud_batch_box.py`（stub 的 run／up）不靠時間：排程器的時鐘是 `SP2_BATCH_CLOCK`（測試寫的檔），每個 tick 由 `SP2_BATCH_TICKS` 的 go.N／done.N 握手推進，stub 工作等 `finish.<名>` 檔才結束（`tests/batch_driver.py`），所以在 -n 32 滿載下結果一樣；`SP2_BATCH_OUT` 讓每個測試的 batch 目錄互不干擾。

**v2 A：不可變 spec、journal 佇列、KPI**（`tools/cloud-spec.sh`、`cloud-queue.sh`、`cloud_kpi.py`）：
- **spec 在 `add` 時釘死**：ref 解成 SHA 並以 `refs/sp2-spec/<sha>` 保活（分支搬走或刪掉都不影響）；`@work` = HEAD＋工作樹（含未追蹤檔）的 commit（用暫時 index 做，不碰呼叫者的 index）；`--dir` 的 `web/assets`＋`cad/out` 此刻以 `cloud-publish.sh` 發到 S3 成一組（內容定址，S3 缺什麼才傳什麼），組的 hash 記在 spec。執行時 `cloud-run --assets <組>`：出貨用那一組、不讀本機檔、不上傳；組不在 S3 就讓 ship 失敗。排隊期間工作樹怎麼改都不影響這個工作。`SP2_BATCH_SNAPSHOT=0` 略過產物組（測試）。
- **佇列是 append-only journal**（`design/out/cloud-queue.journal`，寫入一律在 `Q.lock` 下）：事件 `add/cancel/hold/release/prio/start/done`，狀態＝重播；**不准手改 tsv／journal**（手改 tsv 與 runner 競爭，丟過三個工作的 done 列）。`edit` ＝ cancel ＋ 以新 id 重 add（舊列留在 journal）。優先序 gate(3) > urgent(2) > normal(1) > filler(0)，同級才比 est。舊 tsv 佇列在第一次接觸時匯入（原檔留成 `.imported`），但**舊 runner 還活著就不動**（`<Q>.run` 的 pid 活著、或任何 `batch-*/status` 120 s 內寫過）；匯入冪等（`import <checksum>` 標記與事件同一次 append），與 journal 撞號的舊 id 換新 id（q_replay 以 id 合併），舊的 done 列也變成 add＋done 事件所以 `list --done` 看得到。cancel／hold／prio 的存在檢查在鎖內做，done 之後的 cancel 是 no-op（done 不會被 cancel 蓋掉）；鎖的逾時接手由第二把短鎖序列化並再看一次年齡，不會刪到別人剛建的鎖。id ＝ journal 裡出現過的最大 id ＋ 1，永不重用。
- **KPI**：每個 batch 結束在 `design/out/cloud/kpi.jsonl` 追加一行，摘要尾端有同一個區塊（含 `top waste`）；`bash tools/cloud-batch.sh kpi <batch 目錄> [--queue <base>] [--usage <jsonl>]` 可重播舊 batch。欄位：買的 vCPU·h 與費用、useful／failed％（n×wall 對買的）、槽占用、CPU busy（sampler）、busy<50% 槽的時間比、tail、佇列等待（有 journal 才有）、有工作排著卻閒置的槽（飢餓）、$/useful vCPU·h、記憶體峰值、每個工作的 boot／ship／setup／publish／back（cloud-run 與 job.sh 的 `@@SP2` 行）。top waste ＝ no_work（沒人占的槽）、held_idle（占了沒燒 CPU）、failed、overhead 四者最大。儀表板（`tools/clouddash`，`/api/kpi`）畫趨勢。測試 `tests/test_cloud_{queue,kpi}.py`。

**v2 B：箱子大小跟著佇列走**（`tools/cloud-size.sh`、`cloud-prices.tsv`、`cloud-fit.sh`）：
- `cloud-batch run` 開機前呼叫 `cloud-size.sh pick <slot·min> <最寬 n> <最長 est>`（佇列的 Σ n×est、最寬工作、最長工作），拿到 `c8g.{4,8,12,16,24}xlarge` 之一再 `cloud-up.sh -t <型別>`。規則：**能在 ≤ `SP2_BATCH_TARGET_MIN`（60）分鐘跑完整個佇列的最小尺寸**（wall = max(最長工作, slot·min / (1.25 × vCPU))），且 ① **不超過此刻現讀的配額**（`aws service-quotas get-service-quota --service-code ec2 --quota-code L-34B43A08`，Standard spot vCPU；讀不到就不選、開預設箱）② vCPU ≥ 最寬工作 ③ 該尺寸跑 `SP2_SIZE_MIN_RUN`（15）分鐘的花費不超過今日剩餘預算。沒有尺寸達標＝取允許的最大（每 vCPU·h 單價相同，大箱只是更快）。
- **費率來自價目表** `tools/cloud-prices.tsv`（每 vCPU·h spot 單價 × vCPU ＋ 固定 $0.013/h 的碟與 IPv4；8xlarge＝$0.673/h，與舊的固定值一致；spot 價會動，偶爾用 `describe-spot-price-history` 重讀並改最後一欄）。ledger 每行記該箱自己的 $/h（第 5 欄；舊行沒有就用 `CLOUD_RATE`），所以日預算守衛（`cloud_budget_ok`）、儀表板的「today」、batch 摘要與 KPI 的費用都用實際費率。
- **槽數＝1.25 × vCPU；記憶體另算，不再是每槽平均 1.5 GB**（r4 在 62 GB 箱上 40 槽峰值 60.8 GB，gate 的 worker 因此被 OOM 殺：`worker 'gwN' crashed`，同一個 `test_space_history` 一天三次）。(1) **每個工作依實測峰值記帳**：batch 的 `fits` 要 slots 與記憶體都放得下（Σ n × 每 process GB ≤ `MEMBUDGET`）；單一工作超過預算就獨跑。**預算**：沒有 gate 時是 lane 的全部份額（`MEMFULL`＝0.9 × 0.95 × 箱標稱 RAM，0.95 是核心看到的比例，約等於箱上 lane 的 `SP2_LANE_MEMGB`）；有 gate 在路上或在跑（`cloud-run --lane-prio 0`，即 `test:changed`，在 `$CLOUD_STATE/gate.<pid>` 留標記，pid 死了標記就清掉）時 batch **不再起新工作**（跑著的不動、不殺），預算降為保留份額（`SP2_BATCH_MEM_FRAC`＝0.8 × MEMFULL）；gate 超過 `SP2_GATE_HOLD_S`（900 s）還在就不再卡住 batch（在保留份額內繼續）。**每 process GB 在排程時重估，不是 add 時定死**（r5：add/啟動時表是空的，30 × 1.5 = 45 GB 超過預算，returning.bench 每個都獨跑，雖然後來已學到 0.8）：每次新工作出現或學習表（含種子）內容變了，就用 `cloud_mem.py est-many` 一次重估所有還沒開始的工作；**實測值（種子或學到的 exact／同一組 key 跑過）優先於 `add --mem`**，`--mem` 只是沒人量過的工作的後備，其次才是 bound／2 GB 預設；已在跑的工作維持啟動時記的帳（`J_chg`）。key＝`tests/<檔>.py`、`-m <模組>`、`npm run <腳本>`，在整條指令裡找，所以 `uv run python -m X …`、`npm run Y`、`sh -c '…'`、`A && B` 都對得上；**多 key 指令（`npm run assets && … -m space.audit`、30 檔的 gate）的峰值只記為整組 key（`set`）與各 key 的 bound，bound 只用在別的多 key 指令，絕不記到單一工具的工作上**。種子表是 `tools/test-gb.txt`（`<key> <GB>`），學到的是最近 5 次最大值 × 1.15，都沒有就 2 GB（`SP2_MEM_DEFAULT_GB`）。**KPI**：scheduler 自己數的 `idle_with_work_pct`（有工作排著卻閒置的 slot-time 佔比）、`mem_blocked_min`（有工作被記憶體擋住、slots 還有空的分鐘數）、`gate_held_min`（為 gate 暫停起新工作的分鐘數）寫進 `kpi.jsonl` 與摘要。(2) **實測來源**：`cloud-job.sh` 在箱上每 2 s 加總 cwd 在該工作 checkout 內的行程 RSS（與 sampler 的每工作 RSS 同一定義），log 結尾寫 `@@SP2 peak_gb=<GB> p=<n>`；batch 與 `test:changed` 結束時 `cloud_mem.py learn` 讀它存進 `design/out/cloud/mem-learned.tsv`（單檔的 run 是 exact，多檔的 run 只是各檔的 bound，有 exact 就以 exact 為準）。(3) **箱上的 lane 本身按記憶體記帳**（`SP2_LANE_MEMGB`＝90 % RAM，半 GB 一槽；一個 process 佔 max(它的 GB, 每 vCPU 2 個 process 的份額)）：batch 的工作與 gate **都**走它，總和不會超過 RAM，放不下就等。(4) **優先序**：`SP2_LANE_PRIO`（0＝真正的測試 gate（`test:changed` 固定 0，只有它留 `gate.<pid>` 擋住 batch）；batch 工作＝4 − 佇列優先序：gate 1 … filler 4，`--prio gate` 的 batch 工作排最前但**不**留 gate 標記——2026-10-20 r5 的 j13 因此擋了整個 batch 26 分鐘）排在等待中的工作前面，gate 比所有等待中的 batch 工作先拿到記憶體；只排序、**不搶佔**執行中的工作（要等跑著的工作放記憶體；batch 只用預算的 75 % 就是為了讓 gate 通常不必等）。箱子的 type／vCPU／RAM 由 cloud-up 記在 `$CLOUD_STATE/{type,vcpu,mem}`。測試 `tests/test_cloud_mem.py`、`test_lane_mem.py`、`test_cloud_batch_mem.py`、`test_cloud_job.py`。
- **用實測 CPU 補位（over-subscribed 啟動；`tools/cloud-batch-cpu.sh`、`cloud-cpu.sh`、`cloud_cpu.py`）**：槽數是工作「宣告」的 n，工作實際只燒 40–80 %（r5：32 vCPU 平均 13.1 核 = 41 %，83 個工作排著、40 槽全占）。(1) **學**：`cloud-job.sh` 在工作結束時讀自己 systemd unit 的 cgroup `cpu.stat usage_usec`（＝`CPUUsageNSec`；沒有 unit 時退回 `times` 的已回收子行程時間），log 寫 `@@SP2 cpu_s=<s> wall_s=<s> p=<n>`；batch 在工作結束時 `cloud_cpu.py learn`，存進 `design/out/cloud/cpu-learned.tsv`（key 與記憶體同一套：單 key 的 run 是 `exact`、多 key 只記整組 `set`；取最近 5 次的平均 cpu_s/wall_s/p；沒量過 0.8，`SP2_CPU_DEFAULT`），每次新工作或學習表變了與記憶體一起重估還沒開始的工作（`J_cf`）。(2) **量**：batch 每 `SP2_BATCH_CPU_S`（10）s 在已有的 ssh 上讀箱子 `/proc/stat` 的計數器（`cloud-cpu.sh`，不碰 AWS／儀表板／sampler），寫 `batch-<UTC>/cpu.log`（`<t> <busy> <total>`）；最近 `SP2_BATCH_CPU_WIN_S`（60）s 的差值就是忙碌核數。最新讀數超過 `SP2_BATCH_CPU_STALE_S`（30）s、窗內不到 15 s、或計數器倒退（箱子重開）＝未知（-1），只走 slots 規則。(3) **補位**：放不進 slots 的工作，在下列全成立時仍可開跑：量到的忙碌核 + 該工作預期核（學到的比例 × n，至少 1）≤ vCPU（+ `SP2_BATCH_CPU_HEADROOM` 核，預設 0）；記憶體放得下；計費的 slots ≤ 2 × S（硬上限）；沒有真正的測試 gate 在路上（`gate.<pid>` 存在，不論 hold 是否已過期）；距上一次**任何**工作開跑 ≥ `SP2_BATCH_OVER_GAP_S`（60）s（讀數要看得到它；比「只看上一次補位」保守，因為 slots 規則啟動的工作也還沒反映在讀數裡）。寬工作不挨餓的 head 規則照用（補位的工作也要 est 短於 head 的 ETA）。`SP2_BATCH_OVER=0` 關閉。log 印 `started over the slots`，`status` 多 `cpudc=`（忙碌核 × 10）與 `over=`。(4) **KPI**：`kpi.jsonl` 與摘要多 `over_starts`（補位啟動數）與 `meas_busy_pct`（scheduler 自己讀到的平均忙碌 %，來自 `cpu.log`；`cpu_busy_pct` 仍是 sampler 的）。測試 `tests/test_cloud_batch_cpu.py`（含 `cloud_cpu.py`）、`test_cloud_job.py`、`test_cloud_kpi.py`。
- **已有一台停著的箱子但尺寸不對**（`cloud-up.sh -t X` 才會處理；lane.sh／cloud-run 不會改尺寸）：只放大不縮小（夠大的就留著：縮小沒有收益、重建要付 bootstrap）；先讀配額，X 超過配額就保留原箱；放大＝停著時 `modify-instance-attribute --instance-type`（EBS 與快取都留著）；**persistent spot 可能不接受改型別**，那就先 `cancel-spot-instance-requests`（不取消的話 request 會把舊尺寸重新拉起來）再 terminate，等它消失（配額才釋放）後照一般路徑開新尺寸（要重新 bootstrap）。已在跑的箱子一律不動。
- **on-demand 箱依 on-demand 費率入帳**（價目表第 5 欄，是保守上界不是官方牌價，預算守衛寧多不少）；價目表沒有的型別以 describe-instance-types 的 vCPU × 表內最貴單價計，連 vCPU 都問不到就用最大的那一列，不再回退成固定的 $0.673；`cloud_record_shape` 對表外型別也寫 vcpu／mem。
- **改型別／換箱的順序**：先 `cloud_budget_ok`（換掉舊箱後開不起新箱就慘了）、整段在 `resume.lock` 下；換箱先 `cancel-spot-instance-requests` 並確認 request 是 `cancelled` 才 terminate（persistent request 會把被終止的實例重新拉起來，成為帳上看不到的箱子），確認不了就保留停著的舊箱。
- **batch 等不到箱子**：`cloud-up` 在背景啟動（tick 照走：status、lease 持續更新，停箱守衛看得到 batch）；因預算用完或 spot 配額已滿而 `SP2_BATCH_GIVEUP_MIN`（20）分鐘拿不到箱子就結束（exit 75，工作留在佇列、摘要與 KPI 照寫）；其他原因（箱子只是暫時不通）照舊一直等。submit 回覆遺失且箱子問不到時（`cloud_job`）不再回 255（batch 會重排＝可能跑兩次），而是重問 `SP2_SUBMIT_CHECK_N`×`_S`（也看 S3 的 job log）後回 75＝狀態不明、記為失敗。
- 測試 `tests/test_cloud_size.py`（假 aws：配額、改型別失敗、spot request）；**真實的配額與 modify-instance-attribute 對 persistent spot 的行為，等配額核准後做一次真跑（stub 測不到 AWS 的真實拒絕訊息）**。

## 分片：`--shard i/k`（`space/shard.py`、`tools/shardmerge.py`）

`balance.montecarlo`、`host.limits`、`host.battery` 接受 `--shard i/k`（0 ≤ i < k）：只做工作清單的第 i、i+k、i+2k… 個（輪流分發，各分片貴賤搭配；清單與 k 無關，Monte Carlo 的試驗先抽完再分，所以 k 個分片＝整個 run）。分片在 `-o` 目錄寫 `montecarlo.i-of-k.json`／`limits.i-of-k.json`／`report.i-of-k.json`（不畫圖、不寫 Markdown）；k 個都回到同一目錄後 `uv run python tools/shardmerge.py <目錄>` 合併成整個 run 的 `montecarlo.json`／`limits.json`+`.md`／`report.json`+`.md`+`bode.png`（缺分片、k 不同、設定不同一律拒絕；wall_s 取最慢的分片）。battery 的 chirp 頻率響應在分片 0。排程器自動分片以這個慣例為準：例 `uv run python -m balance.montecarlo -n 1000 --shard 3/8 -j 16 -o design/out/limits/mc`，8 個分片各自 `-o` 同一個 copy-back 目錄即可。

## 歷史：felix（已退役）

felix（M3 Air 常駐機）2026-10-19 起不再是重工作通道，被上面的 AWS 箱取代；`tools/felix-run.sh`、`felix-gc.sh`、`felix-lib.sh`、`felix-slot.sh`、`felix-deploy.sh`、`felix-serve.sh`、`felix-test.sh` 與 launch.json 的 `twin-felix`／`twin-felix-ref` 仍留在 repo 但不用。`tools/felix-run.sh <ref> '<指令>' [路徑…]` 的做法（ref 的 checkout 解到 /tmp/sp2-run-*，nice 10，排 2 個 run 槽，完事複製回 `design/out/felix/<短 ref>/`，清掉 felix 上的 worktree 與 refs/runs）是 cloud-run 的前身。
