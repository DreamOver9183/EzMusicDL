# M10：我的音樂

| 項目 | 內容 |
| :-- | :-- |
| 對應需求 | R-11 |
| 相依 | M7（M8、M9 已在 `main`） |
| 分支 | `rgs/m10` |

## 目標

把舊的「已下載音樂」畫面改成新版「我的音樂」：支援 `.mp3`／`.m4a`／`.opus`、可搜尋、點曲目才浮現底部操作列、掃描在背景執行緒、任何檔案或資料夾異常都不當掉。**不內建播放器**。

## 可修改的檔案（每行一個）

- `src/ytdlp_gui/gui/library_model.py`
- `src/ytdlp_gui/gui/library_controller.py`
- `src/ytdlp_gui/gui/components/my_music_view.py`
- `src/ytdlp_gui/gui/main_window.py`
- `tools/ui_smoke.py`
- `tests/test_library_model.py`
- `tests/test_library_controller.py`
- `tests/test_shell_models.py`

## 共通規則（違反會被退回）

- 顏色只用 `COLORS` 新鍵名（**不可**再用 `accent`、`bg_control` 等舊別名），文字配對只用 `TEXT_PAIRS`（依實際父容器底色；`brand_subtle` 上只能用 `text_primary`）。字級 12–18；按鈕與輸入框高度 ≥38，主要動作 ≥44（設 `is_primary_action`）。`CTkButton` 一律明確設 `width`。圓角卡片 12、按鈕與輸入框 8。1px 邊框。大小、日期用 `mono_font()`。繁體中文、零 Emoji。
- 不可用 `winfo_ismapped()` 判斷是否已排版（用 `winfo_manager()`）。`CTkFrame.bind` 綁在內部畫布，`event.widget` 不可用身分比較過濾。
- 背景執行緒不呼叫任何 Tk 方法：結果放佇列，主執行緒用 `after` 輪詢。元件銷毀時取消自己的 `after`。
- 可見文字不可被切掉；長檔名與路徑用 `queue_card.fit_text`（或把它移到 `library_model.py` 之外的共用位置**不可以**——直接匯入現有函式即可）依像素寬度截斷。
- 開啟檔案與資料夾一律用 `utils/shell_actions.py`；不用 `shell=True`、不直接呼叫 `os.startfile`／`subprocess`。
- `ctk.CTkScrollableFrame` 的捲軸顏色用色票（比照 `queue_view.py`）。
- 新模組匯入時不建立 Tk 物件、型別註記名稱都要匯入、要被測試匯入。

## 1. `library_model.py`（純邏輯，不匯入 tkinter／customtkinter）

- `AUDIO_EXTENSIONS = (".mp3", ".m4a", ".opus")`，比對不分大小寫。
- `Track`（frozen dataclass）：`path`（Path）、`name`（檔名去副檔名）、`extension`（小寫含點）、`format_label`（`MP3`、`M4A`、`OPUS`）、`size`（bytes）、`mtime`（float）。
- `scan_library(folder) -> ScanResult(tracks, error)`：只掃資料夾**第一層**的一般檔案（`os.scandir`；**不遞迴**，因此不會進入 `.ezdl-*` 暫存夾）。依 `mtime` 新到舊，同時間依名稱。單一檔案 `stat` 失敗就略過該檔。資料夾層級錯誤回傳空清單與繁中原因：不存在 → `找不到存檔資料夾`；是檔案不是資料夾 → `存檔位置不是資料夾`；`PermissionError` → `沒有權限讀取存檔資料夾`；其他 `OSError` → `無法讀取存檔資料夾`。任何情況都不丟例外。`folder` 為空字串視為找不到（不可掃描目前工作目錄）。
- `filter_tracks(tracks, query) -> list`：以空白分詞，每個詞都要出現在曲名中（`casefold` 比對）；空查詢回傳全部；順序不變。
- `visible_tracks(tracks, limit=100) -> (list, hidden_count)`。
- `describe_track(track) -> str`：`<大小> · <YYYY/MM/DD HH:MM>`（大小用 `ytdlp_wrapper.format_bytes`）；時間戳記異常時只顯示大小，不丟例外。

