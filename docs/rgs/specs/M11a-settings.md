# M11a：系統設定頁、修復時暫停下載、通知改主執行緒

| 項目 | 內容 |
| :-- | :-- |
| 對應需求 | R-12 |
| 相依 | M3、M9、M10（都已在 `main`） |
| 分支 | `rgs/m11a` |

## 目標

用內嵌的「系統設定」頁取代佔位頁與舊彈窗 `HelpDialog`。舊彈窗的每一項功能都要有對應位置。**本任務不刪除任何舊檔案、不改 `build.py`**（下一個任務做）。

## 可修改的檔案（每行一個）

- `src/ytdlp_gui/gui/settings_controller.py`
- `src/ytdlp_gui/gui/components/settings_view.py`
- `src/ytdlp_gui/gui/main_window.py`
- `src/ytdlp_gui/gui/components/parser_workbench_view.py`
- `src/ytdlp_gui/gui/workbench_controller.py`
- `src/ytdlp_gui/core/download_manager.py`
- `src/ytdlp_gui/core/process_tracker.py`
- `src/ytdlp_gui/core/info_fetcher.py`
- `src/ytdlp_gui/utils/notifications.py`
- `tools/ui_smoke.py`
- `tests/test_settings_controller.py`
- `tests/test_maintenance_pause.py`
- `tests/test_notifications.py`
- `tests/test_shell_models.py`
- `tests/test_workbench_controller.py`

先讀：`gui/components/help_dialog.py`（要搬移的功能清單）、`gui/main_window.py`、`core/download_manager.py`（`_process_queue`、`_download_worker`、`_on_subprocess_progress`、`stop_all_downloads`）、`core/process_tracker.py`、`core/info_fetcher.py`、`gui/library_controller.py`（背景結果經佇列輪詢的既有寫法）、`gui/components/my_music_view.py`（版面寫法與 `scaled_measure` 用法）。

## 共通規則（違反會被退回）

- 顏色只用 `COLORS` 新鍵名（不可用 `accent`、`bg_control`、`danger` 等舊別名），文字配對只用 `TEXT_PAIRS`（依實際父容器底色）。字級 12–18；按鈕、輸入框、分段選擇鈕高度 ≥38，主要動作 ≥44（設 `is_primary_action`）。`CTkButton` 明確設 `width`。卡片圓角 12、按鈕 8，1px 邊框。版本號、大小用 `mono_font()`。繁體中文、零 Emoji。
- 任何文字不可被切掉：長路徑、長錯誤訊息用 `queue_card.fit_text` ＋ `queue_card.scaled_measure` 依**父容器**寬度截斷，或用會自動換行且寬度隨視窗更新的 `wraplength`（傳邏輯像素）。固定間距要乘 `_get_widget_scaling()`。視窗改尺寸後重算。
- **背景執行緒不呼叫任何 Tk 方法（包含 `after`）**：結果放佇列，主執行緒輪詢。舊彈窗在背景執行緒呼叫 `self.after`，不可照抄。
- 主執行緒不執行外部程式：`binary_manager.get_engine_status()` 會執行子行程，只能在背景呼叫。
- 畫面只讀取存檔資料夾時用唯讀取值（`settings_manager.get("output_directory")`，空值才呼叫 `get_output_directory()`；比照 `MyMusicView.get_current_folder`）。
- 開啟資料夾用 `utils/shell_actions.open_folder`，不直接 `os.startfile`。
- 持有 `queue_lock` 時不呼叫會取同一把鎖的方法，也不呼叫追蹤器的終止、回呼或存檔。
- 診斷紀錄不得含 cookie 內容或 Proxy 帳密（沿用既有 `get_diagnostic_report` 與 `get_diagnostic_summary`，只放路徑與大小）。
- 新模組匯入時不建立 Tk 物件、型別註記名稱都要匯入、要被測試匯入。

## 1. 修復引擎用的暫停機制（`core/`）

`stop_all_downloads()` 是一次性的關閉程序（之後不能再啟動行程），**不可**拿來做暫停。新增可恢復的暫停：

