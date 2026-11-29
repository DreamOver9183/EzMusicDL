# M6：後端：佇列管理與狀態

| 項目 | 內容 |
| :-- | :-- |
| 對應需求 | R-7、R-8 |
| 相依 | M5（已在 `main`） |
| 分支 | `rgs/m6` |

## 目標

後端提供之後新介面需要的佇列操作（批次加入、重試、移除、清除、並發調整、全域監聽、續傳啟動）與 Cookie 狀態。本里程碑**不做新畫面**；現有畫面照常運作。

## 可修改的檔案

- `src/ytdlp_gui/core/download_manager.py`
- `src/ytdlp_gui/core/info_fetcher.py`（新檔）
- `src/ytdlp_gui/core/cookie_status.py`（新檔）
- `src/ytdlp_gui/core/cookie_manager.py`
- `src/ytdlp_gui/gui/main_window.py`
- `src/ytdlp_gui/gui/components/music_search_view.py`（只有需要時）
- `tests/test_queue_management.py`（新檔）
- `tests/test_cookie_status.py`（新檔）
- `tests/test_download_cancel.py`、`tests/test_download_formats.py`、`tests/test_task_files.py`（**只可**：在「建構後預期自動下載佇列檔內容」的測試加上 `dm.start()`；以及第 9 節指定的唯一斷言變更。不可刪除或放寬其他斷言）

## 設計

### 1. 鐵則（沿用）

- 持有 `queue_lock` 時只處理記憶體資料；回呼、監聽、追蹤器、存檔、檔案操作、子行程一律在鎖外。
- 背景狀態轉換：「檢查取消／是否仍在佇列」與「寫入」在同一個鎖區塊。
- 停止開始後（`_stopping`）不啟動新行程、不送任何回呼、不 `join` worker。

### 2. worker 生命週期（M5 留下的競態，必須先修）

重試讓同一個 id 可以再次下載，所以：
- `_process_queue` 不可啟動 id 仍在 `active_downloads` 的項目。
- worker 的 `finally`：**先完成自己的暫存夾清理，最後才把自己從 `active_downloads`／`_cancel_events` 移除**，移除之後才呼叫 `_process_queue`。清理期間項目可能被移除：清理後在鎖內再確認；如果這次只做了部分清理而項目已不在佇列，要回到鎖外改做整夾刪除，然後才解除登記。（`_remove_items` 對仍在 `active_downloads` 的項目不自己刪，這個交接不可漏掉。）
- `_cancel_events` 只可移除屬於自己的那個 event 物件。

### 3. `start()` 與續傳

- 建構 `DownloadManager` 只載入佇列（含既有的丟棄／清理），**不啟動任何下載**。
- `start()`：之後才處理佇列；可重複呼叫；停止後呼叫無效果。
- `add_download`、`add_batch_downloads`、`retry_download`、`retry_all_failed` 是使用者的明確操作，會自動視同已 `start()`。
- `main_window.py`：介面建立完成（監聽已可註冊）後才呼叫 `download_manager.start()`（用 `root.after` 排在 mainloop 開始後）。

### 4. 全域監聽

- `add_listener(callback) -> Callable[[], None]`（回傳的函式用來取消註冊）與 `remove_listener(callback)`。
- `callback(event: str, download_id: str)`；`event` 為 `"added"`、`"updated"`、`"removed"`、`"cookie_status"`（`cookie_status` 的 id 為空字串）。
- 新增、狀態或進度或標題變化、移除（任何路徑）都要通知；批次一次加入多筆時每筆各一次 `added`。
- 在 `queue_lock` 之外呼叫，可能在任何執行緒；某個監聽丟例外不影響其他監聽與下載；停止後不再呼叫。監聽清單的讀寫要執行緒安全（迭代複本）。
- 既有的 `add_progress_callback`／`add_queue_callback` 保留且行為不變。
- `get_snapshot() -> List[DownloadItem]`：在鎖內建立每個項目的淺複本（`dataclasses.replace`，`format_info` 另複製 dict），供介面讀取一致的狀態。

### 5. 批次加入與背景取資訊（`info_fetcher.py`）

