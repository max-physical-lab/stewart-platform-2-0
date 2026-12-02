# 449 · Run／Go 的認證延遲（felix，2026-12-02）

量測對象：host 的認證 worker（`host/safety/certify.py`，程序 `host.served.certjobs:Walks`）上，Run 與 Go 等待的呼叫。
程式碼 commit `0d8ada52`（felix 的部署樹）。不經 server、hello、`delivery.json`。

## 結果（秒；中位數，括號為 min–max，各 5 次）

| 路徑 | 階段 | 冷（新 worker，含 spawn + Walks 建置） | 暖（同 worker 第二次起） |
|---|---|---|---|
| Run `excite` | script_check ＋ plan_home | 14.86（14.60–19.75） | 6.01（5.99–6.18） |
| Run `wave` | 同上 | 26.92（25.81–30.51） | 17.79（17.50–18.62） |
| Run `brown` | 同上 | 22.31（21.87–22.82） | 14.66（13.59–15.52） |
| Run `chirp` | 同上 | 14.01（13.83–15.03） | 4.70（4.51–4.90） |
| 零長度 plan_home（起點＝終點） | plan_home | 8.85（8.71–9.17） | 0.00 |
| Go（HOME→HOME+10 mm z，`realmove._ask`） | plan_home | 9.30（8.89–10.43）→ **拒絕** | 0.01 → **拒絕** |

- 拆分（Run）：script_check 占總時間的 99.7 % 以上；plan_home 在此量測中為 0.05 s（零長度）。
- Run 一次做 **2 次認證**（script_check、plan_home），以 `Worker.call` 計數確認；Go 做 **1 次**（plan_home）。
- `certifying` 幀：Go 設 `live.planning = certify.Watch`（realmove.start），幀由 `realframe._planning` 讀出；Run 經 `realscripts._ask` 時 `watch=None`，`live.planning` 不被設，**Run 的幀不帶 `certifying`**（程式碼讀取，未以幀實測）。
- 量測條件：felix，8 核，負載（1 分鐘）中位數 8.7–12.5（各格數字皆在此負載下；未與空載比較）。

## 未量到的部分（資料缺口）

- **Go 的非零長度 plan_home 無法在此樹上執行**：`host/rules/plan.py` 的 `budget()` → `delivery_spread()` 讀 `web/assets/delivery.json`，缺檔即拒絕（`RuntimeError: no assets/delivery.json`）。依 brief 不補檔、不繞過。因此 Go 與 Run 的實際規劃時間未知；表中 Go 列只是「冷建置至拒絕」的時間。
- Run 的 way-home 同樣經 plan_home；量測的起點＝home（零長度）。非零長度的 way home 會遇到同一拒絕。
- 只量了 `host/served/realscripts.py` 的 REGISTRY 中四個實機腳本（excite、wave、brown、chirp），未核對頁面選單實際提供的項目；Run 參數取預設值。

## 讀數（只列數字）

冷與暖的差：excite 14.86 − 6.01 = 8.85 s，與零長度 plan_home 冷值 8.85 s 相同；其他腳本的冷暖差為 8.5–9.2 s。此組數字顯示：每個 worker 的第一次呼叫多出約 8.9 s（即 spawn 與 Walks 建置），之後的 Run 仍花 4.7–17.8 s 做 script_check。也就是說，「開始動作前約 10 s」在冷 worker 上主要是建置成本；暖 worker 上主要是 script_check，且隨腳本變化（wave 最慢）。未再拆 spawn 與 `Walks.__init__`，此點未隔離。

## 方法（完整命令）

```
# felix（重運算依 tools/run.sh 規則；本量測未經 tools/run.sh：它會上傳 HEAD，而 HEAD 與 0d8ada52 相差 213 檔、HEAD 的 web/assets 過期）
git -C ~/project/max-physical-lab/stewart-platform-2-0 worktree add --detach ~/p0c2/wt 0d8ada52
cp -R ~/deploy/sp2-0d8ada52d1d1/web/assets ~/p0c2/wt/web/
PARTS=run  ~/deploy/sp2-0d8ada52d1d1/.venv/bin/python -I ~/p0c2/probe.py ~/p0c2/wt ~/p0c2/run1.json run 5
PARTS=go,plan ~/deploy/sp2-0d8ada52d1d1/.venv/bin/python -I ~/p0c2/probe.py ~/p0c2/wt ~/p0c2/run2.json run 5
~/deploy/sp2-0d8ada52d1d1/.venv/bin/python -I ~/p0c2/probe.py - x table ~/p0c2/run1.json ~/p0c2/run2.json
```

探針（不在 repo 內）：`probe.py` 每次冷量測先 `certify._close()`，再以 `certify.worker(signature)` 取 worker，呼叫 `realscripts.certified`（script_check）與 way-home 的 plan（plan_home），Go 以 `realmove._ask(..., watch=certify.Watch)` 原樣呼叫。
