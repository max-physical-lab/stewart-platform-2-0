# 滑齒偵測：IMU 哨兵與相機守衛

腿的輸出齒滑掉（讀數 = 真值 − δ，δ 為曲柄角度）。IMU 只偵測（2026-12-13 重寫）：常駐回答「有沒有滑」；修正一律由相機的板校正（`calrun.vision.*`）。IMU 求解滑腿的稀疏求解器與 `zero.apply` 的 `slip` 來源已移除（#958，標籤 `archive/calib-pre-rewrite` 可取回）。

## 零件（每個動詞一個主人）

| 層 | 檔案 | 做什麼 |
|---|---|---|
| 偵測 | `host/calrun/tiltwatch.py`（判定 `host/rules/zeroswatch.py`） | 伴隨執行緒，hub 啟動即開（`cal tilt-watch --no-on` 停到下次啟動），每 30 s（`suspect` 後 10 s）在靜止時取一次 IMU 視窗（`restwindow.still_read`，與錄製共用串流閘），以 200 Hz 網格算一次殘差（板傾角對讀數 FK）。連續 `CONFIRM_HOLDS`=3 次超過 `THRESHOLD_DEG`=1.5° 才 `doubt`：`zerocheck.owe` 欠零點（Enable 拒絕）；通電時板子原地保持、不釋放（fault-holds-power）。讀數 FK 不閉合記 `unclosed`（不算、不動連續計數，#543）。靈敏度隨板傾角下降，見 `tests/test_restwindow.py` 的 #543 下限。盲點：整齒三腿交替滑移時傾角恰為 0（#1030，由相機守衛補）。逐次記入 `tiltwatch.jsonl`；`cal.tilt` 欄與控制頁狀態列告知修正指令。動詞 `calrun.tilt.watch` |
| 相機守衛的 IMU 否決 | `host/calrun/slipguard.py` `_imu_denies` | 相機連 K 列說某腿差 ≥ `SAFE_DEG` 要跳閘前，靜止（`mode idle`）時先用 `restwindow.gravity_window` 取 1 次重力（同一視窗在 `REUSE_S` 內可再用）：讀數貼合重力（≤ `CLEAN_DEG`）、相機宣稱的姿態不貼（≥ 3×`CLEAN_DEG` 或 FK 不閉合）→ 不跳閘（有人移動校正板，#585），同一宣稱 60 s 內不重問。取不到重力、機器在動、宣稱不改變傾角（yaw、高度）→ 照舊跳閘。frame 不顯示，`slipguard.denied` 留最近一次 |


## 門檻（量過，不是猜的）

| 常數 | 值 | 出處 |
|---|---|---|
| `slipsolve.CLEAN_DEG` | 1.0° | 乾淨校準靜止時的傾角底：REAL 0.4–0.7° |
| `slipsolve.SIGMA_DEG` | 0.4° | 一個姿態的傾角雜訊（holds 中位數 0.33°） |
| `slipsolve.MODEL_REL` | 0.10 | FK 模型誤差隨板傾角成長：真假說殘差為傾角的 6–18%，中位 7.5%；每姿態容許 hypot(0.4°, 0.10·傾角) |
| `visionlimits.LIMIT`（`host/cal/visionlimits.py`） | 0.6° | 曲柄逆著馬達走（原跳齒監看的門檻，已移至視覺判定） |
| `imuturn.OK_DEG / APART_DEG` | 2.5° / 5.0° | 整圈搜尋：最佳須 ≤2.5°，其他選擇須 ≥5° |
| `zerocheck.SAFE_DEG` | 11.25° | 相機確認「沒有整圈錯」（半個齒距）；小於它的滑只算精度問題 |

四個寫入者的數字互不相干：這是已知債（見 issue「four zero writers」）。

## 陷阱

- **部署**：`delivery.json` 過期時，部署只提示 `--build-assets`（十個階段全重建，約 1 h 42 min）；實際只要 `npm run delivery`（約 3–5 min）。`assetsfresh --repair` 現在自動做這件事（`3c308b834`），在備妥步驟（`deploy-felix.sh --prepare-only`，跑在 jobdesk 上）而不是切換內（#13）。不要無條件加 `--build-assets`，先 `uv run python -m source.assetsfresh` 看哪個產物過期。 量好的表只量一次：`npm run delivery` 與備妥的 repair 之後跑 `source.publish`，把表與它的紀錄留在這台 Mac 的主庫（主庫自己的判定器仍拒絕就原樣放回；#581）。
- hwc 的 prune 在有兩個以上 release 時會把正在跑的 venv 刪掉（`venv_dir` 沒換行），症狀：部署後 hub 的 lazy import 失敗（`No module named 'hwc.ops.proc'`）。hw-console `7136ea4` 已修，本專案 pin 已升；若再現：`launchctl kickstart -k gui/$(id -u)/com.stewart2.<svc>`。
- 滑齒校正寫回後，host 的 frame `q` 曾不跟（腿 1 差 5.8°，issue #563）：探測留下的 `trim_frozen` 讓沒上電的 host 保留舊 trim。`157343830` 已修（凍結只約束有上電的機器）；驗證仍可對照哨兵的校準讀數（`slipwatch.jsonl`）與 frame `q`，兩者應一致。

- `cal status` 讀的是檔案 rev；`zero.apply` 的 `expect_rev` 比的是 hub 記憶中的 rev。相機零位檢查寫 `zeros` 標記會讓檔案 rev +1，修復前記憶不跟（`host/calrun/zerocheck.py` `adopt_rev`）。症狀：注入被 `Refused: calibration rev N, the page has N+1` 默默拒絕，下一次求解就判「乾淨」。
- 模型誤差（FK、IMU 安裝、其他腿的殘餘）是常數＋傾角比例的混合；加一個常數傾角偏置參數會過擬合（腿 1 −11.4°），所以沒做。
- `cal restore` 只改檔，板子 ORIGIN 不變；還原之後要再 `cal zero --source manual`（truth＝讀數−注入量）。
