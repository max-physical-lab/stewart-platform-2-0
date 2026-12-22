# 滑齒偵測與相機復位

相機提供平台與各腿的校正參考。編碼器沿用最後一次通過相機驗證的參考，供控制器即時讀值。IMU 靜止警報監看實測傾角是否與編碼器推算的傾角一致，連續三次相差超過 1.5° 會令校正進入待確認狀態。運動中的 IMU 警報見 [#1617](https://github.com/max-physical-lab/stewart-platform-2-0/issues/1617)。

校正待確認時，先原地停止並保持供電，再由相機確認目前姿態。回 Home 後以相機精校，才恢復一般動作。[校正與回 Home 操作指令](bringup.md#43-recovery-after-a-calibration-alarm)

IMU 靜止警報的結果在 `cal.tilt` 與 `tiltwatch.jsonl`。相機另有滑齒守衛，同一腿連續三筆像素擬合合格，而且曲柄偏差扣除三倍量測不確定度後仍達該姿態的界限（近 Home 11.25°，其他姿態 16.875°，[原因](pitfalls.md#camera-off-home)），就會原地保持並要求相機重新確認。三腿以相反方向交替滑移時可能不改變傾角，因此仍需要相機守衛（#1030）。

以 `SP2_IMU_MOTION_SHADOW=1` 啟動 hub 可記錄運動中的候選角度差。`imu_motion_probe` 記錄的角度差是陀螺儀旋轉和下達姿態之間的差異，並附本次使用的延遲假設、樣本數或資料不可用的原因。這項診斷不送出 Stop 或寫入校正。

運動中的陀螺儀警報（#1617）只在 rtcore：`rtcore/crates/sp2-core/src/engine/gyro.rs`，由引擎每個 tick 在 `On` 時比對。每個 IMU 樣本的殘差是安裝旋轉後的（陀螺儀 − 常數偏置）減去編碼器經 FK 得到的平台角速度；殘差在 0.5 s 視窗內加總，範數超過 5°（使用者 12-22 放寬，#1692；更小的滑齒由相機檢查負責）就以 `GuardTrip::GyroResidual` 跳脫，走和其他守衛相同的 `trip_on` 加板子 Stop，錯誤文字寫出殘差角、視窗和門檻。樣本間隔超過 25 ms、連續 3 筆位元相同、編碼器讀值插不出或 FK 解不出、陀螺儀量程未確認為 500 dps 時，偵測器致盲，不會警報，直到再過一整個乾淨視窗；致盲原因與目前殘差在遙測的 `gyro_state`、`gyro_resid_deg`（frame 的 `host.link`），沒有靜默退路。常數只在 `gyro.rs` 開頭，由 `design/imu/2026-12-21-gyro-residual/result.json` 釘住。整台機器被人轉動時，頂板有轉、編碼器沒轉，讀數和滑動一樣，底座沒有感測器可以分辨。所以這個警報停住並保持上電後，主機的保持原因是 `rotation_alarm`（`host/safety/lastpose.py`）：操作者確定是自己轉動機器，就用控制頁警告旁的 × 或 `cal dismiss` 解除；不確定就 `cal recalibrate`。解除不寫零點、不動馬達；其他原因的保持，或警報後有腿失去位置，不能解除。未解除就重開主機，保持變回 `turn_doubt`，要校準。

**需求範圍（使用者 2026-12-21）**：抓曲柄滑動 ≥ 5°；皮帶滑齒不會只跳一齒。第一階段的單齒（0.54°）不在需求內，不是缺口。5° 單腿滑動使平台轉約 2.4°，高於門檻；沒有補償陀螺儀延遲、溫度或比例項。回放測試（`rtcore/crates/sp2-daemon/tests/gyro_replay.rs`，固定檔 `rtcore/testdata/gyro_replay.json`，由 `host/analysis/gyroreplay.py` 從一卷留出 REAL 錄影產生）：乾淨段殘差峰值 0.54°；5° 單腿與三腿同向滑動，滑動 10–100 ms 都在開始後 24–90 ms 內警報。最快的留出錄影（95 dps p99）整卷乾淨峰值 1.52°，距門檻 19%（暫存量測，檔案太大不入庫）。

**陀螺儀量程與致盲通報**：警報讀的計數以 500 dps 為準，ESP 重開機前記得上次給的量程，所以 rtcore 的 daemon 是唯一發 `imu cfg 1 1 3` 的一方（`rtcore/crates/sp2-daemon/src/imu_range.rs`）：連線開始時問一次、ESP 送出 `boot`／`rebooting` 後立刻再問、答案不是 500 dps 或沒回答時每 2 s 重問；答案在就不再問（ESP 每次 `imu cfg` 都會重新初始化感測器）。主機端 `recimu`／`imuwindow` 在開始串流前仍送同一行，因為那是 hub 學到答案的方式（hub 在 daemon 之後連上，聽不到 daemon 已收到的答案）；兩者寫的是同一個值。駕駛中致盲超過兩個視窗（一個間隙加一次重填）時，daemon 送一次 `gyro_blind` 事件（原因、開始的 link 時間、持續秒數），主機記成 `gyro_blind` 列；致盲期間 frame 的 `host.link.gyro_state` 與 agent digest 的 `gyro` 欄顯示 `watching` 或 `blind: 原因`。

**曲柄角的座標**：警報用的曲柄角是編碼器讀值加 trim 的目標（`TrimState::frame`，零點誤差加背隙），不是已經走到的 trim（`cur`）。trim 在 `rtcore/crates/sp2-core/src/engine/trim.rs` 以最多 0.05 rad/s 斜坡逼近目標（`host/rules/level.py` `RAMP`），馬達跟著指令動，斜坡期間平台真的在轉，`讀值＋cur` 卻停在指令姿態；六腿同時走斜坡時約每 0.5 s 視窗 1° 的假殘差。trim 目標一步跳過 0.01 rad（任一腿，換入新的零點誤差）不是平台的旋轉，偵測器改為重填一個視窗（`GyroAlarm::frame`）。

**已知限制（接受，不改）**：致盲視窗內的滑動不會被加總（937k 筆樣本中有 8 次間隙超過 25 ms）；編碼器讀值內插最多跨 0.1 s；高速下的餘裕較小（速度大於 40°/s 時餘裕 11%）；第 1、2、4、5 腿沒有單獨注入測試（單腿只注入第 0、3 腿，三腿同號另測）。

判定與門檻由 `host/calrun/tiltwatch.py`、`host/calrun/slipguard.py`、`host/cal/zerosstate.py` 和 `host/calrun/zerocheck.py` 維護。相機的靜止校正在 `host/camera/visionzero.py`。

## 陷阱

- **部署**：`delivery.json` 過期時，部署只提示 `--build-assets`（十個階段全重建，約 1 h 42 min）；實際只要 `npm run delivery`（約 3–5 min）。`assetsfresh --repair` 現在自動做這件事（`3c308b834`），在備妥步驟（`deploy-felix.sh --prepare-only`，跑在 jobdesk 上）而不是切換內（#13）。不要無條件加 `--build-assets`，先 `uv run python -m assets.assetsfresh` 看哪個產物過期。 量好的表只量一次：`npm run delivery` 與備妥的 repair 之後跑 `assets.publish`，把表與它的紀錄留在這台 Mac 的主庫（主庫自己的判定器仍拒絕就原樣放回；#581）。
- hwc 的 prune 在有兩個以上 release 時會把正在跑的 venv 刪掉（`venv_dir` 沒換行），症狀：部署後 hub 的 lazy import 失敗（`No module named 'hwc.ops.proc'`）。hw-console `7136ea4` 已修，本專案 pin 已升；若再現：`launchctl kickstart -k gui/$(id -u)/com.stewart2.<svc>`。
- 滑齒校正寫回後，host 的 frame `q` 曾不跟（腿 1 差 5.8°，issue #563）。探測留下的 `trim_frozen` 讓沒上電的 host 保留舊 trim，`157343830` 已修。

- 相機校正會比對量測期間的校正版本。驗證寫入 `zeros` 標記後，hub 更新記憶中的版本（`host/calrun/zerocheck.py` `adopt_rev`）。
- 模型誤差（FK、IMU 安裝、其他腿的殘餘）是常數＋傾角比例的混合；加一個常數傾角偏置參數會過擬合（腿 1 −11.4°），所以沒做。
- `cal restore` 還原的零點或圈數若和現行版本不同，會要求以 `cal vision-apply` 重新確認。
