# M8：解析工作台與即時佇列

> 交付後更正（細節見 `docs/rgs/reviews/M8.md`）：任務卡改為三列版面、曲名依像素寬度截斷；格式膠囊用三個按鈕；預覽高度依左欄可用高度調整；等待中與失敗卡不顯示百分比。

| 項目 | 內容 |
| :-- | :-- |
| 對應需求 | R-9、R-5、R-7 |
| 相依 | M5、M6、M7（已在 `main`） |
| 分支 | `rgs/m8` |

## 目標

解析頁換成新的**解析工作台**：頂部解析列；左欄是解析結果、格式與送出；右欄是即時下載佇列。完成後主視窗不再掛載舊的 `MusicSearchView`（檔案保留，M11 刪除）。左右兩欄要在同一次交付完成，使用者任何時候都看得到下載進度。

## 可修改的檔案（每行一個）

- `src/ytdlp_gui/gui/workbench_controller.py`
- `src/ytdlp_gui/gui/queue_view_model.py`
- `src/ytdlp_gui/gui/thumbnail_loader.py`
- `src/ytdlp_gui/gui/components/parser_workbench_view.py`
- `src/ytdlp_gui/gui/components/queue_card.py`
- `src/ytdlp_gui/gui/components/queue_panel.py`
- `src/ytdlp_gui/gui/components/batch_dialog.py`
- `src/ytdlp_gui/utils/shell_actions.py`
- `src/ytdlp_gui/core/download_manager.py`
- `src/ytdlp_gui/gui/main_window.py`
- `tools/ui_smoke.py`
- `tests/test_workbench_controller.py`
- `tests/test_queue_view_model.py`
- `tests/test_thumbnail_loader.py`
- `tests/test_shell_actions.py`
- `tests/test_add_entries.py`
- `tests/test_shell_models.py`

## 共通規則

- 顏色只用 `COLORS` 新鍵名，文字配對只用 `TEXT_PAIRS`（依**實際父容器底色**；`danger_bg` 上只能用 `text_primary`、`danger_text`；`brand_subtle` 上只能用 `text_primary`）。字級 12–18；按鈕與輸入框高度 ≥38，主要動作 ≥44（設 `is_primary_action = True`）。圓角卡片 12、按鈕與輸入框 8、膠囊 14；1px 邊框。百分比、速率、大小、片長、版本、錯誤代碼用 `mono_font()`。繁體中文、零 Emoji；介面文字不可再寫「下載 MP3」。
- `CTkButton` 一律明確設 `width`（窄容器內用小值再 `sticky`／`fill` 撐滿），避免預設 140 撐爆版面。
- 背景執行緒**不呼叫任何 Tk 方法**：結果放進佇列，由主執行緒用 `root.after`／`widget.after` 輪詢取出。
- 新模組匯入時不可建立 Tk 物件。型別註記用到的名稱都要匯入。每個新模組都要被某個測試匯入（GUI 元件模組也要有「可匯入」測試，匯入不建立視窗）。

## 1. `workbench_controller.py`（純邏輯，不匯入 tkinter／customtkinter）

`WorkbenchController(download_manager, settings_manager, parsers=None, run_in_thread=None, terminate_parse=None)`