- `add_batch_downloads(urls, audio_format=None, embed_thumbnail=None, output_path=None) -> List[str]`：立即建立全部項目（標題先用網址），一次存檔，**不做任何網路或子行程呼叫就返回**。清單中的純播放清單網址略過（不丟例外），空字串略過，同一次呼叫內重複網址只加一次。格式與封面的預設規則同 `add_download`。
- 下載照常由 `_process_queue` 啟動，不等資訊。
- `InfoFetcher`：固定 **2** 個 daemon worker 執行緒與自有 `queue.Queue`，第一次有工作時才啟動；**不可**用 `ThreadPoolExecutor`。提供 `submit(item_id)`、`shutdown()`（設旗標、丟棄尚未開始的工作、不 `join`、可重複呼叫；之後 `submit` 無效果）。
- 取資訊沿用 `_get_video_info` 的 cookie 策略順序，但不可直接改寫佇列中的物件欄位後再檢查：每次嘗試前與寫回前都要確認 manager 未停止、項目仍在佇列且未取消。寫回（鎖內檢查後寫入）：只有當標題仍是網址時才寫標題；`uploader`、`thumbnail`、`duration_str` 只補空白欄位。寫回後存檔並通知 `updated`。
- 取資訊失敗：保留網址標題，**不**把項目標為失敗。
- 下載成功時若標題仍是網址或「未命名歌曲」，用最終檔名（去副檔名）當標題。
- 下載中的完成通知、歷史紀錄用當下的標題。
- `stop_all_downloads()` 必須**先**呼叫 `InfoFetcher.shutdown()`，再走既有的停止流程。

### 6. 重試、移除、清除、並發

- `retry_download(id) -> bool`：只接受 `FAILED`。清除 `error_*`、`progress`、`speed`、`eta`、`saved_filepath`、`status_note`、`completed_at`、位元組數，`stage="preparing"`、`created_at` 重設為現在、狀態 `PENDING`；存檔、通知、處理佇列。
- `retry_all_failed() -> int`：重試全部失敗項。
- `remove_download(id) -> bool`：任何狀態都可移除。進行中：鎖內標 `CANCELLED` 並取出 event，鎖外 `process_tracker.tracker.cancel(event)`，經 `_remove_items` 移除（暫存夾由它的 worker 刪）。**不刪除**已完成項的輸出檔。存檔、通知 `removed`、讓下一個待下載項開始。id 不存在回傳 `False`。
- `clear_completed() -> int`：只移除 `COMPLETED`；`clear_failed_downloads()` 只移除 `FAILED`（現行）。兩者有移除時存檔並通知。`clear_completed_downloads_simple()` 保持原樣。
- `set_max_concurrent(value) -> int`：夾限到 1–3（無法轉成整數時用 2），寫入設定 `max_concurrent_downloads` 並存檔，立即生效：調高馬上啟動待下載項；調低不中斷進行中項目。建構時讀到的設定值同樣夾限。回傳實際值。

### 7. Cookie 狀態（`cookie_status.py`）

- 三種狀態常數：`ANONYMOUS = "anonymous"`、`LOADED = "loaded"`、`ATTENTION = "attention"`；顯示文字對照 `COOKIE_STATUS_LABELS`：`匿名免登入`、`Cookie 已載入`、`需登入或更新`。
- `CookieStatusTracker(cookie_manager)`：`status` 屬性、`refresh() -> bool`（狀態有變回傳 True）、`report_failure(code)`、`report_success()`。執行緒安全。
- 使用的檔案是 `cookie_manager` 找到的第一個 `cookies.txt`（沿用現有搜尋順序；可在 `cookie_manager.py` 加一個公開方法 `find_cookie_file()`）。沒有 → `ANONYMOUS`。大小為 0、無法讀取，或內容只有空白（只需檢查開頭 4096 位元組；檔案大於 4096 且開頭全空白視為非空白）→ `ATTENTION`。否則 `LOADED`。
- **任何日誌、例外訊息、診斷輸出都不可包含 cookie 檔內容。**
- `report_failure(code)`：只有 `YT_BOT_CHECK`、`YT_LOGIN_REQUIRED`、`YT_AGE_RESTRICTED`、`COOKIE_INVALID` 會設「認證失敗」旗標（匿名時也一樣）→ `ATTENTION`。旗標在以下情況清除：`report_success()`，或 `refresh()` 發現檔案簽章（路徑、`st_mtime_ns`、大小；沒有檔案也算一種簽章）與設旗標時不同。清除旗標後仍依檔案本身判定（空白檔仍是 `ATTENTION`）。
- `DownloadManager`：建構時建立並 `refresh()`；最終失敗時以 `final_diag.code`（沿用現有「本機瀏覽器 Cookie 讀取錯誤不蓋掉原始錯誤」的 `effective_error`）呼叫 `report_failure`；下載成功呼叫 `report_success`。提供 `get_cookie_status()`、`refresh_cookie_status() -> str`。狀態改變時通知監聽 `cookie_status`（鎖外）。
- `main_window.py`：視窗 `<FocusIn>`（現有 `_on_window_focus`，僅 root 本身）時呼叫 `refresh_cookie_status()`。畫面燈號在 M7 才做。

