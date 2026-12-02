# 449 · Run／Go 的認證延遲（felix，2026-12-02）

量測對象：host 的認證 worker（`host/safety/certify.py`，程序 `host.served.certjobs:Walks`）上，Run 與 Go 等待的呼叫。
程式碼 commit `0d8ada52`（felix 的部署樹 `~/deploy/sp2-0d8ada52d1d1`）。不經 server、hello、`delivery.json`。
原始資料與探針：`docs/process/449-run-latency.raw/`（見〈原始資料〉）。
後續：commit `7b396b97` 在 session 啟動時預熱 certify worker（`RealLive._warm_certify`）。**本量測不含該 commit**，其效果未量。

## 結果（秒；中位數，括號為 min–max，各 5 次；現行探針：`run1-rerun.json`、`run2.json`）

| 路徑 | 階段 | 冷（worker 第一次呼叫；組成未拆分：spawn + Walks 建置） | 暖（同 worker 第二次起） |
|---|---|---|---|
| Run `excite` | script_check ＋ plan_home | 15.37（14.74–18.60） | 6.39（6.32–6.74） |
| Run `wave` | 同上 | 26.59（25.09–28.32） | 17.62（17.21–20.28） |
| Run `brown` | 同上 | 23.24（21.77–23.56） | 13.31（13.15–14.02） |
| Run `chirp` | 同上 | 13.40（13.34–13.93） | 4.66（4.53–5.11） |
| 零長度 plan_home（起點＝終點） | plan_home | 8.85（8.71–9.17） | 0.00 |
| Go（HOME→HOME+10 mm z，`realmove._ask`） | plan_home | 9.30（8.89–10.43）拒絕前耗時 | 0.01（拒絕前耗時） |

前一次量測（`run1-earlier-probe.json`，較早探針版本，同 commit）：excite 14.86（14.60–19.75）／6.01；wave 26.92（25.81–30.51）／17.79；brown 22.31（21.87–22.82）／14.66；chirp 14.01（13.83–15.03）／4.70。與現行量測差 0.4–1.4 s，差異來源未歸因。

- 冷−暖差（現行）：excite 8.98、wave 8.96、brown 9.93、chirp 8.75 s；前次：8.86、9.13、7.65、9.31 s。兩次合併範圍 7.65–9.93 s。零長度 plan_home 冷−暖 8.85 s。
- 拆分（Run）：script_check 占總時間，中位數 99.8 %（現行）／99.7 %（前次），各格最低 79.8 %。最低值兩次都出現在 excite 冷 rep 0：現行總 18.60 s、plan_home 3.709 s，占 79.8 %；前次總 19.75 s、plan_home 2.896 s，占 85.1 %。原因未查。除這兩個 outlier，冷 Run 的 plan_home 為 0.037–0.098 s，暖 Run 為 0.004–0.018 s。
- Run 一次做 **2 次認證**（script_check、plan_home），`Worker.call` 計數確認；Go 做 **1 次**（plan_home）。
- `certifying` 幀：Go（realmove.start）、Run（realscripts.start，script 與 record）與 Balance（realmodes.start）都設 `live.planning = certify.Watch`，幀由 `realframe._planning` 讀出。Run 的兩次認證（script_check、plan_home）共用一個 Watch：百分比整段單調不回退（script_check 佔 0–90 %、plan_home 佔 90–100 %）；此前的量測（上表）是在這之前的版本上做的，不含此行為。

## 讀數（只列數字）

- 冷 worker 的第一次呼叫比暖的多約 7.7–9.9 s（各腳本，兩次量測合併）；零長度 plan_home 第一次多 8.85 s。組成（spawn、Walks 建置、其他）未拆分，因此不宣稱哪一項佔多少。
- 在 session 啟動時預熱 worker，可去除這段第一次呼叫的額外成本，不論其組成為何；這是 `7b396b97` 的設計，P2 依賴它。預熱後的效果本文未量。
- 暖 worker 的 Run 仍花 4.7–17.8 s（各腳本中位數的範圍，兩次合併；單次 4.53–20.28 s）做 script_check，隨腳本變化，wave 最慢。

## 條件與偏離