## 2. `library_controller.py`（純邏輯）

`LibraryController(folder_provider, scan=None, run_in_thread=None)`

- `refresh()`：遞增序號、狀態 `scanning`，背景呼叫 `scan(folder)`；結果只放進佇列。`poll() -> bool`（主執行緒）只套用**目前序號**的結果；有變化回傳 True。掃描丟例外要變成錯誤狀態。
- 狀態：`phase`（`idle`、`scanning`、`ready`、`error`）、`error`、`folder`（本次掃描的路徑字串）、`total`（全部曲目數）、`query`、`matches`（過濾後全部）、`visible`（前 100）、`hidden_count`、`selected`（`Track` 或 None）。
- **搜尋對全部檔案**，不是只對顯示中的 100 筆。
- `set_query(text)`、`select(path)`（不在清單中忽略）、`clear_selection()`。重新掃描後選取的檔案若仍存在就保留（用新的 `Track`），否則清除。搜尋把選取的曲目濾掉時保留選取（底部列仍可操作）。
- 掃描中保留上一次的清單（避免畫面閃爍清空）；換了資料夾時清空舊清單與選取。
- `shutdown()`：之後 `refresh` 無效果、`poll` 回傳 False，不 `join`。

## 3. `my_music_view.py`（整個改寫）

保留類別名 `MyMusicView` 與建構參數 `(parent, settings_manager, on_count_changed=None)`，保留 `refresh_list()`（改為觸發背景掃描）與 `open_downloads_folder()`；新增 `shutdown()`、`get_smoke_targets()`、`render_count`。**移除** `is_legacy_view`。

- 頂部卡片：標題「我的音樂」、存檔資料夾路徑（單行截斷）、按鈕「開啟資料夾」「重新整理」、搜尋輸入框（占位「搜尋曲名」，輸入後約 200ms 去抖動）、數量文字（有搜尋時「符合 N / 共 M 首」，否則「共 M 首」）。
- 清單：每列有格式徽章、曲名（單行截斷）、`describe_track`。列高 ≥38；**整列（含子元件）可點擊**選取，選中列用 `brand_subtle` 底＋`brand_accent` 框（其上文字一律 `text_primary`）。列內不放播放或開啟按鈕。
- 超過 100 筆時清單底部註明「僅顯示前 100 首，請用搜尋縮小範圍（另有 N 首）」。
- 大量列分批建立（每批約 20 列，用 `after` 排程），新的重繪開始時取消尚未完成的批次。清單內容沒變時不重建列（只更新選取樣式）。
- **底部列**（只在有選取時出現，固定在清單下方）：曲名、格式，按鈕「用系統播放器開啟」（主要動作 ≥44）、「開啟所在資料夾」、「關閉」。「關閉」清除選取並隱藏底部列。
- 開啟失敗：`shell_actions.open_file` 回傳失敗時在底部列顯示訊息（例如「找不到可開啟這個檔案的程式」），「開啟所在資料夾」仍可用。檔案已不存在時顯示「找不到檔案，清單已重新整理」並重新掃描；不可丟例外。「開啟所在資料夾」用 `reveal_file`。
- 狀態畫面：掃描中且沒有舊清單時顯示「正在讀取音樂資料夾...」；`error` 顯示原因與路徑，並保留「重新整理」；資料夾沒有任何音訊檔時顯示「目前尚無已下載的音樂」與「到「網址解析」頁加入下載」；搜尋沒有結果時顯示「沒有符合的曲目」。互斥的狀態不可同時顯示。
- `on_count_changed(total)` 在掃描結果套用時呼叫（主執行緒）；掃描失敗時回報 0。
- 用 `after(100, ...)` 輪詢 `controller.poll()`；`destroy`／`shutdown` 取消排程。

## 4. `main_window.py`

- 我的音樂頁不再標 `is_legacy_view`；`get_smoke_targets("library")` 回傳 `my_music_view.get_smoke_targets()`。
- 切到該頁、下載完成數增加、存檔位置變更時呼叫 `refresh_list()`。
- 關閉與更新退出順序中加入 `library_view.shutdown()`（在 `stop_all_downloads()` 之前）。