### 8. 佇列存檔（PR #4 審查意見 1、2）

`_write_json_with_timeout`：
- 寫入執行緒在 `os.replace` **之前**，於同一把「提交鎖」內檢查取消旗標；逾時的一方也在這把鎖內設旗標（取鎖要有逾時；取不到代表寫入執行緒正在 `os.replace`，再等它結束並以實際結果為準）。被取消的寫入執行緒只刪自己的暫存檔，**不可**覆蓋目標檔。
- 回傳能分辨「成功」「逾時」「寫入錯誤（含例外型別與訊息）」；`save_queue` 的日誌記錄實際原因。

### 9. 停止後保留任務

- `stop_all_downloads()`（關閉視窗與更新退出）中斷的**進行中**項目：記憶體中照舊標 `CANCELLED`（worker 行為不變），但**存進佇列檔時要寫成 `pending`**（`stage="preparing"`、`progress=0`、速度與 ETA 清空），之後任何一次存檔都維持這個寫法。下次啟動會續傳（`.part` 保留在任務暫存夾）。
- 使用者主動取消或移除的項目不在此列（照舊移除或丟棄）。
- 唯一可修改的既有斷言：`tests/test_download_cancel.py` 中檢查停止後佇列檔 `saved_item["status"] == "cancelled"` 的那一行，改為 `"pending"`，並在同一測試加上「以同一份佇列檔建立新的 manager，該項目狀態是 `PENDING` 且 `start()` 前沒有開始下載」的斷言。記憶體中 `CANCELLED` 的斷言不動。
- `main_window.on_closing` 的確認訊息改為：「目前還有 N 首歌曲正在下載中。\n確定要停止下載並關閉視窗嗎？未完成的下載會在下次開啟時繼續。」

## 測試（離線；不可啟動真實 yt-dlp；會等待或可能死結的呼叫放在 daemon 執行緒並設逾時；假下載／假取資訊用 `monkeypatch` 掛在模組屬性上）

