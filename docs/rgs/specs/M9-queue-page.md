# M9：下載佇列頁

> 交付後更正（見 `docs/rgs/reviews/M9.md`）：完成與失敗列的詳細區放在動作按鈕左側。

| 項目 | 內容 |
| :-- | :-- |
| 對應需求 | R-10、R-7 |
| 相依 | M8（已在 `main`） |
| 分支 | `rgs/m9` |

## 目標

把佇列佔位頁換成全寬的下載佇列頁，並處理 M8 審查延後的項目。

## 可修改的檔案（每行一個）

- `src/ytdlp_gui/gui/queue_view_model.py`
- `src/ytdlp_gui/gui/components/queue_view.py`
- `src/ytdlp_gui/gui/components/queue_card.py`
- `src/ytdlp_gui/gui/components/queue_panel.py`
- `src/ytdlp_gui/gui/components/parser_workbench_view.py`
- `src/ytdlp_gui/gui/components/placeholder_views.py`
- `src/ytdlp_gui/gui/main_window.py`
- `src/ytdlp_gui/core/ytdlp_wrapper.py`
- `src/ytdlp_gui/core/info_fetcher.py`
- `src/ytdlp_gui/core/download_manager.py`
- `tools/ui_smoke.py`
- `tests/test_queue_view_model.py`
- `tests/test_workbench_controller.py`
- `tests/test_thumbnail_loader.py`
- `tests/test_playlist.py`
- `tests/test_shell_models.py`

## 共通規則（同 M8，違反會被退回）

- 顏色只用 `COLORS` 新鍵名，文字配對只用 `TEXT_PAIRS`（依實際父容器底色）。字級 12–18；按鈕高度 ≥38，主要動作 ≥44（設 `is_primary_action`）。`CTkButton` 一律明確設 `width`。圓角卡片 12、按鈕 8、膠囊 14。繁體中文、零 Emoji。
- 不可用 `winfo_ismapped()` 判斷是否已排版（用 `winfo_manager()`）。`CTkFrame.bind` 的 `event.widget` 是內部畫布，不可用身分比較過濾。
- 背景執行緒不呼叫 Tk。元件元件銷毀時取消自己的 `after` 計時器。
- 膠囊／分頁不用 `CTkSegmentedButton`。
- 元件上可見的文字不可被切掉；長路徑與曲名用 `fit_text` 依像素寬度截斷。
- 型別註記用到的名稱都要匯入；新模組要被測試匯入且匯入時不建立 Tk 物件。

## 1. `queue_view_model.py`

- `QUEUE_FILTERS = ("all", "active", "completed", "failed")`，標籤 `全部`、`進行中`、`已完成`、`失敗`。
- `filter_counts(items) -> dict[str, int]`：`all`＝不含已取消；`active`＝下載中＋等待中。
- `filter_items(items, key) -> list`：先 `order_for_live_panel` 再過濾；未知鍵當 `all`。
- `row_detail_text(model) -> tuple[str, str]`（回傳「第一行」「第二行」）：完成 → 第一行為完整輸出路徑（`saved_filepath`，沒有時 `output_path`），第二行為檔案大小（沒有時空字串）；失敗 → 第一行 `錯誤代碼 <code>`（沒有代碼用 `UNKNOWN_ERROR`），第二行為 `error_message`（含原因與建議；沒有時用 `error_title`）；其他 → 兩個空字串。
- 空清單說明文字 `empty_message(filter_key)`：四種各不同。

## 2. `queue_card.py`

- 增加建構參數 `detailed: bool = False`。`detailed=True` 時在卡片下方多一個詳細區：完成列顯示路徑（單行、依寬度用 `fit_text` 截斷）與大小（`mono_font`）；失敗列**預設展開**，顯示錯誤代碼（`mono_font`）與完整說明（自動換行，換行寬度跟著卡片寬度更新，不可造成 `<Configure>` 迴圈）。`status_note` 沿用既有註記顯示。
- `detailed=False`（解析頁右欄）外觀與行為不變。
- `update_model` 仍是原地更新；詳細區隨狀態顯示或隱藏。

## 3. `queue_view.py`

`QueueView(parent, download_manager, thumbnail_loader, on_go_to_parse=None)`

- 頂部：標題「下載佇列」；篩選膠囊列（四個，文字含數量，例如 `失敗 2`；選中樣式同 M8 格式膠囊：`brand_subtle` 底、`brand_accent` 框、`text_primary` 字）；右側批次按鈕「重試全部失敗」「清除已完成」「清除失敗」，對應數量為 0 時停用。
- 批次動作：`retry_all_failed()`、`clear_completed()`、`clear_failed_downloads()`。**清除只移出清單，不刪除已下載的檔案**；在按鈕列下方以一行小字說明。
- 清單：`CTkScrollableFrame`，用 `QueueCard(detailed=True)`；`plan_card_updates` 增量更新；只在成員或順序改變時重排；最多顯示 100 列，超過時底部註明「其餘 N 項未顯示」並固定在最底。
- 列動作：等待中／下載中 →「取消」呼叫 `remove_download(id)`；失敗 →「重試」`retry_download`、「移除」`remove_download`；完成 →「開啟資料夾」（`shell_actions.reveal_file(saved_filepath)`；`saved_filepath` 空白時開 `output_path` 資料夾），失敗時在頁面上顯示訊息（`danger_text`，幾秒後清除）。
- 篩選後沒有項目時顯示 `empty_message`；佇列完全沒有任務時另顯示按鈕「前往網址解析」（呼叫 `on_go_to_parse`）。
- `refresh(items)`、`set_filter(key)`、`current_filter`、`render_count`、`get_cards()`、`get_smoke_targets()`（`filter_bar`、四個 `filter_<key>`、`retry_all_button`、`clear_completed_button`、`clear_failed_button`、`queue_list`、前三列 `queue_row_1`…）。