- `ProcessTracker.begin_maintenance()`：設旗標、終止目前所有追蹤中的行程（設它們的 cancel event；在鎖外終止，作法比照 `shutdown`）。`end_maintenance()` 解除。旗標期間 `spawn` 丟 `ProcessCancelled`。`shutdown` 的行為不變。
- `DownloadManager.pause_for_maintenance() -> int`：在 `queue_lock` 內設暫停旗標，並把每個 `DOWNLOADING` 項目改回 `PENDING`（清掉速率與 ETA、`stage` 設回等待狀態）、同一區塊內 `set()` 它的 cancel event；鎖外呼叫追蹤器終止（含取資訊與解析的行程）、存檔、送通知。回傳改回等待的項目數。
- `DownloadManager.resume_after_maintenance()`：解除追蹤器與管理器旗標；若已 `start()` 且未在關閉中，呼叫 `_process_queue()`。重複呼叫無害。正在關閉（`_stopping`）時不啟動任何東西。
- 暫停期間 `_process_queue()` 不啟動任何 worker（在鎖內檢查），即使呼叫來自 `start()`、加入項目、重試、調整同時下載數或 worker 結束。仍可加入、移除、取消項目。
- 暫停中的舊 worker 收尾後只能做「保留 `.part`／`.ytdl` 的清理」並解除登記；不可把項目寫成完成、失敗或已取消；仍登記中的 id 不可再啟動（既有規則）。`resume` 早於舊 worker 收尾時，由舊 worker 收尾時的 `_process_queue()` 重新啟動。
- `_on_subprocess_progress` 只在項目仍是 `DOWNLOADING` 時寫入（暫停後晚到的進度或錯誤行不可把等待中的項目改成失敗）。
- 暫停期間存檔，項目寫成 `pending`。
- `InfoFetcher`：暫停期間不抓資訊（把項目放回佇列稍後再做，不可忙迴圈，且 `shutdown` 仍能結束）；抓取途中被暫停中斷的項目要在恢復後重抓。

## 2. `workbench_controller.py`

`set_blocked(reason: Optional[str])`。封鎖期間 `submit()` 與 `expand_radio()` 不啟動任何解析，回傳 `"blocked"`（`expand_radio` 照原回傳型別但不動作），`notice` 設為 `reason`。封鎖當下若正在解析：遞增序號、終止解析行程、回到不是 `loading` 的狀態並顯示 `reason`。解除（`None`）後恢復正常且清掉封鎖訊息。`parser_workbench_view.py` 要讓使用者看得到這個訊息。

## 3. `settings_controller.py`（純邏輯，不匯入 tkinter／customtkinter）

建構時注入（都有預設值）：`settings_manager`、`download_manager`、`update_checker`、`workbench_controller`、`bootstrap`（預設 `binary_manager.run_environment_bootstrap`）、`engine_status`（預設 `binary_manager.get_engine_status`）、`build_report`（產生診斷文字的函式）、`writable_check`（預設 `utils.paths.is_dir_writable`）、`run_in_thread`。

背景結果只放進佇列，`poll() -> bool` 在主執行緒套用。`shutdown()` 之後不再啟動新工作、`poll` 回傳 False、不 `join`。

