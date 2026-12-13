# 幾何鑑別的原始資料（2026-12-01，REAL，store rev 88；對稱掃描 t、u 在 rev 92）

> 研究本文（誤差傳播、模型取捨、區域驗收、未解）：[`docs/geometric-identification.md`](../../../docs/geometric-identification.md)。操作步驟：[`docs/bringup.md` §4.2](../../../docs/bringup.md)。

本資料夾凍結了當天的全部錄製（含中斷的），讓研究本文的每個數字與圖都能重算：`records/` 是原始量測（不可再生），`study/` 與 `plots/` 是 `ident/geomstudy` 由它重算的結果（研究本文的表格只從 `study/` 印出，退役前由 `test_geomstudy` 檢查兩者一致；研究程式已於 phase 3 退役（#958），在 tag `archive/calib-pre-rewrite`）。各錄製當時的 `fit.json` 是舊模型的衍生物，不收。

## 重現

```bash
sh tools/run.sh -m 0.8 -o bench/results/2026-12-01-geomid/study 4 uv run python -m ident.geomstudy main anchor jumps variants load rep pilot --max-nfev 1000
uv run python -m ident.geomstudy plots doc
```

第一行重跑擬合（約 200 張靜照、12 個變體，在 felix）；第二行由 JSON 畫圖並把表格寫回研究本文的標記區塊。各步驟的內容見退役的 `ident/geomstudy`（tag `archive/calib-pre-rewrite`）；只重跑某些變體用 `variants --only A,B`。

| 檔案 | 內容 |
|---|---|
| `records/geom-1201X/stills.jsonl` | 第一行 `{header}`：錄製時 store 的 rev、零點、圈數、種子、train／test 數、`rho`（區域錄製）；之後一行一張靜照：`k`、`tag`（train／test／home）、`target`（主機的姿態，mm、deg）、`pre`（低 2° 的進場姿態）、`q`（六腿編碼器角，rad，含主機的校準零點）、`ids`、`px`（角點像素）、`frames`、`mono`、`at` |
| records/geom-1201X/link.json | 錄製怎麼結束（`ended`）與標頭 |
| `records/geom-1201d/scan-*.jsonl` | 受控掃描：一腿的負載沿 13 步直線穿過換邊；`leg`、`s`（路徑參數）、`pose`、`tau`（當時算的負載）、`q`、`ids`、`px`、`e`（當時 66 參數模型的誤差，僅供參考：`ident/geomstudy` 以模型 B 重算） |
| `records/geom-1201t/`、`records/geom-1201u/` | 腿 0–2、腿 3–5 的受控掃描（rev 92，`geomrec scan --legs 0,1,2`、`--legs 3,4,5`）：home，然後每腿一條經過 home 的直線，負載從 −10 走到 +10（15 張），每腿之間回 home；掃描列 `tag` scan，並帶 `leg`、`s`；其餘欄位同上 |
| `records/pilot-1201/` | 試行（rev 86）：`pilot.jsonl` 每張靜照的多幀偵測（`dets`）與編碼器角 `q1`、`q2`；`tags.json`、`poses.json` 是 train／test 分組與目標姿態；`calibration.json` 是當時的 store |
| `records/rep-1201/` | 重複性錄製（rev 86，5 個姿態各約 20 次隨機造訪）：`rep.jsonl`、`rep_tags.json`、`rep_poses.json`、`calibration.json`，格式同試行 |
| `start-calibration.json` | 錄製時的 store（rev 88）：擬合的起點 |
| `study/main.json` | 模型 B 在 d、f、h、i 上：每張靜照與掃描步的相機位姿、離 home 的距離、各腿負載、曲柄誤差（有／無背隙項）、視覺雜訊、尖端位移；區域評分卡；擬合的零點與背隙；共模診斷（`gauge`） |
| `study/anchor.json` | 相機錨點：store 模型下每張靜照「相機的位姿 − 編碼器 FK」、舊桿長造成的份、重新錨定的相機與前後的評分卡 |
| `study/jumps.json` | 相機直接量的背隙（退役的 `ident/geomstudy` jumps，不經擬合）：每張掃描靜照的曲柄誤差（錨定相機、CAD 腿）與負載；每條掃描每腿的兩側平均、跳變，以及「階＋共同斜率」擬合的 β、k |
| `study/variants/<模型>@<資料>.json` | 比較的模型與可觀性對照（退役的 `ident/geomstudy` experiments 的 `VARIANTS`）：各自的起點（store 或重新錨定的相機）、自由區塊、先驗、結束狀態、評分卡、`gauge` |
| `study/load.json` | 靜力負載（`kin/lash.py`）對完整重力模型的換邊一致性 |
| `study/rep.json` | 重複性：同一姿態多次造訪的誤差分散 |
| `study/pilot.json` | 試行只擬合視覺（鏡頭、板圖）前後的留出像素誤差 |
| `plots/distance.png` | 每張靜照最差腿的尖端誤差對離 home 的距離 |
| `plots/lash.png` | 掃描三腿扣背隙項前的誤差對負載，與擬合的 β/2·tanh(load/2) |
| `plots/jumps.png` | 相機直接量的誤差（減去各自負側平均）對負載，對稱掃描（1201t、1201u）每腿一條，1201d 只列在表中；虛線是 c + kL + β/2·sign L |

錄製一覽（哪些可用、為何中斷）見研究本文 §3。d、f、h、i 屬同一編碼器座標框（rev 88、同零點、圈數 [−2, 1, −2, 1, −2, 1]），是合併擬合的四筆；a、b、c、e、g 是中斷的錄製，保留作為事故紀錄。t、u 在 rev 92 下錄（rev 90 那次錯誤的 rezero 之後重設了腿 2、3，見研究本文 §9），只進 `jumps`：跳變與常數零點無關，所以不同 rev 的掃描可以並列。