- `parsers` 是可注入的物件，預設用 `ytdlp_wrapper`：`search(query) -> (results, error)`（在**同一執行緒**呼叫 `search_youtube(query, max_results=8, timeout=30)`，結果為空時讀 `get_last_error()`，它是執行緒區域值）與 `playlist(url) -> PlaylistResult`。呼叫時才取 `ytdlp_wrapper` 的屬性（方便 monkeypatch）。
- `run_in_thread(fn)` 預設開 daemon 執行緒；`terminate_parse()` 預設 `process_tracker.tracker.terminate_group("parse")`。
- `submit(text) -> str`：回傳分類（`empty`、`keyword`、`single_url`、`radio_url`、`playlist_url`）。`empty` 不做任何事。其他：遞增查詢序號、先 `terminate_parse()`、狀態變 `loading`、清掉舊結果，背景執行：`keyword`／`single_url` → `search`；`radio_url` → `search(single_url)`；`playlist_url` → `playlist(url)`。分類用 `classify_youtube_input`。
- `expand_radio()`：只在目前結果來自 `radio_url` 時可用；以原網址呼叫 `playlist`（同樣遞增序號、終止舊解析）。
- 背景完成後只把 `(序號, 結果)` 放進 `queue.Queue`。`poll() -> bool`（主執行緒呼叫）：取出全部；**只套用序號等於目前序號的結果**，過期的丟棄；有變化回傳 True。
- 狀態（唯讀屬性或一個 `state` dataclass）：`phase`（`idle`、`loading`、`results`、`error`）、`candidates`（dict list）、`preview_index`、`selected`（索引集合）、`notice`（例如「僅顯示前 50 首」「已略過 N 個私人或已刪除的項目」，可兩者並存）、`can_expand_radio`、`error`（`TranslatedError`，由 `analyze_error` 產生；沒有任何結果且沒有錯誤字串時給「找不到符合的歌曲」的 `NO_RESULTS`）。例外也要轉成 `error` 狀態，不可讓背景執行緒的例外消失。錯誤字串是「已取消」的結果直接丟棄。
- `set_preview(i)`、`toggle_selected(i)`、`clear_selection()`；超出範圍忽略。清單結果預設不勾選。
- `primary_label() -> str`：多筆候選且有勾選 → `加入已選 X 首至佇列`；其他（單筆，或多筆未勾選時加入目前預覽的那一筆）→ `加入下載佇列`。`can_submit()`：`phase == "results"` 且有候選。
- `add_selected(audio_format, embed_thumbnail) -> int`：有勾選就加勾選的（依清單順序），否則加預覽中的一筆；呼叫 `download_manager.add_entries(...)` **一次**；回傳加入數；加入後清除勾選。同一次不重複加入相同網址。
- `import_batch(text, audio_format, embed_thumbnail) -> BatchImportSummary(added, duplicate, not_url, non_youtube, playlist_only, no_video, over_limit)`：用 `filter_batch_input`，只把有效網址交給 `download_manager.add_batch_downloads`（沒有有效網址就不呼叫）。提供 `describe_batch_summary(summary) -> list[str]` 產生繁中說明（只列非零項；`over_limit` 說明一次最多 50 首；`playlist_only` 提示清單網址請單獨貼上展開）。
- `shutdown()`：之後 `submit`／`expand_radio` 無效果、`poll` 回傳 False，不 `join` 任何執行緒。

## 2. `download_manager.py`（只新增一個方法）

`add_entries(entries, audio_format=None, embed_thumbnail=None, output_path=None) -> List[str]`：`entries` 是 dict（`url` 必填；`title`、`uploader`、`thumbnail`、`duration_str` 選填）。格式與封面的預設、`format_info`、純清單網址略過、同次呼叫內重複網址略過，規則同 `add_batch_downloads`；**一次**存檔；不做任何網路或子行程呼叫；標題空白時用網址並交給 `info_fetcher`；每筆發 `added`；視同使用者操作（啟動佇列處理）。可把與 `add_batch_downloads` 重複的邏輯抽成私有方法，但 `add_batch_downloads` 行為不可改變。不可更動其他方法的行為。

## 3. `queue_view_model.py`（純邏輯）

