# 操作入口總表（頁面、控制、埠）

> 2026-11-28 盤點整理。**心智模型**：一台機器（sim／emu／real）只有**一個擁有者行程**，它是唯一寫入者；頁面、`host.client`、`lg` 都只是它的客戶端。要換擁有者先停掉舊的。

## 我想做什麼 → 開哪一個

| 我想 | 開 | 備註 |
|---|---|---|
| 看孿生、拖姿態、跑模式（sim） | `npm run serve`（`host.server`）→ `/control.html`（Playground） | 使用者操作頁；agent 用 `/index.html`（唯讀） |
| 同一頁但接 emu／實機的整機 | `host.server --machine emu\|real:<dev>` | 非 sim 時頁面唯讀，先 `claim` 租約才能下指令 |
| 腿分開（無板）的慢速往返、Trim、掃頻協議、重播 | `host.legs.daemon --machine emu\|real:<dev>`（頁在 `/`） | `lg` shell client 走 ctl 目錄；重播 `host.legs.replay`，比對 `host.legs.gap` |
| 單顆馬達點動、掃頻、風扇、IMU | 已退役（P1.14f，19 §13-A）：bench 的 HTTP 控制台不再有；`bench.jog` 只剩 `Rig` 驅動類給 bench 工具 | bridge 韌體與主機路徑互斥 |
| 單軸 Z 小面板 | `/zmove.html`（`host.server` 提供） | 為 emu／real 設計，sim 也能載 |
| 回放錄製檔 | `/replay.html` | `/runs/*.json` |
| 無頭 bring-up | `host.realsession --machine …`、`host.client` | `host.client` 與頁面共用租約 |
| 校準檔：狀態、歷史、還原、簽核 | `uv run python -m host.calcli status\|history\|diff\|restore\|signoff\|adopt` | 只碰檔案、不碰序列埠；`signoff` 只在互動終端機、手打 rev（`signoff_needs_tty`），agent 不執行（[bringup §1.2](bringup.md)） |
| 雲端用量 | `tools/clouddash/server.py` | 與機器無關 |

## 埠

| 埠 | 誰 | 位置 |
|---|---|---|
| 8710 | `host.server` 預設 | 任何機器 |
| 8720 | `tools/clouddash` | |
| 8730 | felix 的 SIM Playground（launchd `com.stewart2.twin`，部署自 `~/deploy/sp2-live`） | felix，tailnet |
| 8731 | felix 的 REAL Playground（launchd `com.stewart2.real`，`deploy/deploy-felix.sh real <sha>`；擁有 `/dev/cu.usbmodem101`，校正 `~/sp2-state/calibration.json`；頁面正上方 SIM｜REAL 切換） | felix，tailnet |
| 8740 | 已退役（2026-11-30：`host.legs.daemon`／legsd，`com.stewart2.legsd` 已 bootout；實機改由 8731 的 REAL hub 擁有） | |
| 8741 | `host.legs.daemon` 的 emu 實例（慣例） | |
| 8745 | 已退役（bench 控制台，P1.14f） | |
| 8750／8751 | felix 的相機服務 `camsrv`（`~/tmp/camsrv.py`）／`vision.camd` | felix，tailnet |

## 互斥（同一顆 G474）

`host.server real`、`host.realsession real`、`host.legs.daemon real`、`bench` 工具都想獨占同一個序列埠（pyserial `exclusive=True`，第二個會在序列埠層被拒）。**一次只開一個。** 另外 emu 模式下各擁有者各自起一個 emulator，互不相通。
未驗證的推測：`firmware/g474/bridge/`（bench 用）與 core（host 用）是兩種韌體，換用可能要重刷。

## 重複與撞名（逐個讀過 docstring 的結論）

