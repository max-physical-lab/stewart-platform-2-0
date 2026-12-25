# docs/parity — 遷移機器已退役

唯一的遷移（Python 即時執行器 → rtcore daemon，#1303）已完成：遷移清冊、結構閘與證明工具已刪除，land 的閘只剩 lint，不再有 parity-proof 任務。

遷移當時的對映清冊保留在 git 歷史中。

新的重寫遷移需要先由協調者訂定守護方式，再建立新的清冊與閘——舊的 parity/2 格式不再由任何工具 enforce。