- `CardModel`（frozen dataclass）：`id`、`title`、`format_label`、`status_key`（`waiting`、`downloading`、`converting`、`embedding_cover`、`completed`、`failed`、`cancelled`）、`status_text`（`等待中`、`下載中`、`轉檔中`、`寫入封面`、`已完成`、`失敗`、`已取消`）、`percent_text`、`speed_text`、`progress`（0.0–1.0）、`note`（`status_note`）、`error_title`、`error_code`、`error_message`、`actions`（tuple：`cancel`、`open_folder`、`retry`、`remove`）、`thumbnail`、`saved_filepath`、`file_size`、`output_path`。
- `build_card_model(item) -> CardModel`：`PENDING`→waiting（actions `cancel`）；`DOWNLOADING` 依 `stage`（`converting`、`embedding_cover`，其他 downloading；actions `cancel`）；`COMPLETED`→`open_folder`；`FAILED`→`retry`、`remove`。等待中與完成時 `speed_text` 為空；完成 `progress=1.0`、`percent_text="100%"`；百分比取整數。舊項目沒有 `audio_quality_label` 時顯示 `MP3`。
- `order_for_live_panel(items) -> list`：下載中（佇列順序）→ 等待中（佇列順序）→ 失敗（新到舊）→ 完成（`completed_at` 新到舊）；不含已取消。
- `summarize(items) -> (active, total)`：`active` = 下載中＋等待中；`total` = 不含已取消的項目數。
- `plan_card_updates(previous: list[CardModel], current: list[CardModel]) -> CardPlan(create, update, remove, order)`：id 相同且內容相同不列入 `update`；M9 佇列頁會重用。

## 4. `thumbnail_loader.py`

`ThumbnailLoader(fetch=None, workers=3, timeout=8.0, cache_size=200, proxies_provider=None)`；匯入與建構**不需要 Tk**。

- `request(slot, url, apply)`：`slot` 是任意可雜湊鍵；記錄「這個 slot 目前要的網址」。快取命中時結果仍經由 `poll` 交付（`apply` 只在主執行緒呼叫）。空網址或非 `http(s)` → 只更新 slot 的期望值，不抓取。
- `release(slot)`：之後不再對該 slot 交付。
- 固定 3 個 daemon worker＋自有 `queue.Queue`，第一次有工作才啟動；**不用** `ThreadPoolExecutor`。同一網址同時只抓一次（多個 slot 等同一結果）。
- `poll()`（主執行緒呼叫）：對每個完成的結果，只有在「slot 仍存在且目前要的網址等於結果網址」時呼叫 `apply(pil_image)`；`apply` 丟例外（元件已銷毀）要吞掉並記 debug。
- 失敗（逾時、離線、非 200、非圖片、超過 5 MB、解碼錯誤）靜默：不呼叫 `apply`、不丟例外；失敗網址記住，本次執行不重抓。
- 預設 `fetch(url, timeout, proxies) -> bytes`：`requests.get(stream=True)`，邊讀邊限制 5 MB，整體讀取不超過逾時的合理倍數。解碼用 PIL（`image.load()`，拒絕超過 4000×4000 的圖），轉 RGB／RGBA。快取存解碼後的圖，最多 `cache_size` 筆（LRU）。
- Proxy：`proxies_provider()` 回傳 requests 的 proxies dict 或 None；主視窗依設定 `proxy_enabled`／`proxy_url` 提供。**任何日誌與例外訊息都不可包含 proxy 帳號密碼**（記錄例外時只記型別名稱）。
- `shutdown()`：設旗標、丟棄未開始工作、清掉 slot、不 `join`、可重複呼叫；之後 `request` 無效果、`poll` 不交付。

## 5. `shell_actions.py`

- `reveal_file(path) -> tuple[bool, str]`：檔案存在 → Windows 用 `subprocess.Popen(["explorer", "/select,", str(path)])`；檔案不在但上層資料夾存在 → `os.startfile(資料夾)`，回傳 `(True, "找不到檔案，已開啟所在資料夾")`；都不在 → `(False, "找不到檔案或資料夾")`；任何 `OSError` → `(False, 說明)`。不可用 `shell=True`。
- `open_folder(path) -> tuple[bool, str]`、`open_file(path) -> tuple[bool, str]`（`os.startfile` 的 `OSError`，例如沒有關聯的播放器 → `(False, "找不到可開啟這個檔案的程式")`）。M10 會重用。

## 6. 畫面