- **偏好**：`set_concurrent(n)` 呼叫 `download_manager.set_max_concurrent`；`set_default_format(key)`（只接受 `core/audio_formats` 的鍵）與 `set_embed_cover(bool)` 寫入設定並存檔。
- **引擎狀態**：`refresh_engine_status()` 背景查詢；查詢中、成功、失敗（固定繁中訊息）三種狀態。同時只跑一個。
- **忙碌判斷**：`busy_summary()` 回傳下載中項目數與是否正在解析（`workbench_controller.phase == "loading"`）。
- **修復**：`start_repair()`。修復中或更新下載／套用中時拒絕。順序：封鎖解析 → `pause_for_maintenance()` → 背景執行 `bootstrap(progress_callback=..., force_update=True, downloads_dir=<目前資料夾>)`。**恢復下載與解除封鎖放在背景工作的 `finally`**（即使畫面不再輪詢、或 `bootstrap` 丟例外也會恢復）；暫停本身丟例外時也要恢復。進度為「步驟 N/3 · 標題：細節」與 0–1 的比例。完成後記下報告供主視窗更新狀態列（一次性取用），並重查引擎狀態。失敗顯示 `report.error_message`；例外顯示固定繁中訊息。
- **更新**：沿用舊彈窗 `_apply_update_info_to_ui` 的全部分支（可更新且為打包版 →「下載並更新」；可更新但原始碼模式 →「開啟發佈頁面」並附說明；`no_asset` 且有 `release_url` →「開啟發佈頁面」；`error`；已是最新）。`check_update()` 防重入。`set_update_info(info)` 供背景檢查結果使用。`primary_update_action(confirm, open_url)`：不可套用時開發佈頁（沒有 `release_url` 用 `update_checker.releases_page_url`）；可套用時先 `confirm(訊息)`，訊息含目標與目前版本、會保留 `bin`／`data`／`logs`／`cookies.txt`／音樂檔，有下載中項目時加上數量與「更新時會先中止下載」；拒絕就什麼都不做。同意後背景 `download_update`（回報進度）→ 失敗顯示 `error` 並可重試；成功後背景 `apply_update` → True 時設一次性的「請結束程式」旗標；False 或例外顯示「無法啟動免安裝更新背景程序，請查看診斷紀錄。」並可重試。更新中重複按不重入。修復中不可套用更新。
- **存檔位置**：`change_folder(path) -> (ok, message)`：空字串不動作；先 `writable_check`，失敗（含丟例外）保留原設定、回傳繁中原因；成功才寫入並存檔。`reset_folder() -> (ok, message)`：同樣先檢查系統下載夾可寫（用 `get_default_downloads_dir`；若本模組匯入它，要在 `tests/conftest.py` 之外用注入參數避免測試指向真實下載夾：以建構參數 `default_folder_provider` 注入，預設值在呼叫當下取得）。已在佇列中的項目 `output_path` 不變。
- **診斷**：`request_report()` 背景組出診斷文字（內容比照舊彈窗 `_copy_logs` 的 `extra`：應用程式版本、更新檢查狀態與 repo、yt-dlp、FFmpeg、Deno、Cookie 設定摘要、存檔位置），結果一次性取用。不可在背景執行緒碰剪貼簿。

## 4. `components/settings_view.py`

`SettingsView(parent, controller, settings_manager, download_manager, on_path_changed=None, on_engine_repaired=None, on_exit_for_update=None, on_update_checked=None, ask_yes_no=None, ask_directory=None, open_url=None, write_clipboard=None)`。後四個沒給時分別用 `messagebox.askyesno`、`filedialog.askdirectory`、`webbrowser.open`、本元件的剪貼簿；**所有確認框、資料夾對話框、開網頁、寫剪貼簿都必須經過這四個注入點**。

整頁用 `CTkScrollableFrame`（捲軸顏色比照 `queue_view.py`），五張卡依序：

1. **下載偏好**：同時下載 1／2／3、預設格式（MP3 320k／M4A／OPUS）、嵌入專輯封面開關。
2. **應用程式更新**：目前版本與模式（免安裝執行檔／Python 原始碼模式）、狀態文字、「檢查應用程式更新」、更新主按鈕（依 controller 狀態改文字與停用）、進度條與進度訊息（只在下載或套用時出現）。
3. **引擎狀態與修復**：yt-dlp、FFmpeg、Deno 三行、「檢查並更新下載引擎」（主要動作 ≥44）、進度條與訊息。忙碌時按下先 `ask_yes_no`，說明「修復期間會暫停所有下載與解析，完成後下載會自動繼續」，拒絕就什麼都不做。
4. **存檔位置**：目前路徑、「變更資料夾」「恢復預設」「開啟資料夾」，結果訊息。成功後呼叫 `on_path_changed(path)`。
5. **Cookie 與診斷**：Cookie 狀態（與狀態列燈號同一來源與同樣文字）、「複製診斷紀錄」「開啟紀錄資料夾」、結果訊息（「已複製診斷紀錄至剪貼簿」或失敗原因）。

