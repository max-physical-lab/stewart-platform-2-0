# Phase 1 結果索引：每個數字在哪、怎麼重現

`design/out/` 不進 git；本檔是它的索引（同一份在 `design/out/README.md`）。路徑相對 `design/out/`；`cloud/<sha>/` 是在那個 commit 上跑、由 lane／cloud-batch 拉回的副本（內部結構 `design/out/…`，以下省略）。重現指令照文檔寫到 `design/out/<預設路徑>`，不是 `cloud/<sha>/`。數字以 95 % 區間的文檔為準；本檔只指路。

## 標題數字（README〈現況〉）

| 模式 | 數字 | 資料 | 重現 | 文檔 |
|---|---|---|---|---|
| Balance | 標稱 1000/1000 | `cloud/f14934bd/limits/mc_r`（基準 `cloud/292a0bd5/limits/mc_base2`） | `sh tools/lane.sh 12 uv run python -m balance.montecarlo -n 1000 -j 12 -o design/out/limits/mc` | [balance-limits](balance-limits.md) |
| Balance | 雜訊 2–4 px 991/1000 | `cloud/f14934bd/limits/mc_r_n24` | 同上加 `--noise 2:4` | 同上 |
| Balance | 延遲 80–145 ms 964/1000 | `cloud/cf1beb72/limits/mc_f_lat` | 同上加 `--latency 80:145` | 同上 |
| Balance | 3×＋3× 948/1000 | `cloud/cf1beb72/limits/mc_f_n39` | 同上加 `--latency 60:120 --noise 0.6:3.0` | 同上 |
| Catch | 落下 golf 98.5／97.9 %、pingpong 97.9／97.6 %（σ 0.023／0.05°，1296 次） | `cloud/e637b0de/catching/final-{golf,pingpong}/frontier-default-lv{0.0266,0.0577}.json` | `uv run python -m catching.frontier --ball golf --level-scale 0.0577 -n 24 -j 16 -o design/out/catching/final-golf`（雲端；`0.0266`＝σ 0.023°） | [catching-frontier](catching-frontier.md) |
| Catch | 拋接 vh 500 迎面 57.1 %、側向 37.8 %（336 次） | `cloud/e637b0de/catching/final-throw/frontier-default-vh500p{180,90}.json` | 上式加 `--h 100 300 1000 2000 --r 0 40 80 120 --phi 0 30 -n 12 --vh 500 --psi 180`（側向 `--psi 90`） | 同上 |
| Return | P(≤ 300 mm) 板下相機 0.332（範圍瞄準關 0.318） | `return/bench_z300_p1b.json`（`_z0_p1b`） | `sh tools/lane.sh 30 uv run python -m returning.bench -n 4 --tag _z300_p1b`（關：`--zone 0 --tag _z0_p1b`） | [return](return.md) §0 |
| Return | 邊緣魚眼 H1 0.554（關 0.550） | `return/bench_ext3_fish180_z300_p1b.json`（`_z0_p1b`） | 上式加 `--sensor ext3_fish180` | 同上 |

## 次要數字