### `parser_workbench_view.py`
- **解析列**（高約 68，卡片樣式）：網址輸入框（占位文字「貼上 YouTube 網址，或輸入歌名、歌手」）、主要按鈕「解析」（≥44）、次要按鈕「批次匯入」。Enter 送出；輸入框中 `Ctrl+A` 全選（綁定後回傳 `"break"`）；貼上沿用 Tk 預設，但不可造成重複貼上。解析中按鈕仍可按（新查詢取代舊的）。
- **剪貼簿提示**：只在視窗 `<FocusIn>` 時（由主視窗呼叫 `check_clipboard()`）讀剪貼簿；讀取例外忽略；超過 2048 字元直接略過；只有分類為 YouTube 的 `single_url`／`radio_url`／`playlist_url` 才提示；已提示過或已略過的網址不再提示。提示列在解析列下方：說明文字、「一鍵貼上並解析」、「略過」。
- **兩欄**：`grid_columnconfigure` 權重 38:62，`minsize` 300／460（邏輯像素），間距約 12。
- **左欄**（卡片）：由上而下：預覽圖（16:9；高度依可用空間，最高約 180；右下角片長）、標題（最多兩行，超出截斷加「…」）、頻道、提示文字（`notice`）、候選清單（只在超過 1 筆時；`CTkScrollableFrame`，**內部捲動**、佔剩餘空間；每列有勾選框、標題、片長；單擊列換預覽；列高 ≥38）、「改為展開播放清單」按鈕（只在 `can_expand_radio`）、格式膠囊（`MP3 320k`、`M4A`、`OPUS`，用 `CTkSegmentedButton` 或三個膠囊按鈕，高度 ≥38）、「嵌入專輯封面」開關、主要按鈕（文字用 `primary_label()`，≥44）。格式、開關、主按鈕固定在左欄底部，任何情況下都看得到。
  - 格式預設讀 `default_audio_format`；切換膠囊只影響之後加入的任務（不寫設定）。封面開關預設讀 `embed_thumbnail`，**切換時寫回設定並存檔**（記住上次選擇）。
  - `idle`：顯示操作說明。`loading`：顯示「正在解析...」。
  - `error`：失敗卡（`danger_bg`）含 `analyze_error` 的標題（附 `warning` 圖示）、原因（`detail`）、建議（`suggestion`）、錯誤代碼（`mono_font`），以及按鈕「前往系統設定複製診斷」（呼叫 `on_open_settings()`）。失敗時底部送出按鈕停用。
  - 加入成功後在送出按鈕上方顯示短訊息（「已加入 N 首」）。`add_entries` 丟例外時顯示失敗訊息，不可讓介面例外。
- 用 `after(100, ...)` 輪詢 `controller.poll()` 與 `thumbnail_loader.poll()`；元件銷毀後停止排程。
- 建構參數：`parent, controller, thumbnail_loader, queue_panel_factory 或 download_manager, settings_manager, on_open_settings, on_show_queue_page`。提供 `refresh_queue(items)`（轉給右欄）、`check_clipboard()`、`shutdown()`、`get_smoke_targets()`。

### `queue_card.py`
可重用卡片 `QueueCard(parent, model, thumbnail_loader, on_cancel, on_retry, on_remove, on_open_folder)`：64×36 縮圖、曲名（單行截斷）、格式徽章、狀態文字、百分比與速率（`mono_font`、**固定寬度靠右**）、4px 進度條（只在下載／轉檔／寫入封面／等待時顯示）、動作按鈕（取消／重試／移除／開啟資料夾，高度 ≥38）。完成卡有 `note` 時顯示它（空字串不顯示）；失敗卡顯示短錯誤標題。`update_model(model)` **原地更新**既有子元件，不可銷毀重建整張卡；按鈕集合改變時只切換按鈕的顯示。`destroy` 時 `thumbnail_loader.release(slot)`。