## 4. `main_window.py`

- 用 `QueueView` 取代 `QueuePlaceholderView`（從 `placeholder_views.py` 移除該類別，保留設定佔位）。
- UI 事件批次：佇列頁**可見時**才重繪它；不可見時只記下需要更新，`show_page("queue")` 時用最新的 `get_snapshot()` 重繪。切到解析頁時同樣確保右欄是最新的。
- `get_smoke_targets("queue")` 回傳佇列頁目標。
- 關閉流程加上佇列頁的清理（若有計時器）。

## 5. M8 延後項目

1. **片長格式**：不到一分鐘的影片 yt-dlp 的 `duration_string` 是 `"19"`。在 `ytdlp_wrapper` 加一個函式 `format_duration_text(entry) -> str`：`duration_string` 含 `:` 才直接用；否則用 `_format_duration(entry.get("duration"))`（沒有 `duration` 但 `duration_string` 是純數字時以它當秒數）。`_normalize_entry`、`download_manager._get_video_info`、`info_fetcher` 三處都改用它。`test_playlist.py` 加測試（19 秒 → `00:19`、`3:21` 保持、都沒有 → `未知長度`）。
2. `tests/test_workbench_controller.py::test_workbench_outdated_results_discarded` 是空過的：假解析器在**執行時**讀回傳值，兩次查詢拿到同一份資料。改成依查詢字串回傳不同資料；斷言舊任務確實執行過（記錄呼叫）且畫面仍是新結果。拿掉 `poll` 中的序號檢查時這個測試必須失敗。
3. `_DefaultParsers` 加測試：用 `monkeypatch` 換掉 `ytdlp_wrapper.search_youtube`、`get_last_error`、`extract_playlist_entries`，驗證參數（`max_results=8`、`max_entries=50`、`timeout=30`）與空結果時讀取錯誤字串。（`conftest` 的離線防護會換掉這些函式，用 `monkeypatch` 再覆蓋即可。）
4. `tests/test_thumbnail_loader.py`：並行上限與停止測試改用 `threading.Event`／計數條件等待（不靠固定 `sleep` 當前提）；`release` 測試先等到假抓取確實完成再做否定斷言；日誌不含密碼的測試先斷言 `caplog.records` 非空且含例外型別名稱。
5. 移除 `parser_workbench_view.py`、`queue_card.py`、`queue_panel.py` 中沒用到的匯入。

## 6. `tools/ui_smoke.py`

- 佇列頁的版面檢查（兩種尺寸，含文字截斷與字級／高度規則；1200×760 前三列要完整可見）。
- 行為檢查（各自建立需要的狀態，不依賴順序；假項目用互不相同的 32 位十六進位 id）：
  1. 篩選膠囊的數量與佇列一致；選 `失敗` 只顯示失敗列、選 `已完成` 只顯示完成列。
  2. 佇列頁某一列按「取消」→ `remove_download` 恰好一次、該列消失；切回解析頁右欄也沒有它。
  3. 「重試全部失敗」→ 失敗列變為等待中，解析頁右欄同步。
  4. 「清除已完成」「清除失敗」只移除對應狀態；對應按鈕在數量為 0 時停用。
  5. 完成列在有 `status_note` 時顯示「封面未嵌入」，沒有時不顯示；失敗列顯示錯誤代碼與說明且不需點擊展開。
  6. 佇列頁不可見時送事件不增加它的 `render_count`；切回去後內容是最新的。
  7. 清除與重試**不刪除**完成項的輸出檔（在暫存下載夾放一個假檔作為完成項的 `saved_filepath`，清除後仍存在）。
- 佇列頁既有的佔位檢查改成新目標。檢查工具仍完全隔離。

## 測試（離線、不可建立 Tk 視窗）

`test_queue_view_model.py` 加：篩選計數、過濾與順序、`row_detail_text` 各狀態、空訊息。`test_shell_models.py` 更新匯入清單。

## 不要做

- 不做新版我的音樂與設定頁（M10、M11）；不刪除舊元件檔。
- 不改下載、暫存夾、佇列管理的行為（`download_manager.py` 只可改片長格式那一處）。

## 驗收條件

- [ ] 篩選計數正確；失敗列顯示代碼與建議；重試與清除和即時佇列同步。
- [ ] 取消呼叫 `remove_download` 一次且列消失。
- [ ] 完成列顯示路徑、大小、開啟資料夾，`status_note` 顯示規則正確。
- [ ] 清除不刪除已下載的檔案。
- [ ] `python tools/ui_smoke.py` 結束碼 0；既有測試全部通過。

## 先前里程碑的教訓

1. 競態測試要證明阻塞點就是目標階段；假物件在呼叫當下固定各次回傳值。
2. 否定斷言要同時斷言前提成立。
3. 版面驗收要涵蓋「先有內容、再改視窗尺寸」。
4. 版面工具要量到卡片內部文字；工具的每個行為檢查自己建立狀態。
5. 測試不可建立 Tk 視窗、啟動外部程式或寫暫存目錄以外的位置。
6. 修改的檔案結尾剛好一個換行；不要改換行格式。