其他：`on_show()`（切到本頁時呼叫：重查引擎狀態、重讀偏好與路徑與 Cookie 狀態）；`focus_update_card()` 捲到更新卡；用 `after` 輪詢 `controller.poll()`，`shutdown()`／`destroy()` 取消排程；`get_smoke_targets()` 回傳五張卡（`preferences_card`、`update_card`、`engine_card`、`folder_card`、`diagnostics_card`）與各主要控制項。互斥的狀態不可同時顯示。

## 5. `main_window.py` 與解析頁

- 用 `SettingsView` 取代佔位頁；移除 `HelpDialog` 與佔位頁的匯入。`get_smoke_targets("settings")` 回傳 `settings_view.get_smoke_targets()`；`open_settings_button` 參照移除。
- 更新橫幅「前往更新」→ 切到設定頁並 `focus_update_card()`。背景檢查結果同時交給 `controller.set_update_info`。手動檢查有新版時橫幅再次顯示、沒有新版時收起（既有行為）。
- 修復完成更新狀態列；存檔位置變更時重新整理我的音樂。
- 結束與更新退出兩條路徑都要停掉設定頁、設定控制器與通知輪詢（在 `stop_all_downloads()` 之前）。
- 下載偏好改變後，解析頁的格式選擇與封面開關要反映新值（例如在切回解析頁時由 `parser_workbench_view` 的新方法重讀設定）；解析頁自己的變更也要在設定頁反映。

## 6. `utils/notifications.py`

現在下載背景執行緒經 `show_success`／`show_error` 直接呼叫視窗的 `after()`。改成：`show_*` 在任意執行緒只寫日誌並放進佇列；`NotificationManager.start(window)` 在主執行緒以 `after` 定時（約 250ms）取出並顯示（含 `show_dialog` 的錯誤對話框）；`stop()` 取消排程並丟棄未顯示的通知。`init_notifications(window)` 呼叫 `start`。停用通知時行為同前。通知裡的舊色鍵改用新色鍵；「設定與修復」字樣改為「系統設定」頁。

## 7. `tools/ui_smoke.py`

- 設定頁版面檢查兩種尺寸都做（捲動區內項目以捲動區為界；逐張捲到可見後量測，五張卡都要量到），含長存檔路徑與長錯誤訊息，沿用既有長文字截斷檢查。
- 工具**不可**碰使用者的剪貼簿、不可開網頁或對話框、不可執行引擎或任何外部程式、不可連網：注入假的 `ask_yes_no`、`ask_directory`、`open_url`、`write_clipboard`，`engine_status`／`bootstrap`／`UpdateChecker` 全部換成假物件，`shell_actions` 換成記錄呼叫的假函式。
- 行為檢查：(1) 三個偏好改了之後設定值正確，且解析頁反映新格式與封面；(2) 假更新：有新版（打包版）→ 確認訊息含版本與下載中數量；拒絕時沒有呼叫下載；同意後下載進度可見、`apply_update` 被呼叫一次、退出回呼被呼叫一次；下載失敗顯示原因且可重試；原始碼模式只呼叫 `open_url`；(3) 忙碌時按修復先詢問，拒絕就沒有暫停；同意後呼叫順序為封鎖與暫停先於 bootstrap、完成後恢復；(4) 換到不可寫資料夾：設定不變、顯示原因；可寫資料夾：設定更新、`on_path_changed` 被呼叫；(5) 複製診斷：假剪貼簿收到文字且含「Cookie」；開紀錄資料夾呼叫假 `open_folder`；(6) 假引擎查詢延遲 3 秒期間每 100ms 的 `after` 計時器間隔不超過 500ms；(7) 橫幅「前往更新」切到設定頁。
- 把舊的設定佔位頁檢查（含開啟舊彈窗）換成上述內容。`_start_watchdog` 上限改為 360 秒。
- 佇列相關的既有隔離（`start`、`_process_queue` 被換掉）不可影響上面 (3) 的呼叫順序斷言：用記錄呼叫的方式驗證。

