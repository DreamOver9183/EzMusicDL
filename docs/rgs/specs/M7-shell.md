# M7：主框架

| 項目 | 內容 |
| :-- | :-- |
| 對應需求 | R-9、R-8 |
| 相依 | M4、M6（已在 `main`） |
| 分支 | `rgs/m7` |

## 目標

換成新的主框架：左側側欄、四個頁面、更新橫幅、底部狀態列（含 Cookie 燈號），視窗尺寸依螢幕工作區夾限；建立 `tools/ui_smoke.py` 版面檢查工具骨架。過渡期：解析頁掛**舊的** `MusicSearchView`、我的音樂掛**舊的** `MyMusicView`、下載佇列頁是佔位、系統設定頁是開啟舊 `HelpDialog` 的入口。**舊功能不可退化**。

## 可修改的檔案（每行一個）

- `src/ytdlp_gui/gui/main_window.py`
- `src/ytdlp_gui/gui/window_geometry.py`
- `src/ytdlp_gui/gui/ui_event_bridge.py`
- `src/ytdlp_gui/gui/components/sidebar_nav.py`
- `src/ytdlp_gui/gui/components/status_bar.py`
- `src/ytdlp_gui/gui/components/placeholder_views.py`
- `tools/ui_smoke.py`
- `tests/test_window_geometry.py`
- `tests/test_ui_event_bridge.py`
- `tests/test_shell_models.py`

除 `main_window.py` 外都是新檔。**不要**修改 `music_search_view.py`、`my_music_view.py`、`help_dialog.py`、`core/`、`utils/`。

## 設計

共通：顏色只用 `theme.COLORS` 的**新鍵名**（不用 `accent`、`bg_control` 等舊別名），文字配對只用 `TEXT_PAIRS`；字型 `font()`／`mono_font()`，字級 12–18；按鈕高度 ≥38（主要動作 ≥44）；圓角卡片 12、按鈕 8；繁體中文、零 Emoji。新模組匯入時不可建立任何 Tk 物件。

### 1. `window_geometry.py`（純函式，不匯入 tkinter／customtkinter）

- `compute_window_geometry(work_width, work_height, preferred=(1200, 760), minimum=(1020, 660), title_bar_reserve=40) -> WindowGeometry(width, height, min_width, min_height)`，單位是**邏輯像素**。
- 可用高度 = `work_height - title_bar_reserve`。`width = min(preferred_w, work_width)`、`height = min(preferred_h, 可用高度)`；`min_width = min(minimum_w, width)`、`min_height = min(minimum_h, height)`。任何結果都不超過工作區（高度含標題列預留），且至少為 1。工作區值不合理（≤0）時回傳偏好值。
- `get_logical_work_area(scaling) -> Optional[Tuple[int, int]]`：Windows 用 `SystemParametersInfoW(SPI_GETWORKAREA)` 取得實體像素再除以 `scaling`；非 Windows 或失敗回傳 `None`。
- `main_window.py` 啟動時：取得視窗縮放（`ctk.ScalingTracker.get_window_scaling(root)`，失敗用 1.0）與工作區，套用 `root.geometry(f"{w}x{h}")` 與 `root.minsize(min_w, min_h)`（CustomTkinter 的這兩個方法吃邏輯像素）；取不到工作區時用偏好值。

### 2. `ui_event_bridge.py`

`UiEventBridge(root, download_manager, interval_ms=250)`：
- 向 `download_manager.add_listener` 註冊；監聽回呼（任意執行緒）**只**把 `(event, id)` 放進 `queue.Queue`，**不呼叫任何 Tk 方法**。
- 在主執行緒用 `root.after(interval_ms, ...)` 週期性取出全部事件，合併成「去重且保留首次出現順序」的清單，非空時呼叫每個訂閱者 `handler(events)` 一次。因此畫面更新每秒最多 4 次。
- `subscribe(handler) -> unsubscribe`；某訂閱者丟例外只記 log，不影響其他人與下一輪。
- `stop()`：取消監聽與排程，可重複呼叫；停止後不再呼叫訂閱者。`root` 已銷毀時 `after` 丟例外要安全忽略。
- 這是之後里程碑唯一的「背景事件 → 畫面」通道。

