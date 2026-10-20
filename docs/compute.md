# 運算資源：lane、雲端、RTF 量測

> 由 CLAUDE.md 的〈運算資源〉展開。指令與工具清單見 [`workflow.md`](workflow.md)。

## 分工

- **oscar** 只跑即時 `twin`（port 8710）、RTF／計時量測與輕工作，保持不被搶 CPU，所以 RTF 在這裡量才乾淨。重工作不放 oscar。
- **重工作**（`npm run space`／`assets`／`delivery`、`space.audit`、battery、研究掃描、未標 `timing` 的 pytest 扇出）一律走雲端：經 `tools/lane.sh` 自動轉發（單一工作），或經主 session 的 `tools/cloud-batch.sh` 佇列（多個工作，「開機→灌滿→關機」）。
- `SP2_LOCAL=1` 是唯一的本機 opt-out（RTF／計時量測必設：host.perf、timeline）；`timing` 測試、伺服器指令永遠本機。
- 預算：`tools/cloud-state.sh` 的 `CLOUD_DAY_BUDGET`，預設 $10／天（使用者 2026-10-20 由 5 調到 10）；單日估算花費到上限即拒開，工作不退回本機（`SP2_ALLOW_LOCAL=1` 才在本機跑）；AWS Budgets 月預算 $30（`tools/cloud.env` 的 `CLOUD_BUDGET`）會寄信到 max970228@gmail.com。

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

- `bash tools/cloud-up.sh`：重工作的預設通道。開一台暖機 AWS Graviton（東京 ap-northeast-1，spot c8g.8xlarge，32 vCPU／64 GB；帳號資源記在 `tools/cloud.env`）；已有就沿用。閒置 5 分鐘（`--idle-min`，預設）自動終止，硬上限 240 分鐘（`--max-min`）；`--down` 立刻終止；`--dry-run` 只驗證 launch spec、不花錢。成本約 spot $0.63/小時（8xlarge）+ EBS/IPv4 約 $0.013/小時。**不要預先開機、不要在 session 開頭跑**：`tools/lane.sh`（所有重工作的入口）與 `npm run test:changed` 預設自動轉送雲端，沒機器時才為這個 job 開（約 40 s boot，一次一台，已有就沿用）。手動測試時開機後立刻用完就 `--down`。
- `bash tools/cloud-run.sh <ref|@work> '<指令>' [路徑…]`：把指令送上雲端（`bash tools/cloud-run.sh HEAD 'npm run space' web/assets design/out`）：暖機在就用它，多個工作透過箱上的 `tools/lane.sh`（依 RAM 定槽數）同時跑、各有自己的 worktree＋venv，共用 `~/.cache/sp2-numba`；沒暖機就冷開一台、跑完（任何離開路徑）終止。程式碼是只含箱上缺的 git bundle 增量（`tools/cloud-ship.sh`），`web/assets`＋`cad/out` 僅在雜湊變了才傳（箱上以內容雜湊定址的檔案庫 `tools/cloud-store.sh`）；`@work` = HEAD＋工作樹變更。結果複製回 `design/out/cloud/<短 ref>/`。測試指令預設拒絕（標 `timing` 的測試只留在本機），不適合量 RTF／計時。
- `bash tools/cloud-gc.sh [-n]`：掃殘留的 sp2 標記實例／spot 請求／磁碟。`npm run test:changed -- --remote` 把未標 `timing` 的測試檔送上雲端。`~/.secrets/sp2-cloud.pem` 是 SSH 金鑰。
- 雲端 linux-aarch64-openblas 的 golden 在箱上錄（見 [`pitfalls.md`](pitfalls.md#cross-platform)）。

## `tools/cloud-batch.sh`（批次執行器）

```
bash tools/cloud-batch.sh add [--dir <checkout>] <owner> <ref> <n> <est_min> <路徑,逗號分隔> '<指令>' | list [--running] | run [--slots S] [--keep] [--follow M]
```

「開機→灌滿→關機」批次執行器：重工作不各自開箱，一律經主 session 加進佇列（`design/out/cloud-queue.tsv`，ref 入列時解成 SHA）；**佇列是活的**：`run` 每個 tick 重讀佇列，執行中 `add` 的工作照 LPT/槽上限接著排；`--follow M` 佇列空了還等 M 分鐘新工作才收尾（空佇列則等到第一個工作才開機）；`add --dir` 讓該工作以那個 checkout 為 cwd 跑 cloud-run（它的 web/assets、cad/out 從那出貨，預設 add 所在 checkout）；`list --running` 列執行中工作的已跑時間與 busy/槽數（同數字在 `batch-<UTC>/status`）；busy < 60 % 槽數超過 3 分鐘 log 印 `box underused`，這時該再 add。`run` 開一次暖機（`cloud-up.sh`），依 est 由長到短（LPT）以 `cloud-run.sh -w n` 平行送出、小工作補空檔，同時跑的 n 總和 ≤ S（預設 1.25 × 箱 vCPU，讀 `$CLOUD_STATE/vcpu`，否則 32）；20 分鐘 log 沒新輸出就殺掉標 stalled，失敗不擋其他工作，Ctrl-C 殺子行程後仍寫摘要並關機；佇列清空即 `cloud-up.sh --down`（`--keep` 不關）。完成或失敗的行移到 `cloud-queue.done.tsv`（exit、wall）；log 與 `sar -u` 在 `design/out/cloud/batch-<UTC>/`，摘要 `batch-<UTC>.md`（各工作 exit／wall／copy-back 目錄、買的 vCPU·h 對用掉的、本批花費）。測試 `tests/test_cloud_batch.py`（stub 的 run／up）。

## 分片：`--shard i/k`（`space/shard.py`、`tools/shardmerge.py`）

`balance.montecarlo`、`host.limits`、`host.battery` 接受 `--shard i/k`（0 ≤ i < k）：只做工作清單的第 i、i+k、i+2k… 個（輪流分發，各分片貴賤搭配；清單與 k 無關，Monte Carlo 的試驗先抽完再分，所以 k 個分片＝整個 run）。分片在 `-o` 目錄寫 `montecarlo.i-of-k.json`／`limits.i-of-k.json`／`report.i-of-k.json`（不畫圖、不寫 Markdown）；k 個都回到同一目錄後 `uv run python tools/shardmerge.py <目錄>` 合併成整個 run 的 `montecarlo.json`／`limits.json`+`.md`／`report.json`+`.md`+`bode.png`（缺分片、k 不同、設定不同一律拒絕；wall_s 取最慢的分片）。battery 的 chirp 頻率響應在分片 0。排程器自動分片以這個慣例為準：例 `uv run python -m balance.montecarlo -n 1000 --shard 3/8 -j 16 -o design/out/limits/mc`，8 個分片各自 `-o` 同一個 copy-back 目錄即可。

## 歷史：felix（已退役）

felix（M3 Air 常駐機）2026-10-19 起不再是重工作通道，被上面的 AWS 箱取代；`tools/felix-run.sh`、`felix-gc.sh`、`felix-lib.sh`、`felix-slot.sh`、`felix-deploy.sh`、`felix-serve.sh`、`felix-test.sh` 與 launch.json 的 `twin-felix`／`twin-felix-ref` 仍留在 repo 但不用。`tools/felix-run.sh <ref> '<指令>' [路徑…]` 的做法（ref 的 checkout 解到 /tmp/sp2-run-*，nice 10，排 2 個 run 槽，完事複製回 `design/out/felix/<短 ref>/`，清掉 felix 上的 worktree 與 refs/runs）是 cloud-run 的前身。