- **負載**：所有絕對數字都受負載污染。現行 Run 階段量測時 1 分鐘負載 7.8–11.8，Go／plan 階段 8.7–10.3（8 核）。未做空載比較，**這不是空載（idle machine）的 latency**。
- **偏離：未經 `tools/run.sh`**。原因：它會上傳 HEAD；HEAD 與 `0d8ada52` 相差 213 檔，且 HEAD 的 `web/assets` 過期。改以 `git archive 0d8ada52` 匯出，再複製部署樹的 `web/assets`。
- felix 上同時運行 REAL hub（port 8731）與 emu hub（8730）。探針不連接它們，不觸發任何動作，以 `nice -n 10` 執行以降低對它們的干擾。
- **探針版本**：`run1-earlier-probe.*` 來自較早版本（felix 上 mtime 09:17；現行 `probe.py` 為 09:19 改版）。該版在 Go 階段第一次 rep 拋例外、程序中斷（log 結尾為 traceback，JSON 沒有 per-rep `err` 欄位）；其 Run 階段 40 reps 完整。因此於 felix 上以現行探針重跑 Run 階段，即 `run1-rerun.*`，其數字為本文表格的依據。`run2.*`（Go＋plan）即為現行探針產出。
- **計時範圍**：只計時 `realscripts.certified`（script_check）與 way-home 的 plan 呼叫（plan_home，依 `RealSession.way_home(plan)` 重現）；Go 以 `realmove._ask(..., watch=certify.Watch)` 原樣呼叫。**不含** `realscripts.start` 的 build、zerogate、ready 階段。
- **腳本**：只量了 `host/served/realscripts.py` REGISTRY 的四個（excite、wave、brown、chirp），Run 參數取預設；未核對頁面選單實際提供的項目。

## 未量到的部分

- **Go 的非零長度 plan_home 無法在此樹上執行**：`host/rules/plan.py` 的 `budget()` → `delivery_spread()` 讀 `web/assets/delivery.json`，缺檔即拒絕（`RuntimeError: no assets/delivery.json`）。依 brief 不補檔、不繞過。因此 Go 與 Run 的實際規劃時間未知；表中 Go 列只是「冷建置至拒絕」的時間。
- Run 的 way-home 同樣經 plan_home；量測的起點＝home（零長度）。非零長度的 way home 會遇到同一拒絕。
- 第一次 script_check 與 plan_home 的 outlier（見上）原因未查。

## 原始資料

`docs/process/449-run-latency.raw/`（felix `~/p0c2/` 的副本）：

- `probe.py`（md5 `8dde5ae5…`；`run1-rerun` 與 `run2` 所用版本）
- `run1-rerun.json` / `run1-rerun.log`：現行探針，Run 階段，felix，約 10 分鐘
- `run2.json` / `run2.log`：現行探針，`PARTS=go,plan`
- `run1-earlier-probe.json` / `run1-earlier-probe.log`：較早探針版本，Run 階段（含 Go traceback）

## 方法（完整命令）

```
# felix：匯出 0d8ada52（不建 repo worktree；probe 只需原始碼樹）
mkdir -p ~/p0c2/wt && git -C ~/project/max-physical-lab/stewart-platform-2-0 archive 0d8ada52 | tar -x -C ~/p0c2/wt
cp -R ~/deploy/sp2-0d8ada52d1d1/web/assets ~/p0c2/wt/web/
cd ~/p0c2
PARTS=run     nice -n 10 ~/deploy/sp2-0d8ada52d1d1/.venv/bin/python -I ~/p0c2/probe.py ~/p0c2/wt ~/p0c2/run1-rerun.json run 5
PARTS=go,plan nice -n 10 ~/deploy/sp2-0d8ada52d1d1/.venv/bin/python -I ~/p0c2/probe.py ~/p0c2/wt ~/p0c2/run2.json run 5
~/deploy/sp2-0d8ada52d1d1/.venv/bin/python -I ~/p0c2/probe.py - x table ~/p0c2/run1-rerun.json ~/p0c2/run2.json
```

探針計時方式：每次冷量測先 `certify._close()`，再以 `certify.worker(signature)` 取 worker；`Worker.call` 被包裝計數，故呼叫次數是量到的，不是讀程式碼推的。
