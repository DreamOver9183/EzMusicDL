# M17：引擎背景檢查，打開就能貼網址

行為與驗收見 `docs/VERSION_UPDATE_PLAN.md` 的 M17。以下是實作決定。

## 狀態

- `core/engine_service.py` 的 `EngineSnapshot`：`checking`、`downloading`、`ready`、`partial`（能解析不能下載）、`unavailable`，
  另有 `can_parse`、`can_download`、錯誤、進度、下載資料夾問題。事件在任意執行緒、鎖外送出，經 `DownloadManager.on_engine_changed` 進入事件橋接。
- 等待：佇列與取資訊在閘門開啟前不啟動；解析保留最後一個請求，`WorkbenchController.poll` 在就緒後執行。維護暫停不參與。
- 一次只有一個工作（`_job_lock`）。「檢查並更新下載引擎」走 `repair()`，先取消背景工作，結果取代它。
- 引擎無法啟動（Windows 拒絕執行、檔案損毀）時完整檢查並修復，每次執行最多一次；yt-dlp 自己回報的錯誤不算。

## 檢查

- `data/engine_state.json` 記錄大小、修改時間與版本。四個檔案都相符就直接可用，不啟動任何引擎。
  **不記錄也不重算 SHA-256**：判斷是否變更用大小與時間；雜湊只在下載時與官方值比對。
- 不相符、讀不到或缺檔才完整檢查：四個引擎同時執行一輪。
- 新版查詢最多每 12 小時一次；查詢失敗不記錄時間。

## 下載與替換

- yt-dlp：同一個 release 的 `SHA2-256SUMS`。標籤由 API 或 `/releases/latest` 的轉址取得。
- FFmpeg：BtbN 的 `checksums.sha256`（不符時重試一次，它的 latest 會就地更換），再試 gyan.dev 的 `.sha256`。
- Deno：同一個 release 的 `.sha256sum`。
- 雜湊不符、查不到、執行失敗時不替換，既有引擎不變。FFmpeg 與 FFprobe 都驗證後才一起替換。
- 有新版 yt-dlp：下載到 `yt-dlp-pending.exe`，沒有任何引擎在執行時才替換；來不及就留到下次啟動。

## 介面

- 移除啟動畫面。`EngineBanner` 顯示首次下載進度（可取消）、失敗原因（可重試）、下載資料夾不可寫（前往設定）。
  平常的檢查與背景更新不顯示橫幅，只在狀態列顯示「準備中」。

## 與計畫不同

- 不記錄 SHA-256（見上）。
- 待更新檔在啟動時先套用，這時解析會等約 3–5 秒（只發生在有待更新檔的那一次）。
