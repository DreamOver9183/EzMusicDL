# M15：打包版不載入外部程式碼

- 打包版的 `setup_paths` 不增加任何 `sys.path` 項目；原始碼模式只加 `src/`。`bin/` 加入 `PATH` 不變。
- 驗收入口 `--ui-selfcheck <報告檔>`（`src/ytdlp_gui/selfcheck.py`）：
  - `paths.set_isolated_root()` 把所有可寫路徑與預設下載資料夾導向暫存資料夾。
  - 封鎖 socket、行程、對話框、瀏覽器、開檔與剪貼簿；不讀 Cookie；不啟動下載。任何被封鎖的呼叫都列入報告並判為失敗。
  - 報告檔以 `x` 模式建立，不覆蓋既有檔案。全部頁面的具名元件都顯示才回傳 0。
- 驗收：`tests/test_entry_point.py`；另實際打包新舊兩份，在執行檔旁與 `src/` 放會寫記號檔的 `darkdetect`、`requests`。

限制：能寫入程式資料夾的人仍可替換 `_internal/` 或 exe，也可放入同名 DLL（例如 `dwmapi.dll`，`ctypes.windll` 會先找執行檔資料夾；既有問題）。
本項只處理 Python 模組，不能取代簽章。