### 3. `sidebar_nav.py`

- 固定寬度 168（邏輯像素），底色 `bg_chrome`，右側 1px `border_hairline`。
- 四個項目依序：`parse`「網址解析」（圖示 `search`）、`queue`「下載佇列」（`queue`）、`library`「我的音樂」（`music`）、`settings`「系統設定」（`settings`，置於側欄底部）。每項高度 ≥44，圖示加文字靠左。
- 選取狀態：左緣 3px `brand_accent` 指示條、底色 `brand_subtle`、文字 `text_primary`、圖示用 `brand` 變體；未選取：透明底、`text_secondary`、`muted` 圖示、懸浮 `bg_control_hover`。
- 佇列與音樂項目有徽章（數字，`mono_font`，字級 ≥12）：`set_badge(key, count)`；0 時隱藏，超過 999 顯示 `999+`。徽章底 `bg_elevated`、字 `text_primary`。
- `SidebarNav(parent, on_select)`；`select(key)` 只更新外觀（不呼叫 `on_select`）；點擊呼叫 `on_select(key)`。

### 4. `status_bar.py`

- 底部列，底色 `bg_chrome`，高度約 44。由左至右：yt-dlp 版本、FFmpeg 狀態、Cookie 燈號；最右是程式版本。版本號用 `mono_font`。
- **不顯示存檔路徑**（舊狀態列在長路徑時把其他資訊擠到截斷）。
- yt-dlp／FFmpeg 有問題時用 `warning` 圖示加文字（不可只靠顏色）。
- Cookie 燈號是可點擊的按鈕（高度 ≥38）：圓點加 `COOKIE_STATUS_LABELS` 的文字。圓點顏色：匿名 `status_neutral`、已載入 `status_success`、需注意 `status_converting`；需注意時另顯示 `warning` 圖示。文字一律用合法配對的文字色。點擊呼叫 `on_cookie_click()`。
- 模型與外觀分開：提供純函式 `describe_engine_status(report_or_status_dict) -> (ytdlp_text, ytdlp_ok, ffmpeg_text, ffmpeg_ok)` 與 `describe_cookie_status(state) -> (label, dot_color_key, needs_attention)`（未知狀態當匿名）。`report_or_status_dict` 可能是 `binary_manager.BootstrapReport` 或 `get_engine_status()` 的 dict（其中失敗值含「未安裝或損壞」）。FFmpeg 版本字串過長時只顯示「FFmpeg 就緒」。
- 方法：`set_engine(...)`、`set_cookie(state)`。

### 5. `placeholder_views.py`

- `QueuePlaceholderView(parent)`：標題「下載佇列」，說明「完整的佇列管理頁將在後續版本提供。」，以及目前任務數（「等待中與下載中 N 項，已完成 N 項，失敗 N 項」），方法 `update_counts(pending_active, completed, failed)`。
- `SettingsPlaceholderView(parent, on_open_settings)`：標題「系統設定」，說明文字，主要按鈕「開啟設定與修復」（高度 ≥44）。
- 兩者都是卡片樣式（`bg_surface`、圓角 12、1px 邊框）。

### 6. `main_window.py`

