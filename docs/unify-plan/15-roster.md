# 15. Session 編制與決定（協調者，2026-11-29 11:4x）

> 每個 worker session 的角色、現在做什麼、stamp 後做什麼、何時停下回報，以及每項決定的理由。編制改變時更新本檔；進度與偏離仍記在 00-README §13 與 [`14-deviations.md`](14-deviations.md)。
> 協調者（本 session）：派工、審查、推 tooling 與帳本到 main；Master（`local_09822bd6…`）：擁有實機與時窗，排定 P1.10／H1。

## 編制

| session | 角色 | 現在 | stamp 之後 | 停下回報的條件 |
|---|---|---|---|---|
| **stamp-day-a** `local_f62dda31` | stamp 擁有者（**關鍵路徑**） | j21 第 12 階段 contacts 被拒（X50）→ 在 felix 修 (a) 壓入、(b) 代理缺口並迴圈 build＋contacts → j22 → 收割、驗證 → 回報「assets stamped」 | 無 | j21 失敗、felix 上 check_fresh 或 emu Balance 失敗 |
| **lane-m0-f** `local_f8a58224` | 合併列車操作者＋M0-F 分支 | 只在列車分支 tip 有變時才跑；改用 main 上的清單（含 5b，e5570efc） | 我下令後：`merge-train.sh --push-to main`（9 步）→ `closure-guard --stamp-day`，每個 digest 變化附理由 | rerere 解不了的衝突、fixup 過期 |
| **lane-a-p1** `local_47653c55` | Lane A：P1＋P1.10 工具；P1.10 的執行者 | X43：real link 寫入超時改由 250 ms 靜默預算推導、停頓只計數（P1.10 關鍵） | `x2-rerun lane-a` → P1.10 準備（10 §4，清單 6、7）；列車上 main 後：P0.8 重播（X45）→ USB 來回延遲計數器（X47b）→ H1 前先告知 Master、等時段 | stamp 與列車上 main 之前不碰 P1.10 |
| **lane-c-p4** `local_6273e9a3` | Lane C：deploy／entrypoints | lanewatch 加入 `deploy/install.sh`；legsd 退役後 URL 改指向 `real`（只 dry-run） | `x2-rerun lane-c` → sim deploy（P4.2c／d）→ 24 h sim | 不安裝 real 服務（屬 P1.10） |
| **lane-d-p2** `local_585eb67e` | Lane D：P2 影子孿生、P3.8 | rebase lane-d-p24c、p3-8-calibrate 到 Lane A 的 b1ec1b1c（X46），之後閒置 | `x2-rerun lane-d`、`lane-d-p38` → P1.10 後拍實機 3D 截圖；列車上 main 後：確認 test_verbs 的 derived-policy 測試綠（shadow 的 with_action real 列由第 3b 步 p3-8-calibrate 的 483ba034（原 c6486da7）帶進），再做 tapestat 逐腿 MIN_PEAK（X47） | — |
| **lane-tc-fix** `local_ba4f5477` | Lane E：P3 視覺／ChArUco、轉圈連續性 | 閒置；`host/cal/camnoise.py` 不准動 | `x2-rerun charuco`、`lane-e`（14 個 emu 測試要在 stamp 過的 assets 上綠） | 失敗原因不是 assets 過期 |
| **lane-cloud-hwc** `local_fd7e259c` | 雲端 lane：SD10＋SD2（Python 韌體模型與 C 逐位元一致） | SD2a-2a → 2a-3 → SD2b 收尾，推到 `sd2-on-train`；commit 訊息列出動到的 closure 檔 | `x2-rerun lane-cloud`；SD2 排下一個 stamp day | C／Python 差異解釋不了；SD10 需要改 |

## 決定與理由

