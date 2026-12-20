# 滑齒偵測與相機復位

相機提供平台與各腿的校正參考。編碼器沿用最後一次通過相機驗證的參考，供控制器即時讀值。IMU 靜止警報監看實測傾角是否與編碼器推算的傾角一致，連續三次相差超過 1.5° 會令校正進入待確認狀態。運動中的 IMU 警報見 [#1617](https://github.com/max-physical-lab/stewart-platform-2-0/issues/1617)。

校正待確認時，先原地停止並保持供電，再由相機確認目前姿態。回 Home 後以相機精校，才恢復一般動作。[校正與回 Home 操作指令](bringup.md#43-recovery-after-a-calibration-alarm)

IMU 靜止警報的結果在 `cal.tilt` 與 `tiltwatch.jsonl`。相機另有滑齒守衛，同一腿連續三筆像素擬合合格，而且曲柄偏差扣除三倍量測不確定度後仍達 11.25°，就會原地保持並要求相機重新確認。三腿以相反方向交替滑移時可能不改變傾角，因此仍需要相機守衛（#1030）。

以 `SP2_IMU_MOTION_SHADOW=1` 啟動 hub 可記錄運動中的候選角度差。`imu_motion_probe` 記錄的角度差是陀螺儀旋轉和下達姿態之間的差異，並附本次使用的延遲假設、樣本數或資料不可用的原因。這項診斷不送出 Stop 或寫入校正。

判定與門檻由 `host/calrun/tiltwatch.py`、`host/calrun/slipguard.py`、`host/rules/zeros.py` 和 `host/calrun/zerocheck.py` 維護。相機的靜止校正在 `host/camera/visionzero.py`。

## 陷阱

- **部署**：`delivery.json` 過期時，部署只提示 `--build-assets`（十個階段全重建，約 1 h 42 min）；實際只要 `npm run delivery`（約 3–5 min）。`assetsfresh --repair` 現在自動做這件事（`3c308b834`），在備妥步驟（`deploy-felix.sh --prepare-only`，跑在 jobdesk 上）而不是切換內（#13）。不要無條件加 `--build-assets`，先 `uv run python -m source.assetsfresh` 看哪個產物過期。 量好的表只量一次：`npm run delivery` 與備妥的 repair 之後跑 `source.publish`，把表與它的紀錄留在這台 Mac 的主庫（主庫自己的判定器仍拒絕就原樣放回；#581）。
- hwc 的 prune 在有兩個以上 release 時會把正在跑的 venv 刪掉（`venv_dir` 沒換行），症狀：部署後 hub 的 lazy import 失敗（`No module named 'hwc.ops.proc'`）。hw-console `7136ea4` 已修，本專案 pin 已升；若再現：`launchctl kickstart -k gui/$(id -u)/com.stewart2.<svc>`。
- 滑齒校正寫回後，host 的 frame `q` 曾不跟（腿 1 差 5.8°，issue #563）。探測留下的 `trim_frozen` 讓沒上電的 host 保留舊 trim，`157343830` 已修。

- 相機校正會比對量測期間的校正版本。驗證寫入 `zeros` 標記後，hub 更新記憶中的版本（`host/calrun/zerocheck.py` `adopt_rev`）。
- 模型誤差（FK、IMU 安裝、其他腿的殘餘）是常數＋傾角比例的混合；加一個常數傾角偏置參數會過擬合（腿 1 −11.4°），所以沒做。
- `cal restore` 還原的零點或圈數若和現行版本不同，會要求以 `cal vision-apply` 重新確認。
