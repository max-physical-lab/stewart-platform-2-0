# 滑齒管線：IMU 哨兵 → 稀疏腿求解 → 相機

腿的輸出齒滑掉（讀數 = 真值 − δ，δ 為曲柄角度）。設計順序（使用者 2026-12-11）：① IMU 常駐，回答「有沒有滑」；② 未知 1／2／3 腿，一個演算法偵測並修正；③ 解不開就交給相機（`calrun.vision.*`，獨立模組，不變）。

## 零件（每個動詞一個主人）

| 層 | 檔案 | 做什麼 |
|---|---|---|
| 偵測 | `host/calrun/tiltwatch.py`（判定 `host/rules/zeroswatch.py`） | 伴隨執行緒，hub 啟動即開（`cal tilt-watch --no-on` 停到下次啟動），每 30 s（`suspect` 後 10 s）在靜止時取一次 IMU 視窗（`restwindow.still_read`，與錄製共用串流閘），以 200 Hz 網格算一次殘差（板傾角對讀數 FK）。連續 `CONFIRM_HOLDS`=3 次超過 `THRESHOLD_DEG`=1.5° 才 `doubt`：`zerocheck.owe` 欠零點（Enable 拒絕）；通電時板子原地保持、不釋放（fault-holds-power）。讀數 FK 不閉合記 `unclosed`（不算、不動連續計數，#543）。靈敏度隨板傾角下降，見 `tests/test_restwindow.py` 的 #543 下限。盲點：整齒三腿交替滑移時傾角恰為 0（#1030，由相機守衛補）。逐次記入 `tiltwatch.jsonl`；`cal.tilt` 欄與控制頁狀態列告知修正指令。動詞 `calrun.tilt.watch` |
| 相機守衛的 IMU 否決 | `host/calrun/slipguard.py` `_imu_denies` | 相機連 K 列說某腿差 ≥ `SAFE_DEG` 要跳閘前，靜止（`mode idle`）時先用 `restwindow.gravity_window` 取 1 次重力（同一視窗在 `REUSE_S` 內可再用）：讀數貼合重力（≤ `CLEAN_DEG`）、相機宣稱的姿態不貼（≥ 3×`CLEAN_DEG` 或 FK 不閉合）→ 不跳閘（有人移動校正板，#585），同一宣稱 60 s 內不重問。取不到重力、機器在動、宣稱不改變傾角（yaw、高度）→ 照舊跳閘。frame 不顯示，`slipguard.denied` 留最近一次 |
| 求解 | `host/calrun/slipsolve.py`（純函式） | 假說＝腿子集（≤3）＋曲柄偏移。逐腿數網格搜尋（`host/calrun/imusearch.py` 的核）再最小平方細化；分數＝n·misfit²/σ² ＋ `PENALTY`×腿數；活著的假說＝分數在最佳者 `LIKELY` 以內。只剩一個且 ≥2 姿態才是 `slip`。`plan_probe` 選能最大分開倖存者的相對動作 |
| 流程 | `host/calrun/slipflow.py` | `zero.apply` 的來源 `slip`：取讀數→解→模糊就探測（六腿相對 `Nudge`，±`PROBE_DEG`，真姿態須留在 `TASK_BOX`）→最多 `ROUNDS` 輪→唯一且 ≤`APPLY_MAX_LEGS` 才經 `calwrites.zero_from_truth` 寫回。多腿、模糊、解不釋：`Refused … the camera's` |

重力只給板傾角（每姿態 2 個數），一個姿態約能點出一條腿；所以至少 2 個姿態，且「一腿」最可信。傾角看不到的滑（偏航、平移，≥3 腿）永遠不會被這層點名，由求解器的「解不釋」或相機接手。

## 門檻（量過，不是猜的）

| 常數 | 值 | 出處 |
|---|---|---|
| `slipsolve.CLEAN_DEG` | 1.0° | 乾淨校準靜止時的傾角底：REAL 0.4–0.7° |
| `slipsolve.SIGMA_DEG` | 0.4° | 一個姿態的傾角雜訊（holds 中位數 0.33°） |
| `slipsolve.MODEL_REL` | 0.10 | FK 模型誤差隨板傾角成長：真假說殘差為傾角的 6–18%，中位 7.5%；每姿態容許 hypot(0.4°, 0.10·傾角) |
| `slipsolve.PENALTY` / `LIKELY` | 15 / 9 | 真實樣態模擬（12 次/格）：一腿 11/12 對、0 錯；兩腿 4 對 3 錯；三腿 1 對 6 錯 → 只自動寫一腿 |
| `visionlimits.LIMIT`（`host/cal/visionlimits.py`） | 0.6° | 曲柄逆著馬達走（原跳齒監看的門檻，已移至視覺判定） |
| `imuturn.OK_DEG / APART_DEG` | 2.5° / 5.0° | 整圈搜尋：最佳須 ≤2.5°，其他選擇須 ≥5° |
| `zerocheck.SAFE_DEG` | 11.25° | 相機確認「沒有整圈錯」（半個齒距）；小於它的滑只算精度問題 |

四個寫入者的數字互不相干：這是已知債（見 issue「four zero writers」）。

## REAL 驗證（2026-12-11，felix，注入＝`cal zero --source manual` 讓校準與實體不一致）