- 版面：第 0 欄側欄（跨全高，不含狀態列）；第 1 欄是內容區（更新橫幅在上、頁面在下）；最下列狀態列跨兩欄。移除舊頂部工具列與舊狀態列。
- 頁面切換 `show_page(key)`（`parse`、`queue`、`library`、`settings`）：同時只有一頁 `grid`；切到 `library` 時呼叫 `library_view.refresh_list()`；切到 `settings` 時呼叫 `download_manager.refresh_cookie_status()` 並更新燈號。啟動預設 `parse`。
- 音樂徽章沿用 `MyMusicView` 的 `on_count_changed`。
- 佇列徽章＝狀態為 `PENDING` 或 `DOWNLOADING` 的項目數；用 `UiEventBridge` 訂閱，從 `get_snapshot()` 計算，同時更新佔位頁計數。`cookie_status` 事件更新燈號。UI 註冊完成後**主動讀一次**（徽章、計數、燈號），然後才 `download_manager.start()`（保留現有 `root.after` 啟動順序，確保在訂閱之後）。
- 有下載完成時（事件造成已完成數量增加）重新整理音樂清單，讓重新啟動後續傳完成的歌曲也出現（舊解析頁只追蹤本次按下的下載）。
- 舊解析頁需要的回呼照舊（下載完成重新整理、開啟資料夾）。
- 更新橫幅：外觀改用新色鍵；功能不變（偵測到新版顯示、可關閉、本次執行不再自動出現、手動檢查結果可再顯示）；「前往更新」維持開啟 `HelpDialog`。橫幅顯示在內容區頂端，任何頁面都看得到。
- `_on_window_focus`：只處理 root 本身；剪貼簿檢查（解析頁）與 Cookie 重新整理照舊，之後更新燈號。
- 引擎修復完成（`_on_engine_repaired`）更新狀態列；`_on_save_path_changed` 重新整理音樂清單。
- 關閉視窗與更新退出：先 `UiEventBridge.stop()`，其餘流程不變。
- 為了版面檢查工具，`YTDLPGUIApp` 提供：`PAGE_KEYS`（四個鍵的 tuple）、`show_page(key)`、`get_smoke_targets(page_key) -> Dict[str, widget]`（回傳該頁「應顯示且需在視窗內」的具名元件；全域元件 `sidebar`、`status_bar`、`cookie_lamp`、四個導覽按鈕 `nav_<key>` 每頁都包含）。本里程碑各頁自己的目標：`parse`→`parse_view`；`queue`→`queue_placeholder`；`library`→`library_view`；`settings`→`settings_placeholder`、`open_settings_button`。
- 舊畫面（`MusicSearchView`、`MyMusicView`）的實例設屬性 `is_legacy_view = True`（供工具略過尺寸規則）。主要動作按鈕設屬性 `is_primary_action = True`。

### 7. `tools/ui_smoke.py`

用法：`python tools/ui_smoke.py [--screenshots <資料夾>]`。需要已登入的 Windows 互動桌面。

- **完全隔離**：在 `tempfile.TemporaryDirectory` 內建立假的程式根目錄與下載夾；匯入 GUI 前把 `ytdlp_gui.utils.paths.__file__` 指到假根目錄內的假路徑（做法比照 `tests/conftest.py` 的 `app_root`，含各模組的 `get_default_downloads_dir` 替換與 `chdir`）；啟動前**斷言** `paths.get_app_root()` 與下載夾都在暫存目錄內，否則立刻失敗退出。不使用 `shutil.rmtree` 等手動刪除（交給 `TemporaryDirectory`）。
- 不連網、不啟動任何子行程：`UpdateChecker.check` 回傳無更新；`ytdlp_wrapper` 的 `download`、`extract_info`、`search_youtube`、`extract_playlist_entries` 換成會記錄違規並回傳失敗值的假函式；`binary_manager.get_engine_status` 回傳假資料。不呼叫啟動檢查。
- 假資料：下載夾放 3 個假音訊檔；佇列檔放 3 筆（待下載、完成、失敗），但**不讓下載開始**（把 `DownloadManager.start` 換成不做事）。
- 在 **1200×760** 與 **1020×660**（邏輯像素）兩種尺寸，對四個頁面逐一：`show_page`、`update`，對 `get_smoke_targets` 的每個元件檢查：已 `winfo_ismapped`；邊界在視窗內（若位於捲動區內，以捲動區可視範圍為界）；文字需求寬度不超過元件寬度（有文字的 CTkLabel／CTkButton：`winfo_reqwidth() <= winfo_width() + 2`）。
- 走訪所有可見元件（略過 `is_legacy_view` 子樹）：CTk 字型大小在 12–18；`CTkButton`／`CTkEntry` 高度換算邏輯像素（`winfo_height() / ctk.ScalingTracker.get_widget_scaling(widget)`）≥38（容許 1px 誤差）；`is_primary_action` 的按鈕 ≥44。
- 工具若工作區放不下指定尺寸，該尺寸標為 `SKIPPED` 並說明（不可當作通過），結束碼 2。
- 另做行為檢查：假的更新資訊 → 橫幅顯示 → 按「稍後提醒」後不可見；觸發 Cookie 燈號的 `invoke()` 後目前頁面是 `settings`。
- 每項失敗列出「尺寸／頁面／元件／原因」；有失敗結束碼 1，全部通過結束碼 0，最後印一行摘要（檢查數、失敗數）。**檢查數為 0 視為失敗。**
- `--screenshots`：每個尺寸與頁面用 `PIL.ImageGrab.grab(window=<頂層 hwnd>)` 存圖（只擷取本程式視窗）。
- 啟動時設 watchdog（90 秒後 `os._exit(3)`）。
- 之後里程碑會往這裡加各頁檢查，請把各檢查寫成清楚的獨立函式；純判斷函式（邊界是否在容器內、字級與高度規則）不依賴 Tk，方便離線測試。