1. **stamp 是唯一的關鍵路徑**：X2 擋住所有 plant／emu 測試，P1.10 又需要收割好的 assets。其他 lane 都排在它之後，不跟它搶雲端箱。
2. **j20 不跑了**：X40 已經由 j19 判定（哨兵值 nan＝網格距離在每個樣本都大於 1.5 mm），沒有任何決定取決於 j20 的確切最小值。
3. **列車清單以 main 為準**（e5570efc 補上 5b）：第 7–9 次跑用的是 lane-m0-f 的本地副本，從 main 跑 stamp day 會無聲漏掉 ChArUco。
4. **列車只在輸入變了才跑**：第 6–9 次除了 sha 變動之外結果相同；一直重跑只是浪費，也讓下游一直追 sha。
5. **SD2 排到下一個 stamp**（X44）：它改的是韌體模型的時序，`delivery.json` 取決於它；這次的 j21 是從 main 建 assets。也不在 P1.10 的關鍵路徑上（real 跑 C 韌體）。
6. **閒置的 lane 保持閒置**（D、E）：它們的分支都在列車上，stamp 前任何修改都會讓列車翻騰；session 保留，因為 stamp 後的重跑需要它們的脈絡。
7. **X43 是 P1.10 關鍵**：5 ms 的寫入超時不是從安全預算推出來的，而 real hub 用的是同一個常數；只在 real link 修，legsd 不改（P1.8 就退役，而且 Master 正在用它測）。
8. **實機時窗不停 lane**（使用者，經 Master）：lanewatch 只降級、永不停止；real hub 明確 `Nice` 0，lanewatch 不會降級它。
10. **列車分支在 stamp 前凍結**（X46）：疊在別人分支上的 lane，一旦底下又有新 commit，就會帶著過期的副本；Lane A 停在 25f665f8（X45 的文件＋測試，b1ec1b1c 是它的祖先），之後的工作（X45）只剩 P0.8 重播，等列車上 main 再做。破例只用在修補（例如 Lane D rebase 到 b1ec1b1c）。
11. **列車的 rebase 一次做到底**（X48）：疊起來的列車裡 rebase 一條分支，同一輪就要把所有下游一起 rebase（先用 `merge-base --is-ancestor` 查出整條鏈）；整條鏈都 rebase 完之前，列車不再跑。
9. **推到 main**：tooling 與帳本由協調者推（使用者的常設自主授權）；lane 交出分支＋sha；跨 session 的訊息不等於使用者核准。

## stamp day 順序

stamp-day-a「assets stamped」→ 協調者下令 → lane-m0-f：列車 `--push-to main`＋`closure-guard --stamp-day` → 各 lane 跑 `x2-rerun`（A、C、D、D-p38、E、charuco、cloud）→ Lane C sim deploy＋24 h → EA-P1 → 跟 Master 協調 P1.10（Lane A 執行 H1–H5）→ 依 07 §P4.6 修改 CLAUDE.md（協調者）。

**stamp-day 批次的 closure 改動**（只在 `closure-guard --stamp-day` 那次一起上）：`stamp-minjerk` 82b05224（X69：`plan.py` 改 import `host/minjerk.py`，one-definition 守衛同 commit 翻為通過）；`stamp-engine`（X69 擴充：Host 為唯一引擎、`plan_move` 為唯一 move 規劃器，刪 `rigengine.Engine`／`start_ramp`）；平台實機 stream 的 budget 表（若需新 assets 階段）；下一個 stamp day 的 headroom 匯出、X59 扭矩約束抽出、SINK_MM、ERR 重校。

## 運動控制（16-motion-control.md，2026-11-29 12:2x 加入）