- 腿 4 −25°：兩個姿態修到約 1°，無相機。
- 腿 3 +15°（D）：4 個姿態、25 s，`slip` 一腿 −13.3°（真值 −15），寫回後哨兵傾角 1.28°（殘差 1.7°）。估計誤差約 ±2°，與模型誤差同量級；精度交給相機。
- 腿 1 +8°（C2，只靠重力）：6 次探測後 `ambiguous`——[腿 1, −10.0°] 對 [腿 0, +9.6°]。相鄰兩腿一升一降對板傾角的影響幾乎同向，差異落在偏航／平移，重力量不到。
- 腿 1 +8°（C2g，12-12，加陀螺 hop，每軸容差見下）：5 個姿態、4 次探測，`slip` 只點名腿 1，−5.79°（真值 −8；寫回後哨兵腿 1 −2.22° 對原讀數 −3.04°，差 0.8°，哨兵傾角 0.93°）。同一判定在容差未調前：兩次都沒點對（一次三腿過擬合 [0,2,4]，一次 `unexplained`）。
- 腿 2 +10°（A）：只靠重力兩腿模糊，估計偏差 −6.2 對 −10；陀螺版未重跑。
- 小滑也有傾角訊號時才會被偵測：一次注入沒生效（見下），所以「8° 偵測不到」的早先結論作廢。

## 陀螺 hop（12-12）：量到什麼，為什麼容差是現在這樣

- **加速度計不能用**：雙胞胎（腿 0 +8 對腿 1 −8）的平移訊號約 2.4 mg，FK 對實測的動態殘差中位 47 mg（18–23 Hz 振動、槓桿臂、偏置）。負面結論，有數據。
- **陀螺的旋轉**（兩姿態之間，含偏航）能分開重力分不開的腿：模擬與錄製的乾淨 hop（273 個）殘差 0.087°/軸。
- **現場 hop 的 FK 誤差比錄製大一個量級**：探測大步（9–11° 的板旋轉）時，真假說的 FK 旋轉與陀螺差 x 軸 1.6–2.0°、y ≤0.4°、z（偏航）0.02–0.28°。同一個 hop 對重力的變化一致到 0.41°，FK 的差 1.53°：所以陀螺是對的，錯的是兩個姿態各自約 0.6–0.8° 的 FK 傾角誤差（互相不抵消）。原因部分是驅動器背隙（`kin/lash.py`，每腿 0.7–2.3°；線上校準檔沒有辨識值）：用 273 個乾淨 hop 擬合 β＝[3.5, 3.6, 3.6, 1.9, 3.7, 2.4]°，留出集殘差 0.096→0.063，但只把現場 hop 誤差從 1.96° 降到 1.65°，不是主因。另一部分是放開／持住的讀數差：每次 `power release` 讀數移 0.4–1.1°（腿 1、3、5、0、2 都見過）。
- 所以容差：x、y 軸＝`hypot(0.12, 0.15·|hop|)`，z 軸＝0.25°（`SPIN_TILT_REL`、`SIGMA_SPIN_YAW_DEG`）；規劃器的分離度用同樣的權重。容差放寬前，陀螺把真假說判死（單一 hop 的 chi² 77–90），改過之後點對腿 1。
- **hop 的取樣**：串流要在動作之前就在流（`imuturn.listening`，從第一次 Enable 前開始），否則 hop 從動作 1–2 s 後才開始（讀短 1.1°）。原始樣本行記在 `slip_hop` 列，可離線重播。
- 雙胞胎的偏航差：真假說 z 誤差 +0.12°，雙胞胎 −0.35°（差 0.47°）；容差 0.25° 下約 2σ，所以單一 hop 分不開，要靠多次探測。

## 陷阱

- **部署**：`delivery.json` 過期時，部署只提示 `--build-assets`（十個階段全重建，約 1 h 42 min）；實際只要 `npm run delivery`（約 3–5 min）。`assetsfresh --repair` 現在自動做這件事（`3c308b834`），在備妥步驟（`deploy-felix.sh --prepare-only`，跑在 jobdesk 上）而不是切換內（#13）。不要無條件加 `--build-assets`，先 `uv run python -m source.assetsfresh` 看哪個產物過期。 量好的表只量一次：`npm run delivery` 與備妥的 repair 之後跑 `source.publish`，把表與它的紀錄留在這台 Mac 的主庫（主庫自己的判定器仍拒絕就原樣放回；#581）。
- hwc 的 prune 在有兩個以上 release 時會把正在跑的 venv 刪掉（`venv_dir` 沒換行），症狀：部署後 hub 的 lazy import 失敗（`No module named 'hwc.ops.proc'`）。hw-console `7136ea4` 已修，本專案 pin 已升；若再現：`launchctl kickstart -k gui/$(id -u)/com.stewart2.<svc>`。
- 滑齒校正寫回後，host 的 frame `q` 曾不跟（腿 1 差 5.8°，issue #563）：探測留下的 `trim_frozen` 讓沒上電的 host 保留舊 trim。`157343830` 已修（凍結只約束有上電的機器）；驗證仍可對照哨兵的校準讀數（`slipwatch.jsonl`）與 frame `q`，兩者應一致。

- `cal status` 讀的是檔案 rev；`zero.apply` 的 `expect_rev` 比的是 hub 記憶中的 rev。相機零位檢查寫 `zeros` 標記會讓檔案 rev +1，修復前記憶不跟（`host/calrun/zerocheck.py` `adopt_rev`）。症狀：注入被 `Refused: calibration rev N, the page has N+1` 默默拒絕，下一次求解就判「乾淨」。
- 模型誤差（FK、IMU 安裝、其他腿的殘餘）是常數＋傾角比例的混合；加一個常數傾角偏置參數會過擬合（腿 1 −11.4°），所以沒做。
- `cal restore` 只改檔，板子 ORIGIN 不變；還原之後要再 `cal zero --source manual`（truth＝讀數−注入量）。