## 5. `tools/ui_smoke.py`

- `get_smoke_targets` 應含：`library_header`、`search_entry`、`refresh_button`、`open_folder_button`、`library_list`、前三列 `track_row_1`…，有選取時另含 `track_bar`、`play_button`、`reveal_button`、`close_bar_button`。
- 假音樂檔含 `.mp3`、`.M4A`、`.OPUS`（大寫副檔名）與一個 `.txt`、一個 `.ezdl-0000000000000000` 子資料夾內的 `.mp3`（不可出現在清單）。
- 版面檢查在「有選取（底部列顯示）」與「沒選取」兩種狀態、兩種尺寸都做。
- 行為檢查（各自建立所需狀態；`shell_actions` 的開啟函式一律換成記錄呼叫的假函式，**不可啟動任何外部程式**）：
  1. 三種副檔名（含大寫）都列出，`.txt` 與暫存夾內檔案不列出；側欄徽章＝總數。
  2. 搜尋只留下符合者、數量文字正確；清空後恢復。
  3. 點一列（對列內的文字元件送 `<Button-1>`）→ 底部列出現且按鈕呼叫對應假函式並帶正確路徑；「關閉」後底部列消失。
  4. 假的 `open_file` 回傳「找不到可開啟這個檔案的程式」→ 底部列顯示該訊息，「開啟所在資料夾」仍可用。
  5. 選取後把該檔刪掉再按播放 → 顯示「找不到檔案」訊息、清單重新整理後不含它、沒有例外。
  6. 105 個檔案 → 顯示 100 列與註記（另有 5 首），徽章為 105；搜尋能找到第 101 名之後的曲目。
  7. 存檔資料夾改成不存在的路徑 → 顯示原因、徽章 0、沒有任何列。
  8. 假掃描延遲 3 秒期間，每 100ms 的 `after` 計時器間隔不超過 500ms，計時器至少跑 20 次；先慢後快兩次掃描，慢的後回來時畫面維持快的結果。
- 所有假檔案建立在工具自己的暫存目錄內；刪除檔案只限該目錄內自己建立的檔案，刪除前斷言路徑在暫存目錄內。

## 測試（離線、不可建立 Tk 視窗、不啟動外部程式）

- `test_library_model.py`：三種副檔名與大寫、非音訊與子資料夾忽略、排序、`stat` 失敗略過、四種資料夾錯誤（`PermissionError` 用 `monkeypatch` 模擬）與空字串、搜尋分詞與大小寫、中文、上限、`describe_track` 異常時間。
- `test_library_controller.py`：背景結果經 `poll` 套用、過期結果丟棄（**依序號回傳不同資料**，確認舊的後完成）、例外變錯誤、搜尋對全部、選取保留與清除、換資料夾清空、`shutdown`。

## 不要做

- 不做設定頁（M11）、不刪除舊元件檔、不改 `core/`、`utils/`。
- 不讀取音訊中繼資料、不新增相依套件、不內建播放器、不提供刪除檔案功能。

## 驗收條件

- [ ] 混合三種副檔名（含大寫）的資料夾掃描、排序、搜尋正確。
- [ ] 超過 100 檔有提示，徽章顯示總數。
- [ ] 底部列顯示與關閉；檔案消失、沒有關聯播放器、資料夾不存在或無權限時不當掉並說明原因。
- [ ] 掃描在背景執行緒，過期結果不覆蓋。
- [ ] `python tools/ui_smoke.py` 結束碼 0；既有測試全部通過。

## 先前里程碑的教訓

1. 競態測試的假物件要在呼叫當下固定各次回傳值；否定斷言先斷言前提。
2. 版面驗收要涵蓋「先有內容、再改視窗尺寸」；版面工具要量到列內部文字。
3. 工具要擋住所有會啟動背景工作或外部程式的入口。
4. 清單內容沒變時不要整個重建；重排時底部註記要固定在最底。
5. 修改的檔案結尾剛好一個換行；不要改換行格式。