| session | 新工作 | 時機 | 理由 |
|---|---|---|---|
| lane-c-p4 | M5：TOPP-RA vs plan_move、Ruckig vs streambudget（研究碼只在 `design/motion/`，新分支 `motion-study`） | 現在；stamp 到了先做自己的 x2-rerun／deploy | 閒置到 stamp；研究不碰 `host/`（plan.py 在 closure），跟列車零衝突。本來要開新 session，app 在使用者經 Remote Control 且有 cron 時拒絕開 |
| lane-a-p1 | M1：real／emu 路徑有沒有 EASE-from-rate-0 的稽核（唯讀）；M8：把 26 個驗收動作寫成 `host.client` 指令交給 Master，向 Master 要 W-M 時段 | M1 現在；M8 在 P1.10 之後 | Lane A 寫了 real link，最快找到整形。**實機時窗由 Master 排時段並執行**（使用者規則），**每次上電要使用者明確同意，由 Master 取得** |
| lane-tc-fix（Lane E） | M7 驗收工具（新分支 `motion-accept`、只加新檔）→ 列車上 main 後 M2 → M4（含 C1 scripts-motion）→ SD-motion 的 M3 | M7 現在 | verbtable／realcmd／shadow 都是它寫的；M2、M3、M4 動同一批檔，只能一個寫入者 |

## 17:3x 加派

| session | 新工作 | 理由 |
|---|---|---|
| lane-c-p4 | X52 前置研究（`x52-study` 分支，只放 `design/x52/`，從 stamp 分支開 worktree，不推 stamp 分支）：79 個外凸警告約 13 種零件，每種給修正後的外凸與最壞點、橋過什麼、≤ 48 塊的最便宜修法（CoACD／平面切／基本幾何）、覆蓋閘、塊數增量，最後提出 SD-motion 的 Rule 表 | M5 結案後閒置；stamp 前其他 lane 都凍結，這件不碰列車、只用 felix 空槽（≤ 8 槽，stamp 優先），把 SD-motion 的 X52 從「待調查」變成「照表做」 |

## 17:4x 等待稽核（使用者：等的都要有理有據，不等空氣）

原則：**凍結的是列車分支，不是人**（修正決定 6、10 的過度解讀）。凍結只禁止在列車上的分支加 commit；新工作一律從 `origin/train-step6`（6 步合併後的狀態）切新分支，列車上 main 後 `git rebase --onto origin/main origin/train-step6`。只有真的依賴 stamp 的部分（要用到 plant／emu 或 stamp 過的 assets 的測試）才等。

| session | 原本在等 | 依賴是真的嗎 | 現在做 |
|---|---|---|---|
| lane-m0-f | stamp → 推列車 | 不完全：stamp 分支加了 4 個依賴（networkx、manifold3d、rtree、mapbox-earcut），uv.lock 衝突現在就能預演 | 在 stamp tip 上預演列車（`--base origin/claude/awesome-moore-8b8767`），讓 rerere／fixup 記錄解法 |
| lane-d-p2 | 列車上 main → X47 | 否：stamp 不碰 tapestat | X47 分支 `x47-perleg`（從 train-step6 切）；test_verbs 的 derived-policy 現在就在 train-step6 上跑 |
| lane-tc-fix | 列車上 main → M2a… | 大多不是：verbtable／motion／streambudget／accept 跟 stamp 不衝突 | `motion-m2a`：M2a、vmax ratio、M6 換號煞車＋純測試；sim／emu 驗收等 stamp |
| lane-a-p1 | 列車上 main | 程式不用等 | X47b USB rtt 計數器（`x47b-rtt`）；P0.8（需要 main，X45）與 P1.10（Master 時窗＋使用者同意）才是真的等 |
| lane-cloud-hwc | SD-motion | 整合不用等 | `sd-motion-pre`＝stamp tip＋SD2＋SD10：衝突、closure 清單、lint |
| lane-c-p4 | — | — | X52 前置研究（17:3x） |
| stamp-day-a | — | — | X56 修正，felix 探測 → j27 |
| Master | P1.10、W-M | 是：要 stamp＋列車上 main＋使用者明確同意上電 | — |
| 協調者 | CLAUDE.md 修改 | 是：07 §P4.6 定在 P1.10 之後 | — |