## 測試（離線、**不可建立任何 Tk／CTk 視窗**）

1. `test_window_geometry.py`：工作區 1280×672 與 1920×1040、很小的工作區（800×500）、不合理值；每個結果都不超過工作區（高度含預留），最小尺寸不大於初始尺寸；1920×1040 得到 1200×760／1020×660。模組匯入後 `sys.modules` 不需要 tkinter（用子行程或檢查原始碼沒有匯入皆可）。
2. `test_ui_event_bridge.py`：用假 root（記錄 `after` 排程，由測試手動執行）與假 manager。監聽回呼從背景執行緒呼叫時沒有呼叫任何 root 方法；一個週期內 50 個事件只呼叫訂閱者一次且去重保序；沒有事件時不呼叫；訂閱者例外隔離；取消訂閱；`stop()` 後不再呼叫且監聽已移除；排程間隔是 250。
3. `test_shell_models.py`：`describe_engine_status`（成功報告、失敗報告、dict 正常與「未安裝或損壞」、超長版本字串）、`describe_cookie_status`（三種與未知）、回傳的色鍵存在於 `COLORS`；`tools/ui_smoke.py` 的純判斷函式。匯入 `tools/ui_smoke.py` 不可建立視窗、不可改動路徑（隔離動作放在 `main()` 內）。

## 不要做

- 不做解析列、工作台、佇列頁、新版我的音樂、設定頁（M8–M11）。
- 不改 `core/`。不新增相依套件。

## 驗收條件

- [ ] 四個頁面可切換；舊搜尋與我的音樂功能照常；設定頁可開啟 `HelpDialog`。
- [ ] 狀態列如實顯示引擎與 Cookie 狀態，點燈號到設定頁；不顯示路徑。
- [ ] 視窗尺寸不超過工作區。
- [ ] `python tools/ui_smoke.py` 結束碼 0。
- [ ] 既有測試全部通過。

（`ui_smoke` 與真實視窗操作由 Claude 執行。）

## 先前里程碑的教訓

1. 背景執行緒不可直接呼叫 Tk；持 `queue_lock` 不可呼叫回呼。
2. 測試不可建立 Tk 視窗、不可寫 `tmp_path` 以外的位置、不可用固定磁碟路徑。
3. 否定斷言要同時斷言前提成立；檢查工具「檢查數為 0」不可算通過。
4. 掃描識別字的 regex 要加邊界；配色要看實際父容器底色。
5. 假物件要符合真實介面。
6. 修改的檔案結尾剛好一個換行；不要改換行格式。