## 8. 測試（離線、不建立 Tk 視窗、不啟動外部程式、不連網）

- `test_maintenance_pause.py`（資料與下載夾用既有 fixture 指到暫存位置；yt-dlp 呼叫一律假函式）：暫停讓下載中項目回到 `pending` 且存檔如此；假下載中的 worker 收尾後狀態仍是 `pending`、不是完成／失敗／取消，`.part` 保留；暫停期間 `start`、加入、重試、調整同時下載數都不啟動 worker；恢復後重新啟動且同一 id 不會同時有兩個 worker；`resume` 早於舊 worker 收尾也成立；成功回報與暫停交錯時不標完成；晚到的錯誤進度不改狀態；`begin_maintenance` 期間 `spawn` 丟例外、`end` 後可用、`shutdown` 後 `end_maintenance` 不會讓 `spawn` 復活；關閉中 `resume` 不啟動；取資訊在暫停期間不執行、恢復後執行。競態用事件控制並設逾時，要能證明阻塞點在目標階段。注意：呼叫 `stop_all_downloads()` 或 `shutdown()` 會關閉共用追蹤器，停止後的情境另開測試函式（或換掉追蹤器物件）。
- `test_settings_controller.py`：全部用假物件。修復的呼叫順序、`bootstrap` 丟例外與回傳失敗時仍恢復、重入拒絕；更新各分支、確認訊息內容、拒絕、下載失敗、套用 True/False/例外、退出旗標只給一次、修復與更新互斥；換資料夾可寫與不可寫、丟例外、已入列項目路徑不變（用假佇列）；偏好寫入與非法格式鍵；診斷內容含必要欄位且不含假 cookie 內容（假 cookie 檔在 `tmp_path` 產生，同時斷言它的路徑有出現在摘要裡）；`shutdown`。
- `test_notifications.py`：從背景執行緒呼叫 `show_success`／`show_error` 時沒有任何視窗方法被呼叫（假視窗的 `after` 在非主執行緒呼叫就記錄失敗）；主執行緒輪詢時才顯示；`stop` 後不再排程。
- `test_workbench_controller.py` 補封鎖行為。

## 不要做

- 不刪舊檔、不改 `build.py`、`theme.py`、`utils/error_translations.py`、`README.md`。
- 不改自我更新腳本與 `update_checker.py`。
- 不新增相依套件。

## 驗收條件

- [ ] 舊彈窗功能逐項可用：手動檢查更新、下載中更新確認、更新進度與失敗訊息、原始碼模式開發佈頁、三階段引擎修復、換／重設資料夾並同步、複製診斷（含 Cookie 摘要）、開紀錄資料夾。
- [ ] 修復引擎前有下載或解析會先詢問；同意後全部停止，完成或失敗後下載自動繼續。
- [ ] 不可寫的資料夾不會取代原設定。
- [ ] 背景執行緒不呼叫 Tk。
- [ ] `python tools/ui_smoke.py` 結束碼 0；既有測試全部通過。

## 先前里程碑的教訓

1. `queue_lock` 不可重入。取消檢查與狀態寫入要在同一個鎖區塊。
2. 競態測試要證明阻塞點是目標階段；執行緒啟動順序用事件確認，所有等待有逾時。
3. 版面工具要擋住所有會啟動背景工作或外部程式的入口。
4. 版面假資料要含超長字串；尺寸不變時新建的元件也要量。
5. `CTkLabel.bind`／事件在內層元件；`winfo_ismapped()` 不可用來判斷是否排版。
6. 提示訊息要放在動作完成後仍看得到的地方。
7. 修改的檔案結尾剛好一個換行；不要改換行格式。