### `queue_panel.py`
右欄：標題列「即時佇列」、摘要「進行中 X · 共 Y」、按鈕「查看完整佇列」（呼叫 `on_show_queue_page`）；清單 `CTkScrollableFrame`（內部捲動）。`render(items)`：用 `order_for_live_panel`＋`plan_card_updates` 只建立、更新、移除、重排需要的卡片；最多顯示 30 張，超過時底部註明「其餘 N 項請到下載佇列頁查看」。空佇列顯示說明。記錄 `render_count` 供檢查。動作：取消 → `download_manager.remove_download(id)`；移除同上；重試 → `retry_download(id)`；開啟資料夾 → `shell_actions.reveal_file(saved_filepath)`，失敗時顯示訊息。

### `batch_dialog.py`
`CTkToplevel`：多行輸入框（一行一個網址）、說明（一次最多 50 首）、主要按鈕「加入佇列」、「取消」。按下後呼叫 `controller.import_batch`，在對話框內顯示各項計數說明；有加入項目時清空輸入框。深色標題列（`apply_windows_titlebar`）。

## 7. `main_window.py`

- 解析頁改掛 `ParserWorkbenchView`（`self.parse_view`），不再建立 `MusicSearchView`、不再匯入它。工作台**不是** legacy view。
- 建立 `ThumbnailLoader` 與 `WorkbenchController`。UI 事件（`UiEventBridge` 批次）到達時用同一份 `get_snapshot()` 更新徽章、佔位頁與 `parse_view.refresh_queue(snapshot)`；啟動時主動讀一次（含右欄），然後才 `start()`。右欄每批事件最多重繪一次（即每秒最多 4 次）。
- 「查看完整佇列」→ `show_page("queue")`；失敗卡按鈕 → `show_page("settings")`。
- `_on_window_focus` → `parse_view.check_clipboard()`。
- 關閉視窗與更新退出的順序：`bridge.stop()` → `controller.shutdown()` → `thumbnail_loader.shutdown()` → `parse_view.shutdown()` → 既有 `stop_all_downloads()` 流程。確認對話框取消時什麼都不可停。
- `get_smoke_targets("parse")` 回傳：`parse_bar`、`url_entry`、`parse_button`、`batch_button`、`preview_panel`、`format_chips`、`cover_switch`、`submit_button`、`queue_panel`、`full_queue_button`，以及目前右欄前三張卡 `queue_card_1`…`queue_card_3`（有幾張列幾張）。

## 8. `tools/ui_smoke.py`

- 假佇列資料改為合法的 32 位十六進位 id（前 16 碼互不相同），讓右欄有 3 張卡（待下載、完成帶 `status_note="封面未嵌入"`、失敗）。
- 解析頁檢查前，用假 `parsers` 讓工作台進入「5 筆候選」狀態（呼叫 `controller.submit`，再 `_pump_events`）；**不可**呼叫真正的 yt-dlp。
- 1200×760 下額外檢查：`preview_panel`、`format_chips`、`submit_button` 與 3 張佇列卡完整位於視窗內（捲動區內的卡片以捲動區**可視範圍**為界，代表免捲動可見）。
- 行為檢查（各自獨立函式）：
  1. 失敗狀態：假解析回傳年齡限制錯誤 → 失敗卡顯示標題、原因、建議、代碼；按設定按鈕後 `current_page == "settings"`。
  2. 解析不凍結：假解析延遲 3 秒，期間每 100ms 的 `after` 計時器實際間隔都不超過 500ms，且計時器至少跑了 20 次。
  3. 過期結果：先送出慢查詢 A、再送快查詢 B，A 後回來時畫面仍是 B。
  4. 原地更新：更新進度前後佇列卡的 widget 是同一個物件。
  5. 節流：1 秒內送 50 次假事件（直接呼叫 manager 的 `_notify_listeners` 並改進度），右欄 `render_count` 增加不超過 5（4 次加 1 次容差）且至少 1。
  6. 取消：按某張進行中／等待中卡的取消，`remove_download` 被呼叫恰好一次且卡片消失（用記錄呼叫的包裝）。
  7. 完成卡顯示「封面未嵌入」；沒有 `note` 的卡不顯示它。
- 檢查工具仍須完全隔離（不連網、不啟動子行程；縮圖 `fetch` 換成回傳失敗的假函式）。

