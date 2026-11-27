# 操作入口總表（頁面、控制、埠）

> 2026-11-28 盤點整理。**心智模型**：一台機器（sim／emu／real）只有**一個擁有者行程**，它是唯一寫入者；頁面、`host.client`、`lg` 都只是它的客戶端。要換擁有者先停掉舊的。

## 我想做什麼 → 開哪一個

| 我想 | 開 | 備註 |
|---|---|---|
| 看孿生、拖姿態、跑模式（sim） | `npm run serve`（`host.server`）→ `/control.html`（Playground） | 使用者操作頁；agent 用 `/index.html`（唯讀） |
| 同一頁但接 emu／實機的整機 | `host.server --machine emu\|real:<dev>` | 非 sim 時頁面唯讀，先 `claim` 租約才能下指令 |
| 腿分開（無板）的慢速往返、Trim、掃頻協議、重播 | `host.legs.daemon --machine emu\|real:<dev>`（頁在 `/`） | `lg` shell client 走 ctl 目錄；重播 `host.legs.replay`，比對 `host.legs.gap` |
| 單顆馬達點動、掃頻、風扇、IMU | `bench.jog`（`/motor` `/fan` `/imu`） | 換用 bridge 韌體，與主機路徑互斥 |
| 單軸 Z 小面板 | `/zmove.html`（`host.server` 提供） | 為 emu／real 設計，sim 也能載 |
| 回放錄製檔 | `/replay.html` | `/runs/*.json` |
| 無頭 bring-up | `host.realsession --machine …`、`host.client` | `host.client` 與頁面共用租約 |
| 雲端用量 | `tools/clouddash/server.py` | 與機器無關 |

## 埠

| 埠 | 誰 | 位置 |
|---|---|---|
| 8710 | `host.server` 預設 | 任何機器 |
| 8720 | `tools/clouddash` | |
| 8730 | felix 的 Playground（部署自 `~/deploy/sp2-live`） | felix，tailnet |
| 8740 | `host.legs.daemon` 預設；felix 上目前跑的是原型 `~/tmp/sp2/legsd.py` | felix，tailnet |
| 8741 | `host.legs.daemon` 的 emu 實例（慣例） | |
| 8745 | `bench.jog` 預設（2026-11-28 從 8740 改，避免與 legs 撞） | |
| 8750／8751 | felix 的相機服務 `camsrv`（`~/tmp/camsrv.py`）／`vision.camd` | felix，tailnet |

## 互斥（同一顆 G474）

`host.server real`、`host.realsession real`、`host.legs.daemon real`、`bench.jog` 都想獨占同一個序列埠（pyserial `exclusive=True`，第二個會在序列埠層被拒）。**一次只開一個。** 另外 emu 模式下各擁有者各自起一個 emulator，互不相通。
未驗證的推測：`firmware/g474/bridge/`（bench 用）與 core（host 用）是兩種韌體，換用可能要重刷。

## 已知重複（待收斂，不影響使用）

- enable／release／stop／move：`web/control/`、`web/zmove/`、`host/legs/page.py`＋`ops.py`、`bench/motor.html`、`host.client power` 各有一套。
- 同名跨模組：`safety`（`host/`、`host/legs/`、`bench/protection.py`）、`limits`（`host/`、`bench/`）、`frf`（`host/`、`host/legs/`）、`record`（`host/`、`host/legs/`、`bench/lab_record.py`、`ident/`）。
- 「延遲／誤差」有多套且量的對象不同：`host/legs/runstat.py`（指令→讀回，每次 run 結束都算）、`mech/servo_score.py`（SERVO42D 模型評分）、`bench/metrics*.py`（擷取檔解碼）、`host/streamlat.py`（即時 Stream 響應）、`ident/latency.py`（相機曝光→主機）。
- 錄製格式兩種：`hwc.run/1` 與 `run-<stamp>.jsonl`（legs）。