| 主題 | 資料 | 文檔 |
|---|---|---|
| Balance 梯子（golf／pingpong）、`windy` | `cloud/cf1beb72/limits/{golf_f,pp_f,mc_f_windy,w_f,mc_f,mc_f_n12,mc_f_n24}` | balance-limits〈梯子〉〈windy〉 |
| Balance 2 Hz 桌搖雙峰 | `cloud/7a6f48c5/limits/s_*`；之前 `cloud/53c8ead8/limits/{golf,pp}_base` | balance-limits |
| Balance 延遲／雜訊「之前」欄 | `cloud/53c8ead8/limits/mc_{lat40_80,noise1_2,noise2_4,breezy}` | balance-limits |
| Balance 校準需求 | `cloud/bb940c38/limits/sens_{servo,ball,level}`、`cloud/034a7a8b/limits/sens_{camera,level2}`、`cloud/c7a4f8b2/limits/sens_stamp`；表＝`balance.sensitivity report <這些目錄>` | balance-limits〈校準需求〉 |
| 手勢上限 1200/1200 | `cloud/53c8ead/capcheck/caps` | balance-limits〈手勢〉 |
| 穩定性電池 | `cloud/1eda80ba/stability` | balance-limits〈穩定性電池〉 |
| 基準不隨 weld／proxy 變 | `cloud/d1726a9/{baseline,limits}`、`cloud/53c8ead/limits/mc_base` | balance-limits |
| 球平衡驗證、感測、擾動 | `balance/` | [simulation](simulation.md) |
| Catch 校準需求 | S3 `jobs/7116811d-*/out/design/out/catching/sens-*`（本地沒有）；表＝`catching.sensitivity` | catching-frontier §2 |
| Bring-up selftest | `cloud/e637b0de/validate_*` | [bringup](bringup.md) |
| Return 感測階梯、oracle 0.517 | `cloud/27dad0b/return`、`cloud/3abfd93/return`、`cloud/800f166/return`、`cloud/891721c/return` | return §6.3–6.4 |
| Return 校準需求 | `cloud/5746a937/return/bench_s_*`、`cloud/b4d56dae/return/bench_s_*` | return §0 |
| Return 衝程牆 | `return/{envelope,zone,zone_relax,reach}.json`；`cloud/d3bfb190/return/culprits.json` | return §0、§6.5 |
| Return belief A/B | `cloud/371b366f/return` | return §0 |
| Return 研究紀錄 | `return/{audit,wait,prior*,pairs*,sensitivity}.json` | return §3–§6 |
| 錘擊響應、Type-2 奇異 | `cloud/20761d1/taps`、`cloud/58ccfa0/taps`、`singular/` | [impulse-singularity](impulse-singularity.md) |
| 外部相機研究 | `extcam/`、`cloud/40788e7` | [hardware/extcam](hardware/extcam.md) |

## 程式讀的輸入（別刪）

`space_tasks.json`、`bench_poses.json`（space）；`mech.json`、`sim_{sway,fast}_rate800_skew1.json`（`mech.plots`）；`method-cache/`（design.method）；`runs/`（回放頁）；`live/`（即時 session 快照）；`studies/`（design.run）；`cloud/{cpu,mem}-learned.tsv`、`cloud/kpi.jsonl`、`cloud/usage/`、最新的 `cloud/batch-*`、`cloud-queue*.journal`（cloud-batch、clouddash）。

## 已歸檔（S3 `s3://sp2-artifacts-967512079054/archive/phase1/<原路徑>`）

2026-10-21 移出，副本以檔數與位元組驗證過；取回 `aws s3 sync s3://…/archive/phase1/<路徑> design/out/<路徑>`。內容：`felix/`（退役機的回拉）、`asset-backup-c122d0a`、`assets_8f3e7b9a`、`cloud/` 其餘 commit 目錄與 `work-*`（多為 web/assets 副本）、舊 `cloud/batch-*`、`validate*/`（e637b0de 之前的 selftest）、`limits/`（舊 plant 的梯子與 MC）、`sim_*`（`mech.plots` 不讀的）、design 研究殘留（`dense*`、`final*`、`threshold*`、`home_scan*`、`qgrid*`、`select*`、`verify_*`…）、`return/` 的舊 bench 與子目錄、`ux-live/`、`taps/`、`gate/`、所有 `*.log` 與舊 `cloud-queue-*` 佇列。

## 文檔與資料不符（2026-10-21 查）

- 文檔提到但本地與 S3 歸檔都沒有：`catching/oracle.json`、`catching/stroke.json`、`balance/impact.json`、`multirate/report.md`、`delivery/compare.json`、`felix/7ba7615/bench_r{1,2}.json`（architecture，JS 時代）；各以文檔的指令重生。