## 測試（離線、不可建立 Tk 視窗）

- `test_workbench_controller.py`（假 parsers、假 manager、`run_in_thread` 用可手動控制的假執行器）：五種分類走對解析函式；混音單曲＋可展開，展開呼叫清單；清單截斷與略過的提示；勾選與按鈕文字；`add_selected` 只呼叫一次 `add_entries` 且內容正確；批次只有有效網址入列、各計數與說明正確、全部無效時不呼叫；失敗轉成含標題、原因、建議、代碼的錯誤；解析丟例外也變錯誤狀態；過期結果被丟棄（舊的後完成）；每次新查詢先呼叫 `terminate_parse`；「已取消」丟棄；`shutdown` 後無效果。
- `test_queue_view_model.py`：各狀態與階段的模型欄位與動作；舊項目標籤；排序；摘要；`plan_card_updates` 的建立／更新／移除／順序與「內容相同不更新」。
- `test_thumbnail_loader.py`（注入假 `fetch`，產生真的 PNG bytes）：3 個 worker 上限（量到並行數剛好 3）；快取只抓一次；同網址合併；快速換網址時舊結果不套用；`release` 後不套用；`apply` 丟例外不影響其他；逾時／非圖片／超大靜默且不重抓；非 http 不抓；50 筆排隊且假 fetch 阻塞時 `shutdown()` 3 秒內返回，放行後沒有新的 fetch 呼叫（先確認停止前有進行中與排隊工作）；日誌不含 proxy 密碼（假 proxy `http://user:s3cret@host:1`，讓 fetch 丟含該字串的例外，同時斷言例外確實發生）。
- `test_shell_actions.py`：用假的 `subprocess.Popen` 與 `os.startfile`，涵蓋三種情況、`OSError`、中文與空格路徑；**任何測試都不可真的啟動外部程式**。
- `test_add_entries.py`（假下載函式）：欄位寫入、一次存檔、不呼叫 `extract_info`（有標題時）、無標題交給背景取資訊、清單與重複略過、事件。
- `test_shell_models.py`：只在需要時更新 `ui_smoke` 純函式測試與新模組可匯入測試。

## 不要做

- 不做下載佇列頁、新版我的音樂、設定頁（M9–M11）；不刪除舊元件。
- 不改 `ytdlp_wrapper.py`、`task_files.py`。不新增相依套件。

## 驗收條件

- [ ] 單曲、混音、清單、關鍵字、批次、失敗六種情境符合上述行為。
- [ ] 解析中介面不凍結；過期結果不覆蓋新查詢。
- [ ] 佇列卡原地更新，每秒最多重繪 4 次；百分比與速率固定寬度靠右。
- [ ] 取消呼叫 `remove_download` 一次且卡片消失；完成卡顯示「封面未嵌入」。
- [ ] 無效或延遲的縮圖保留佔位；晚到的縮圖不覆蓋新預覽、不寫入已銷毀元件。
- [ ] `python tools/ui_smoke.py` 結束碼 0。
- [ ] 既有測試全部通過。

（`ui_smoke`、真實視窗與「開啟資料夾在檔案總管選取該檔」由 Claude 驗證。）

## 先前里程碑的教訓

1. 背景執行緒不可呼叫 Tk；持 `queue_lock` 不可呼叫回呼。
2. 可能死結或等待的呼叫放 daemon 執行緒並設逾時；執行緒間協調用 `threading.Event`，不靠固定 `sleep`。
3. 競態測試要證明阻塞點就是目標階段。
4. 否定斷言要同時斷言前提成立。
5. 假物件要符合真實介面；`byref` 回傳物件用 `._obj`。
6. 同一測試內多個任務 id 前 16 碼要不同；停止後的情境另開測試函式。
7. 測試不可建立 Tk 視窗、不可啟動外部程式、不可寫 `tmp_path`／`app_root` 以外的位置。
8. 靜態配色掃描看不到父容器底色，要自行檢查每個容器內的文字色。
9. 修改的檔案結尾剛好一個換行；不要改換行格式。