## 17:5x 實機時窗重排（使用者常設同意，經 Master：上電量測不需再逐次同意）

| 時窗 | 內容 | 為什麼現在 | 誰分析 |
|---|---|---|---|
| W-A M3 速度掃描（約 6 min，Master 修正） | 12 個認證邊緣姿態在 150／200 來回＝24 個 run（加上既有的 60／250 共 4 檔；EASE 讓短程移動到不了峰值，見 16 §5） | M3 的 vmax 250 目前只靠模型；實機每腿追蹤誤差與 lag 隨速度的關係是 SD-motion 定 vmax 的依據 | Lane E |
| W-B X47 逐腿 lag | 每條腿單獨在 250 來回，幅度取該腿該方向最大的認證值、上限 25°（felix singleleg.json），×2 | 全腿一起動時有些腿幾乎不動，正是 X47 的偏差來源；單腿動作讓每條腿都有乾淨的 lag | Lane D |

時機：j27 在雲端跑的時候做（stamp 的 felix 建置是關鍵路徑，時窗內 lanewatch 會降它的優先權）。
仍要等、而且有真的依賴：X47b 實機 rtt、real:$PORT 的 verb table dry、H1：都要 real hub 擁有序列埠＝要停 legsd＝P1.10 本身，而 P1.10 的前置（10 §4.0）是 stamp lane 綠、部署 sha 的 EA-RC 綠、sim 服務 24 h。重跑 26 個驗收基準：不需要（基準已是 52 次 legsd run 的最差值）。

## 17:5x lane 交付（等列車落地後 `git rebase --onto origin/main origin/train-step6`）

| 分支 | 交付 | 尚未做／等什麼 |
|---|---|---|
| `x47b-rtt` 3ec5140e | X58 在途深度 floor-step 見證：DEPTH_WIN 40、ARM 80、UNDO 80、purge 邊界 20 ms；每次掉包丟 49 個樣本；test_link_rtt 18 項通過 | 下一步：用 felix 上既有的實機 STATUS log 重播，量真實資料的假 step 率（不需要 hub） |
| `motion-m2a` 281f721c | M2a `host/planpeak.py` 逐腿峰值與 binder；每段動作的 vmax（移除全域 --ratio）；M6 用換號旗標煞車，run-out 38.6 → 8.6 mm | 下一步：scripts certify 的取樣軌跡 binder、把煞車後的 settle 釘住；grid rerun 與 emu 驗收等 stamp |
| `x47-perleg` 7459b18a | X47／X61：delay 取「動得夠快的腿」的平均，W-B 25/25 次等於該腿自己的 lag；accept pins 依新規則重算（roundtrip 2.707 → 2.497、sequence 1.637 → 0.651，舊值存在 `x47` 欄位） | 無；Lane D 閒置屬實（x2-rerun 等 stamp，p38 等 P1.10） |
| `motion-m2a` 642b99bf | W-A（M3）：150／200 實際峰值對規劃 ±5%、對齊 lag 後誤差 0.93 → 1.15°；250 是否卡住，這份資料判不了 | 等 W-C（Master：60／150／200／250 × 6 軸 × 3，dur ≥ 0.5 s）→ Lane E 分析 |
| legsd（felix `~/tmp/sp2/z-wt`）9f6172e0 | X62 hotfix 已部署：write 80 ms、run_stat 移到 worker 行程；launchd `com.stewart2.legsd`，ProcessType Interactive、nice 0、沒有 KeepAlive、不在 LaunchAgents（P1.10 用 `launchctl bootout` 接手）；`lg start` 會 kickstart | 下一個時窗驗證 run 結束時不再斷線；過渡 guard：六軸 ≤ 200 在 FRAC 0.85、z／yaw 250 在 FRAC ≤ 0.8，直到 Master 把每軸 FRAC 寫進 `wc-frac.json` |