`test_queue_management.py`：
1. `start()` 前不下載（含佇列檔中的待下載項）；`start()` 後續傳；重複呼叫無副作用；停止後 `start()` 無效果。`start()` 前的斷言要先證明佇列確實有待下載項。
2. 批次：返回前沒有呼叫 `extract_info`（用會阻塞的假函式證明返回不被擋住）；同時進行的取資訊最多 2 個（量測最大並行數且確認達到 2）；50 筆待取資訊且假函式阻塞時呼叫 `stop_all_downloads()`，3 秒內返回，放行後不再有新的 `extract_info` 呼叫；移除或取消後取得的資訊不寫回、項目不復活；取資訊失敗的項目仍可下載成功，標題由檔名補上；純清單網址與重複網址略過。
3. 重試：只接受失敗項；欄位清除；舊 worker 尚在清理（用 `monkeypatch` 讓清理函式阻塞）時重試，新 worker 在舊的解除登記**之後**才啟動，且新 worker 的暫存夾不被舊清理刪掉。
4. 清理期間移除：worker 正在做部分清理時呼叫 `remove_download`，最後暫存夾整個消失、`active_downloads` 為空。
5. `remove_download`：進行中（假下載等待 cancel_event）→ 事件被設定、項目消失、暫存夾刪除、下一個待下載項開始；完成項移除後輸出檔仍在；不存在的 id。
6. `clear_completed` 只清完成；`clear_failed_downloads` 只清失敗；都有存檔與通知。
7. `set_max_concurrent`：夾限、持久化、調高立即啟動、調低不中斷。
8. 監聽：各事件；回呼時 `queue_lock` 沒被持有（在回呼中用 `queue_lock.acquire(blocking=False)` 驗證並釋放，且確認回呼確實被呼叫過）；例外隔離；取消註冊；停止後不呼叫；`get_snapshot` 回傳的是複本（改它不影響佇列）。
9. 存檔競態：讓第一次寫入卡在 `os.replace` 之前超過逾時（可注入假的寫入步驟或縮短逾時參數），接著完成第二次較新的存檔，放行第一次；佇列檔仍是新內容，第一次的暫存檔被刪。寫入丟例外時日誌含例外訊息且不寫「逾時」。
10. 停止後保留：見第 9 節；另外 `stop_all_downloads()` 後任務暫存夾只剩 `.part`／`.ytdl`（假下載在夾內建立 `.part`、`.ytdl`、`.jpg`、`.webm`；斷言夾仍存在且只剩前兩者；下載夾中原有檔案不變）；停止後再呼叫 `clear_completed()` 之類會存檔的操作，中斷項在檔案中仍是 `pending`。

`test_cookie_status.py`：無檔、空檔、只有空白、不可讀（模擬 `open` 丟 `PermissionError`）、有內容；四種認證錯誤碼各自設旗標、其他碼（如網路錯誤）不設；成功復原；mtime 或大小改變後 `refresh` 復原；檔案刪除後變匿名；匿名下認證失敗為 `ATTENTION`；DownloadManager 最終失敗與成功時狀態與 `cookie_status` 事件；本機 `COOKIE_DB_LOCKED` 不蓋掉先前的 `YT_BOT_CHECK`；日誌中不含假 cookie 內容（同時斷言該假檔確實被偵測到）。假 cookie 在 `tmp_path` 執行時產生。

## 不要做

- 不做任何新畫面、燈號元件或樣式變更。
- 不改下載格式、暫存夾規則（`task_files.py` 不可修改）與 `ytdlp_wrapper.py`。
- 不新增相依套件。

## 驗收條件

- [ ] 上述佇列操作與監聽符合設計，所有回呼在鎖外。
- [ ] 批次不阻塞、最多 2 個取資訊 worker、停止時 3 秒內返回且不再啟動新工作。
- [ ] `start()` 前不自動下載。
- [ ] 停止中斷的任務下次啟動續傳；使用者取消的不復活。
- [ ] Cookie 狀態轉移正確且日誌不含 cookie 內容。
- [ ] 逾時的舊寫入不覆蓋新存檔。
- [ ] 既有測試全部通過。

## 先前里程碑的教訓

1. 持有 `queue_lock` 時不可呼叫會再取鎖的方法或任何回呼。
2. 檢查取消與寫入狀態在同一個鎖區塊。
3. 子行程確定結束前不可解除追蹤。
4. 可能死結的呼叫放 daemon 執行緒並設逾時；行程間／執行緒間協調用 `threading.Event`，不要靠固定 `sleep`。
5. 否定斷言要同時斷言前提成立（例如「停止後沒有新呼叫」要先確認停止前確實有進行中的呼叫與排隊工作）。
6. 同一測試內多個任務 id 的前 16 碼要不同；Windows 上測試前提建立失敗要 `fail` 不可 `skip`。
7. 刪除、搬移檔案的測試路徑一律在 `tmp_path` 內；處理下載夾內容不可用 `os.walk`、`rglob`、`rmtree`。
8. 假物件要符合真實介面（例如下載失敗時要呼叫 `_set_last_error`、cookie 選項是 dict）。
9. 修改的檔案結尾剛好一個換行；不要改換行格式。