- **真的重複**：enable／release／stop／move 的操作面有五套（`web/control/`、`web/zmove/`、legs 頁與 `ops.py`（已於 P1.8 刪除）、`bench/motor.html`、`host.client power`），各帶一套安全規則；錄製格式兩種（`hwc.run/1` 與 legs 的 `run-<stamp>.jsonl`）。要收斂時以「一台機器一個擁有者、頁面是客戶端」為準，不是合併檔案。
- **只是撞名，用途不同，不要合併**：`safety`（`host/` 是動作空間認證、`host/crankrig/` 是台架的腿角限制與請求檢查）、`limits`（`host/` 是 Balance 推到多狠、`bench/` 是匯流排／驅動器實測極限）、`frf`（`host/` 是擾動 chirp→偏差、`host/legs/` 是指令→讀回）、`record`（`host/` 錄回放檔、`host/legs/` 是 run 檔、`bench/lab_record.py` 是實驗日誌、`ident/` 是模擬 Dossier）。
- **量不同東西的「延遲／誤差」**：`host/tapestat.py`（指令→讀回，每次 run 結束都算）、`mech/servo_score.py`（SERVO42D 模型評分）、`bench/metrics*.py`（擷取檔解碼）、`host/streamlat.py`（即時 Stream 響應）、`ident/latency.py`（相機曝光→主機）。

## bench/ 的編號檔（不改名：歷史結果的 README 與 log 記著 `python -m bench.plots3` 這類重現指令）

| 檔 | 內容 |
|---|---|
| `metrics.py`／`metrics2.py`／`metrics3.py`／`metrics4.py` | 擷取檔指標：基礎（位置、速度、延遲）／指令比較、中途改指令、低速漣波／保護實驗時間軸／匯流排與同步 |
| `plots.py`～`plots4.py` | 學術格式圖：基礎／速度、加速、重複性、極限環／保護／匯流排與同步 |
| `tests.py`～`tests6.py` | 實驗原語（只下指令＋錄原始資料）：基礎／第二輪探測／保護（0x9D、0x98）／0x9D 觸發判據／bus error 定位／匯流排服務能力與群組 |

## felix 的 `~/tmp/sp2/`（台架暫存區，不在 repo）

2026-11-28 整理：根目錄只留活的（`legsd.py`、`runstat.py`、`xtraj.py`、`bin/lg`、`ctl/`、`runs/`、`calibration.current.json`、兩個 `*-wt`（board-wt、z-wt；bench-wt 已於 2026-11-28 移除）、`camd.*`、`stamp.*`）；舊實驗資料在 `data/`、一次性腳本在 `scripts/`、log 在 `logs/`、校正快照在 `calibrations/`、舊 daemon 在 `legsd-old/`；`manifest.json` 記每個搬動（只改名，沒刪任何東西）。legsd 現在就是 `host/legs/`（`lg start` 用 `z-wt`；更新＝`git -C ~/tmp/sp2/z-wt fetch && merge --ff-only origin/bench-108`、`lg quit`、再 `sh -c 'nohup $HOME/tmp/sp2/bin/lg start >/dev/null 2>&1 </dev/null &'`，這樣 NI 0）。

## 進入點登錄（service／lab）

完整登錄（含 library、tool、study、build、client、analysis）在 `deploy/entrypoints.json`；`tests/test_entrypoints.py` 檢查它與程式碼一致。`owner_check`：碰硬體的 lab／service 必須先確認對應擁有者（serial／camera）。

| 路徑 | 角色 | owner_check |
|---|---|---|
| `host/server.py` | service | serial |
| `vision/camd.py` | service | camera |
| `bench/campaign.py` | lab | serial |
| `bench/fwlog.py` | lab | serial |
| `bench/gaps.py` | lab | serial |
| `bench/hang_hunt.py` | lab | serial |
| `bench/jog.py` | library（`Rig`） | serial（經 host/linkio.py） |
| `bench/limits.py` | lab | serial |
| `bench/load.py` | lab | serial |
| `bench/multi_tune.py` | lab | serial |
| `bench/protection.py` | lab | serial |
| `bench/recover.py` | lab | serial |
| `bench/suite.py` | lab | serial |
| `bench/tune.py` | lab | serial |
| `vision/latency.py` | lab | serial+camera |
| `vision/snap.py` | lab | camera |
