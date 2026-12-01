# EasyMusicDL 知識庫

> Claude、Gemini 與 sub-agent 共用的專案規範。每段工作完成後只補「新的架構決策、新慣例、踩到的坑」，不要寫進度或流水帳。不要寫本機絕對路徑或 commit hash。

## 文件指引

| 想知道 | 看哪裡 |
| :-- | :-- |
| 改版計畫（設計規格、各階段驗收） | `docs/YT_STUDIO_DARK_REDESIGN_PLAN.md` |
| 需求與設計、進度 | `docs/rgs/requirements.md`、`docs/rgs/design.md` |
| 介面設計契約 | `.interface-design/system.md` |
| 怎麼建置與測試 | 本檔「常用指令」 |

## 環境

| 項目 | 值 |
| :-- | :-- |
| 語言／框架 | Python（`pyproject.toml` 要求 3.9 以上，CI 用 3.12）、CustomTkinter、Pillow、requests、packaging |
| 目標平台 | Windows 10／11 免安裝版 |
| 建置工具 | PyInstaller `--onedir`，由 `build.py` 驅動 |
| 外部引擎 | `bin/` 下的 yt-dlp、FFmpeg、FFprobe、Deno，執行時下載，不進版控 |

## 架構規範

- `src/ytdlp_gui/core/` 放下載、設定、更新等邏輯；`gui/` 放畫面；`utils/` 放路徑、日誌、錯誤翻譯、通知。
- `core/` 不新增對 `gui/` 的直接依賴。現況是 `download_manager.py` 透過 `utils/notifications.py` 間接依賴 GUI。
- 所有可寫路徑都經由 `utils/paths.py`。免安裝版的根目錄是執行檔所在資料夾；從原始碼執行時是 repo 根目錄。
- 色票放 `gui/theme.py`，圖示放 `gui/icons.py`，錯誤分類與說明放 `utils/error_translations.py`。
- 介面只有單一深色，不提供淺色模式。`COLORS` 的值是單一色碼字串；文字顏色與底色的組合只能用 `TEXT_PAIRS` 列出的配對，新增配對要同時過對比測試。品牌色與 `status_danger` 不當文字色（錯誤文字用 `danger_text`）。舊色鍵別名只供舊畫面使用。
- `theme.py` 匯入時不建立任何 Tk 物件；等寬字型用 `mono_font()`。
- 背景事件到畫面只經過 `gui/ui_event_bridge.py`：任意執行緒只放進佇列，主執行緒定時取出（每秒最多 4 次）。背景執行緒不呼叫任何 Tk 方法。
- 主視窗五頁用 `show_page(key)` 切換；每頁在 `get_smoke_targets` 列出應顯示的具名元件，主要動作按鈕設 `is_primary_action`。尚未改版的畫面設 `is_legacy_view`。
- 視窗尺寸一律經 `gui/window_geometry.py` 依工作區夾限。
- 畫面的判斷邏輯放在不匯入 Tk 的模組（`workbench_controller.py`、`queue_view_model.py`），元件只負責呈現。佇列卡原地更新，不銷毀重建。
- 畫面只是查看資料時用唯讀取值。`SettingsManager.get_output_directory()` 會建立資料夾、失敗時改寫設定，只在真的要寫入檔案時呼叫。
- 依像素寬度截斷文字一律用 `queue_card.fit_text` 搭配 `queue_card.scaled_measure`；扣除的固定間距要乘 `_get_widget_scaling()`；`CTkLabel(wraplength=...)` 傳邏輯像素。
- 「我的音樂」：`library_model.py` 掃下載資料夾與**一層**子資料夾（播放清單），不遞迴、不跟進連結；「音量標準化」仍只處理第一層。`library_controller.py` 在背景掃描並丟棄過期結果。
- 修復引擎等需要暫停時用 `DownloadManager.pause_for_maintenance()`／`resume_after_maintenance()`（可恢復）；`stop_all_downloads()` 只用於結束程式。暫停靠「同一鎖區塊內改回 `pending` 並設取消事件」，不要在 worker 內另加狀態判斷。
- 「音量標準化」是程式中唯一會改寫使用者既有音樂檔的功能：只在使用者按下並確認後執行，規則見 `docs/rgs/specs/M13-normalize.md`。`core/mp3_gain.py`、`core/opus_gain.py` 是只處理 bytes 的純函式；檔案讀寫與替換只在 `core/volume_normalizer.py`；看不懂的結構一律拒絕。
- 音量刻度與 MP3Gain 相同（89 dB = -18 LUFS）；FFmpeg 量測一律開 `dualmono`。
- 引擎（yt-dlp、FFmpeg、Deno）的狀態只由 `core/engine_service.py` 管理，在背景檢查、安裝與更新；主視窗先出現。能不能解析／下載由 `can_parse`／`can_download` 決定，接在 `DownloadManager.engine_gate`／`parse_gate` 與 `WorkbenchController.engine_ready`，不要另外判斷。主執行緒不執行任何引擎；`get_engine_status()` 會執行 4 個行程，畫面一律用 `EngineService.status_dict()`。
- 替換引擎檔一律在 `process_tracker.tracker.run_when_idle()` 內，與啟動行程互斥。引擎下載一律比對同一個 release 的官方 SHA-256，**比對通過才可以執行或替換**。
- yt-dlp 優先使用資料夾版 `bin/yt-dlp/`（`core/ytdlp_folder.py`），啟動時間不到單一執行檔的一半；`bin/yt-dlp.exe` 保留為後備。目前使用的是哪一個，一律問 `binary_manager.ytdlp_path()`。更新以整個資料夾替換；只刪除 `ytdlp_folder` 列出的資料夾，且不跟進連結。
- 頁面要實作 `set_shown()`：隱藏時只記住資料、不建立清單，顯示後先建立看得到的部分，其餘以 `after` 分批。清單原地更新，沒有變的列不重建。
- 存檔（佇列、設定）在主執行緒交給 `utils/background_writer.py`，不等磁碟；背景執行緒仍同步寫入；結束前由 `stop_all_downloads`／`finish_saving` 同步寫出最終狀態。快照要在存檔鎖內取得，舊狀態不可覆蓋新狀態。
- 垃圾回收只在主執行緒執行（`gui/main_thread_gc.py`）。`requests` 經 `utils/lazy.py` 延後匯入。
- 批次匯入的項目若馬上開始下載，歌名等資訊由下載本身回報（`apply_info`），不另外取資訊；已經有的值不覆蓋。
- 下載紀錄只經 `core/history_manager.py`；資料表只增加可為空的欄位，舊版程式要能繼續讀寫；查詢一律在背景執行緒。移除與清除只刪紀錄，不碰音樂檔。
- 介面加入佇列一律走 `WorkbenchController.request_entries`／`request_batch`（先在背景檢查重複，加入前再以記憶體中的佇列比對一次）；重複規則在 `core/duplicate_check.py`（純函式）。檢查失敗時照常加入。
- 檔名與資料夾名稱凡是來自使用者或網頁文字，一律經 `core/file_names.py`；使用者輸入的文字不放進 yt-dlp 的輸出範本，標籤用 `ytdlp_wrapper.metadata_args()`，改名在 `move_to_output` 階段。歌名建議（`core/title_cleaner.py`）只在使用者按下時套用。
- 刪除使用者的音樂檔只有一條路：`utils/recycle_bin.py` 移到資源回收筒。程式中不可出現永久刪除使用者音樂檔的程式碼；無法確定會進資源回收筒就拒絕。
- `bin/` 以外的 yt-dlp（例如 `PATH` 上的）一律不使用。
- 大量列的表格用 `ttk.Treeview`（不受 CustomTkinter 縮放管理，字型與列高要自己乘縮放）。
- 通知：背景執行緒只呼叫 `show_success`／`show_error`（只放佇列），顯示由 `NotificationManager.start()` 在主執行緒輪詢。
- 設定頁的邏輯在 `gui/settings_controller.py`；確認框、資料夾對話框、開網頁、寫剪貼簿只經過 `SettingsView` 的四個注入點。
- 縮圖一律經 `gui/thumbnail_loader.py`；網址改變時先換回佔位圖。退出順序：事件橋接 → 引擎服務 → 解析控制器 → 縮圖載入器 → 畫面 → 音量標準化 → `stop_all_downloads()`。
- 開啟檔案或資料夾一律經 `utils/shell_actions.py`，不用 `shell=True`。
- 只在視窗取得焦點時讀剪貼簿；使用者按接受或略過時用提示當下記住的網址，**不可重新讀剪貼簿**；只提示 YouTube 連結。
- `DownloadItem.progress` 一律是 0–100 的百分比（包含小於 1 的值）。
- 版本號單一來源是 `src/ytdlp_gui/__init__.py`；`pyproject.toml` 要一致。
- yt-dlp 一律經由 `core/process_tracker.py` 啟動（呼叫當下用 `process_tracker.tracker`，不可 `from ... import tracker`），離開函式前結束仍在執行的行程再解除登記。更新用的 PowerShell 腳本**不可**納入追蹤。
- 關閉視窗與更新退出共用 `stop_all_downloads()`：之後不啟動任何新行程、不送 UI 回呼、不 `join` worker 執行緒。
- 背景下載的狀態轉換（完成、失敗、進度）在同一個 `queue_lock` 區塊內檢查取消並寫入。
- yt-dlp 的輸出目錄一律是任務暫存夾（`core/task_files.py`），成功後由 `move_to_output` 搬到下載資料夾；同名加 ` (2)`，任何情況都不覆蓋或修改使用者原有的檔案。
- 刪除任務暫存夾只透過 `task_files` 的函式。處理下載資料夾內的內容時不可用 `os.walk`、`rglob`、`shutil.rmtree`。
- 佇列項目離開佇列一律經由 `DownloadManager._remove_items`（它負責暫存夾與 `removed` 事件）。
- `DownloadManager` 建構時不下載；介面註冊完監聽後呼叫 `start()`。使用者的新增與重試動作視同已啟動。
- 介面用 `add_listener`（事件在任意執行緒、鎖外送出，需用 `root.after` 轉回主執行緒）與 `get_snapshot()` 取得狀態，不直接改佇列物件。
- 關閉與更新中斷的下載在佇列檔寫成 `pending`，下次啟動續傳；使用者取消或移除的不復活。
- worker 先完成自己的暫存夾清理，並在同一個鎖區塊確認不需再清理後才解除登記；仍登記中的 id 不可再啟動。
- 背景取資訊用固定數量的 daemon 執行緒（`core/info_fetcher.py`），不用 `ThreadPoolExecutor`。
- 音訊格式定義在 `core/audio_formats.py`；網址分類與批次過濾在 `core/input_classifier.py`（純函式）。
- 使用者可見文字一律繁體中文，只保留必要技術名詞，不使用 Emoji。

## 機密規則（不可違反）

- `cookies.txt`（以及任何 `*cookies*.txt`）可能含 YouTube 登入資訊；`data/`、`logs/` 含使用者設定、紀錄與本機路徑。任何 agent 都不得讀取、列印、複製或 commit 這些檔案。
- 診斷紀錄不得輸出 cookie 內容或 Proxy 帳號密碼。
- 網路相關例外寫紀錄前要經遮蔽（`utils/redaction.py` 的 `error_for_log`／`stack_for_log`），不用 `exc_info`，使用者訊息不放例外原文。
- 紀錄寫出前還有第二層：所有 handler 一律用 `RedactingFormatter`（或其子類），診斷紀錄輸出經 `scrub_log_text`。新增代理設定來源時要呼叫 `register_proxy`。截斷含外部輸出的文字前先經 `scrub_log_text`。
- 測試需要的假 cookie 或假帳密在暫存目錄於執行時產生。

## 常用指令

| 目的 | 指令 |
| :-- | :-- |
| 快速檢查 | `python -I -m compileall -q src main.py build.py` |
| 完整驗證 | 快速檢查，加上 `python -m pytest tests -q` |
| `network` 測試 | `python -m pytest tests -q -m network`（需要真實工具或外網的測試才標 `network`；預設不執行） |
| 實際下載測試 | 設 `EZDL_ALLOW_DOWNLOAD=1` 後執行 `tests/test_network_media.py`：會從 YouTube 下載音訊，**執行前要使用者同意**；需要 repo 根目錄的 `bin/` 引擎 |
| 安裝測試工具 | `pip install pytest`（列在 `pyproject.toml` 的 `dev` 相依） |
| 從原始碼啟動 | `python main.py`（會連網檢查引擎，並在 repo 根目錄寫入 `data/`、`logs/`） |
| 版面檢查 | `python tools/ui_smoke.py [--screenshots <資料夾>] [--scale 1.0\|1.25\|1.5]`：需已登入的互動桌面；自行隔離到暫存目錄、不連網。`--scale` 只模擬縮放，不改系統設定。改介面後要跑 |
| 打包版畫面自我檢查 | `EasyMusicDL.exe --ui-selfcheck report.json`：需互動桌面；報告檔必須不存在；結束碼 0 才算通過 |
| 打包 | `python build.py --zip`。清理只刪 `build/`、`dist/EasyMusicDL/`、本版本 zip 與 sha256、`EasyMusicDL.spec`；`dist/EasyMusicDL/` 內若有使用過的資料會一起刪除。驗收打包仍在 repo 以外的複本做 |

## 慣例

- Commit：`type(scope): 摘要`（英文）；內文說明原因。
- 暗黑工作台改版期間（M4 起）：不開 PR。每個里程碑在 `rgs/<task>` worktree 實作，驗收合格後直接 fast-forward 推送到 `main`；只含文件的更新也直接提交到 `main`。合格條件見 `docs/rgs/design.md` 決策 D-11。絕不 force push。
- CI（`.github/workflows/build.yml`）：推送 `main`（只改文件除外）時只跑測試；推送 `v*` tag 時先跑測試，通過才打包並建立**草稿** Release。CI 使用 `requirements-build.txt` 的固定版本，升級要刻意修改並驗證打包；下載產物驗證、填入發佈說明後由人工公開。`release.ps1` 會以當天日期建立 tag 並推送 `main`，未經使用者同意不得執行。
- 刪除或修改公開 Release 須另外取得使用者同意。
- 所有 `gh` 指令帶 `--repo DreamOver9183/EzMusicDL`；執行會呼叫 `gh` 的 `rgs` 腳本時設定環境變數 `GH_REPO=DreamOver9183/EzMusicDL`。不得對 `upstream`（原作者專案）做任何寫入。
- 推送程式變更前，獨立唯讀審查要完成且沒有未解決的 blocker／major。
- 測試：pytest，放在 `tests/`；不得寫入 repo 內的 `data/`、`logs/`，離線測試不得連網或啟動真實下載。
- `tests/conftest.py` 自動套用兩層保護：`app_root` 把程式目錄、下載夾與工作目錄導向暫存位置；離線防護封鎖 socket 與 `ytdlp_wrapper` 的網路呼叫（標 `network` 者除外）。離線防護不封鎖 `subprocess`。
- 新增匯入 `get_default_downloads_dir` 的模組時，要在 `app_root` fixture 補上替換，否則測試會指向使用者真正的下載夾。

## 踩坑紀錄

<!-- 依領域分組；每條寫「現象 → 原因 → 做法」。標「靜態閱讀」者尚未以測試重現。 -->

### 下載佇列

- 下載中停止全部任務會卡死 → `queue_lock` 不可重入，持鎖時又呼叫會取同一把鎖的方法 → 持鎖時只處理資料；回呼、追蹤器呼叫、存檔一律在鎖外。
- 取消後狀態又變回完成或失敗 → 檢查取消與寫入狀態之間沒有持鎖 → 在同一個鎖區塊內檢查並寫入。
- 取消後行程仍在執行 → 只改狀態或只 set event，沒有終止行程樹 → 結束整個行程樹（yt-dlp 會再啟動子行程與 FFmpeg）。
- 測試建立 `DownloadManager` 可能直接開始下載 → 建構時就載入佇列檔並處理待下載項目 → 測試先把資料目錄指到暫存位置並替換 yt-dlp 呼叫。

### 自我更新

- 新版已裝好，重啟失敗後程式整個消失（實測紀錄） → 重啟寫在回滾用的 `try` 裡，而且重啟前已刪除備份 → 重啟獨立處理，失敗不得回滾已裝好的新版。
- 複製到一半失敗時回滾可能把備份搬進殘缺資料夾 → 項目在複製成功後才記錄 → 任何改動前先記錄；用 `[System.IO.Directory]::Move`／`File::Move` 改名（目的地存在會失敗，不會搬進裡面）。
- 回滾誤刪使用者原本的檔案 → 備份搬移那一步就失敗時，原始檔案仍在原位 → **只有備份裡確實有該項目**才刪目的地並搬回。
- 更新腳本一行都沒執行 → 雙引號字串中 `$name:` 被當成磁碟機參照，造成語法錯誤 → 寫 `${name}:`；保留「只解析不執行」的測試。
- 腳本語法錯誤時，預期失敗的測試照樣通過 → 只斷言非零退出與檔案沒變 → 一併斷言日誌中該分支的具體訊息。
- 更新程式沒啟動，主程式卻已退出 → `Popen` 成功不代表腳本在執行 → 握手：腳本寫出 `updater.started` 後主程式才退出。
- 每次更新都在驗證階段回滾（預防） → 繼承 PowerShell 7 的 `PSModulePath` 時 5.1 可能找不到 `Get-FileHash` → 雜湊用 .NET 計算。
- 剛打包、未簽章的 exe 啟動得到 `Access is denied` → 本機的第三方防毒可能阻擋（不一定是 Defender；實測是 PC-cillin 的行為監控，資料夾例外擋不住它，幾分鐘後同一個檔案可啟動） → 更新器重啟失敗時保留新版並請使用者手動開啟；不要用其他方式繞過防護。
- 修了更新器，用舊的打包檔測不出效果 → 更新腳本由執行中的舊版產生 → 驗收時要用修正後的程式重新打包「舊版」。
- 產生的 `.ps1` 含中文路徑與文字 → Windows PowerShell 5.1 需要 BOM 才會以 UTF-8 讀取 → 維持以 `utf-8-sig` 寫檔。

### 版控與測試

- 開 PR 失敗並回報分支沒有 commit，或審查腳本找不到剛開的 PR → 本機有 `upstream` remote，`gh` 未指定 repo 時操作原作者專案 → 依「慣例」指定本專案 repo。

- 新增的 `tests/test_*.py` 沒出現在 `git status`，提交時漏掉 → `.gitignore` 的 `test_*`（原意是忽略測試下載檔）一併忽略測試檔 → 已加 `!tests/**/test_*.py`；新增檔案後確認 git 看得到。
- 用類別屬性保存原始函式後，`is` 比對失敗 → 透過實例讀取類別屬性會變成 bound method → 用 `types.SimpleNamespace` 保存。
- 行程樹測試偶爾讀到空的 PID 檔 → 檔案一建立 `exists()` 就為真，內容可能還沒寫入 → 假腳本寫暫存檔後 `os.replace`，測試輪詢到內容是數字為止。
- 測試失敗後遺留睡眠行程 → 清理只 `kill()` 父行程 → 父行程還活著時用 `kill_process_tree()` 清整棵樹。
- 缺陷回來時整個測試程序卡住 → 在主執行緒呼叫可能死結的方法 → 放在 daemon 執行緒並設 `join` 逾時。
- 測試全過但防護沒被測到 → 另一道防護剛好遮住 → 把缺陷放回程式，確認有測試失敗。
- 「日誌不含機密」的測試可能在程式沒讀到假資料時也通過 → 只做否定斷言 → 同時斷言假檔案確實被偵測到。
- 更新腳本測試會真的搬移、刪除檔案 → 所有路徑須在 `tmp_path` 內並在執行前斷言；`Show-UpdaterPopup` 與 `Invoke-LaunchProcess` 預設覆寫（啟動預設直接丟例外）；假行程的 PID 不可進到真正的 `taskkill`。
- 更新成功的情境找不到佐證檔 → 寫在更新暫存資料夾內，成功後會被腳本刪除 → 佐證檔寫在暫存資料夾之外。
- 把腳本函式複製貼進測試再測 → 測到的是複本 → 從產生器輸出取 `# --- main ---` 之前的內容。
- 實際下載測試全部跳過卻回報成功 → 任務 worktree 沒有 `bin/`（引擎不進版控） → 看 passed／skipped 數量，不看結束碼；在暫存複本放入引擎複本再跑。不要用 junction 指向正式的 `bin/`。
- 安全測試被跳過，缺陷情境從未執行 → 同一測試內兩個任務 id 前 16 碼相同、前提建立失敗就 `skip` → Windows 上前提建不起來要 `fail`；驗收時用 `-rs` 逐一確認 skip 原因。
- 新的刪檔測試在被人讀過之前就執行了 → 把「實作」和「完整驗證」串成同一個背景指令 → 實作完成後先讀測試與刪檔程式，再執行測試。

### 下載輸出與暫存夾

- 下載夾已有同名檔時，舊檔被改寫中繼資料，或舊檔被當成新下載回報成功（實測） → yt-dlp 發現最終檔已存在就跳過下載並對它做後處理 → 輸出到任務暫存夾，完成後自己搬移。
- 清理暫存夾刪掉了 junction 指向的外部檔案 → Python 3.12 的 `os.walk(followlinks=False)` 只擋 symlink、不擋 junction，`rglob` 同樣可能走進去 → 用 `os.scandir` 自己遞迴，**進入之前**先檢查 reparse point 屬性。
- 開著封面時，一般下載錯誤被當成封面錯誤（預防） → yt-dlp 在下載媒體**之前**就轉換縮圖，最後看到的後處理行不代表失敗點 → 以 `ERROR:` 行內容判斷，看到 `[download]` 行就清掉後處理記錄。

- 暫停功能讓下載錯誤被當成取消、清理迴圈空轉 → 在 worker 各處新增狀態判斷，與既有的收尾條件衝突 → 沿用取消事件，worker 流程不改。
- 替換函式的測試斷言恆真 → 被測模組用 `from x import f` 直接持有函式，替換 `x.f` 沒有效果 → 替換被測模組上的名稱，並斷言替身確實被呼叫。
- 發佈的 CI 偶爾失敗 → 測試看到狀態「完成」就斷言 worker 已結束，但 worker 之後才清暫存夾；前一個測試留下的 manager 也會影響下一個 → 等 id 離開 `active_downloads` 再斷言；`conftest` 的 `end_download_managers` 會結束每個測試建立的 manager。
- 測試單獨執行才失敗 → 輪詢到 `FAILED` 就停止，但下載中途會短暫是這個狀態 → 等 id 離開 `active_downloads` 再斷言最終狀態。
- 競態測試通過卻沒測到目標 → 假函式在**第一次**呼叫就阻塞，而同一函式在流程更早處也會呼叫 → 用事件標記流程已走到目標階段才阻塞，並放回缺陷確認失敗。
- 同一測試的後半段什麼都沒發生 → 前半段呼叫 `stop_all_downloads()` 關閉了共用的行程追蹤器 → 停止後的情境另開測試函式。
- 測試可能寫到暫存目錄以外 → 用固定磁碟路徑製造寫入錯誤 → 用假函式丟例外，路徑一律在 `tmp_path`。

### 音量標準化

- 尾端殘留的 2–3 bytes 單獨看無害，調整後卻無法還原、結尾出現雜音（重現） → 新加的 APE 標籤接在後面，和殘片拼成假框 → 尾端有任何 sync 樣式就拒絕（不分 layer，解碼器也會播 Layer I／II），並在回傳前對**完整輸出**重新解析。
- 截斷的最後一框結尾爆音（實測） → 以為解碼器會丟棄不完整的框，實際會播放，並把後面的標籤當成音訊資料 → 最後一框不完整就拒絕。
- 過期的分析重複套用增益（實測 +14 dBFS） → 檔案大小與修改時間不足以判斷檔案沒變：本程式保留修改時間，第二次調整也不改變大小 → 套用時用剛讀到的內容重新檢查。
- 單聲道歌曲調整後大 3 dB → `ebur128` 預設只算一個聲道 → 開 `dualmono`。
- 既有 APE 標籤被切成兩半 → 總長剛好 131 bytes 的 APE 標籤，header `APETAGEX` 的後半被誤認為 ID3v1 的 `TAG` → 判定 ID3v1 前先排除。
- 可逆驗證全過，聲音卻是錯的 → 反向套用只能證明位元組可還原，不能證明解碼結果 → 改寫音訊的功能要用真實解碼器比對 PCM 樣本數與數值。
- 打包版標準化到第 6 首時整個消失，沒有例外、沒有 atexit、結束碼 0（實測） → PC-cillin 的勒索軟體防護終止未簽章程式；`python.exe` 執行同樣的程式碼不會發生 → 改寫使用者檔案的功能要用打包版驗收，並對照防毒的勒索軟體紀錄；**不可**為了避開偵測而改變寫檔方式。
- 本機通過、CI 失敗：檔名過長時本機得到「找不到檔案」，CI 得到 `EINVAL` → CI 映像啟用了 Windows 長路徑 → 依賴作業系統錯誤型別的判斷兩種都要處理，並用替身各測一次。
- 本機測試全過、CI 版的套件卻失敗 → 本機與 CI 的套件版本不同（例如 urllib3 的錯誤文字） → 用 `requirements-build.txt` 建虛擬環境，在乾淨的 clone 跑一次完整測試。
- 缺陷注入「全部被抓到」其實是基準測試本來就失敗 → 工具只看結束碼 → 注入前先斷言基準通過。

### 打包與設定

- `release.ps1` 把 `pyproject.toml` 的中文寫成無法解析的位元組（試跑實測） → Windows PowerShell 5.1 的 `Get-Content`／`Set-Content` 沒指定編碼時用系統字碼頁 → 用 .NET 以嚴格 UTF-8（無 BOM）讀寫；改寫檔案的腳本要在含中文的複本上實際執行過。
- 發佈腳本的 commit 失敗後仍建立 tag 並推送 → `$ErrorActionPreference = 'Stop'` 管不到原生指令的結束碼 → 每個 git 指令檢查 `$LASTEXITCODE`；`main` 與 tag 用 `git push --atomic`。
- 一個模組做了遮蔽，另一個模組啟動時照樣把代理密碼寫進紀錄（重現） → 只在呼叫點遮蔽會漏掉別處 → 寫出前再統一清除已設定的代理帳密。「多一個 `@` 就整段省略」只能用在網路錯誤，套到一般紀錄會吃掉 YouTube 的 `@頻道` 網址。
- 代理密碼同時含 `@` 與 `/`、`?`、`#`、`\` 時，只啟動程式就把密碼後段寫進紀錄（審查發現、重現） → URL 解析器把密碼片段當成主機名稱並轉小寫，完整字串比對、`@` 檢查和區分大小寫的測試全部對不到 → 這類設定視為「無法辨識」：網路例外文字整段省略、啟動摘要不印位址、片段不分大小寫刪除；洩漏斷言要不分大小寫，假密碼要含分隔字元的組合。
- 先截斷再遮蔽時，切點落在密碼中間就比對不到 → 先遮蔽、再截斷。
- 呼叫端把輸出重導（`2>&1`）時，推送成功卻回報失敗 → Windows PowerShell 5.1 在 `ErrorActionPreference = 'Stop'` 下把 git 寫到 stderr 的一般訊息當成錯誤 → 執行原生指令的函式內改用 `Continue`，只看結束碼；腳本要連重導情境一起測。
- `yyyy.MM.dd` 可能得到民國年版本號 → .NET 日期格式跟著系統曆法 → 版本號用 `InvariantCulture`。
- 打包會刪掉 `dist/` 內其他檔案 → 舊版 `clean_build()` 刪除整個 `dist/` → 現在只刪本次產物；新增清理目標時保留這個限制，遇到 junction 或符號連結不跟進。
- 打包 zip 可能收進使用者資料 → 比對資料夾名稱沒轉小寫，`Data/`、`Bin/` 繞過排除；`rglob` 會走進 junction → 比對前轉小寫，走訪時略過連結。
- 打包版會執行放在執行檔旁的 Python 檔（實測） → `setup_paths` 把 `src/` 或執行檔資料夾排到 `sys.path` 最前面，PyInstaller 依 `sys.path` 順序找模組 → 打包版不加任何模組路徑；驗收畫面用 `EasyMusicDL.exe --ui-selfcheck <新的報告檔>`（隔離資料夾、不連網、不啟動行程）。需要操作更多功能時，在複本加入驗收程式另外打包，並比對模組與 CI 版相同。
- 背景執行緒卡住好幾秒，堆疊停在 `tkinter/font.py` 的 `__del__`（實測） → Python 的循環垃圾回收在任何執行緒都可能觸發，銷毀的元件與字型會從背景執行緒呼叫 Tk → 關閉自動回收，改由主執行緒定時回收。
- `root.update()` 不返回，或一次把分批工作全部做完 → 分批的 `after` 在處理事件期間又到期 → 測試分批行為用 `after(…, quit)` 加 `mainloop()`。
- 測試記錄的呼叫次數偶爾少一筆 → 多個行程同時 append 同一個檔，Windows 上會互相覆蓋 → 在單一行程內記錄。
- 存檔偶爾沒寫進最後的狀態（重現） → 目標檔剛好被防毒或其他程式開啟，`os.replace` 被拒絕而且沒有重試 → 用 `utils/atomic_replace.py`。
- `monkeypatch.undo()` 之後的測試程式碼碰到真正的 `data/` 與引擎（重現） → 它會連 fixture 的隔離一起還原 → 用 `monkeypatch.context()`；`test_isolation.py` 會擋下。測試結束後殘留的執行緒也不能啟動引擎（`conftest` 先關閉模組層級的行程追蹤器）。
- 用 shell heredoc 產生含 `\1` 的正規表示式，寫進檔案變成控制字元 → 反斜線被 shell 吃掉 → 產生程式碼的腳本用檔案工具寫。
- 首次啟動時主視窗停頓 → `ProcessTracker` 在鎖內啟動行程，防毒掃描大型引擎檔時 `CreateProcess` 要好幾秒，主執行緒讀 `shutting_down` 也要等鎖 → 這兩個旗標不取鎖；關閉時先設旗標再取鎖。
- 按鈕按下後永遠停用 → 重試後的狀態和之前相同，畫面因「狀態沒變」略過更新 → 重試時先發佈一個中間狀態，並在不忙碌時恢復按鈕。
- 橫幅第一次顯示時文字是空的 → 綁在外框的 `<Configure>` 發生時，內層標籤還沒有寬度 → 綁在要量寬度的那個元件上。
- 打包版無法用 `PostMessage` 點擊驗證 → Tk 依實際游標位置分派滑鼠事件 → 切頁用暫存複本的自動切頁入口另外打包驗證，不移動使用者的滑鼠。
- 啟動打包版做驗收會連網檢查並可能下載引擎 → 啟動流程會查最新版本 → 放入本機引擎複本，並把該行程的代理環境變數指向不存在的位址。
- 改了設定預設值，既有使用者沒有變化 → 第一次啟動就把全部預設值寫進 `settings.json` → 需要改既有行為時要明確處理舊值。

### 介面

- 上傳者的標題可以讓介面停住（重現） → 正規表示式的重複群組含互相重疊的選項，會指數回溯 → 外部文字不用這種寫法，改逐位置比對；測試要放重疊字樣重複數十次的輸入。
- 背景檢查通過後同一首歌仍被加入兩次（重現） → 檢查與加入之間佇列已改變 → 在真正加入的那一刻再檢查一次。
- 測試「字串有第二個結束字元」在拿掉它時照樣通過 → 讀到的是緩衝區後面剛好為 0 的記憶體 → 只檢查實際配置的長度。
- 改色票型別時圖示會跟著壞（預防） → `gui/icons.py` 直接使用 `COLORS` 的值 → `theme.py` 與 `icons.py` 在同一次變更中修改。
- 提示出現後複製的密碼被送去搜尋（預防） → 按下按鈕時才讀剪貼簿 → 提示當下記住網址，之後只用它。
- 切到別頁再回來，元件同時顯示互斥的內容 → 用 `winfo_ismapped()` 判斷是否已排版，頁面隱藏時恆為假 → 用 `winfo_manager()`。
- 縮放視窗後版面沒重算 → `CTkFrame.bind` 綁在內部畫布，`event.widget` 永遠不是該 frame → 不要用事件來源身分過濾。
- 版面檢查通過但卡片文字被切掉 → 只量具名元件的外框 → 對可見的文字元件逐一比對需求尺寸與實際尺寸。
- 過期結果的測試空過 → 假解析器在執行時才讀回傳值，兩次查詢拿到同一份資料 → 假物件在呼叫當下固定各次的回傳值。
- 版面檢查回報按鈕放不下文字，畫面上卻沒截斷 → `CTkButton` 沒設 `width` 時要求寬度是預設 140 → 窄容器內的按鈕設小的 `width`，用 `fill`／`sticky` 撐滿。
- 改尺寸後第一張截圖有未重繪的白區 → 只呼叫一次 `update()` → 持續處理事件約 0.6 秒再量測與擷圖。
- `compileall` 通過但程式一匯入就 `NameError` → 型別註記用到未匯入的名稱，編譯檢查不會發現 → 新模組要有匯入它的測試。
- 工具結束時暫存目錄刪不掉 → 記錄檔 handler 沒關、工作目錄還在裡面 → 清理前關閉 handler 並切回原目錄。
- 125% 縮放下長標題被直接切掉、沒有省略號 → `CTkFont.measure` 回傳未縮放寬度；`tkinter.font.Font(font=描述)` 在完整程式中仍偏小約 5% → 以 Tcl `font measure` 量元件實際使用的字型描述。
- 啟動時狀態列被工作列蓋住 → 只依工作區夾限大小，位置交給 Windows → 連同標題列計算位置並置中；版面檢查比對整個視窗矩形與工作區（元件在視窗內不代表視窗在螢幕內，截圖也會擷到螢幕外的部分）。
- 沒有網路時畫面出現整段英文例外 → 錯誤訊息直接串接例外 → 固定繁中訊息，原因只進紀錄。
- 遮蔽規則測試全過，真實代理錯誤仍把密碼寫進紀錄 → 只用手寫的合法網址測；格式錯誤的代理網址會被例外原樣或部分回顯，`exc_info` 還會寫出例外的 `repr` → 用真正的 `requests` 加假帳密重現；無法保證安全就整段省略。
- 錯誤分支的測試通過但真實情況走另一支 → 假例外型別和函式庫實際丟的不同（`requests` 的 `JSONDecodeError` 也是 `RequestException`） → 用真實物件觸發。
- 版面檢查長期沒抓到文字超出 → 假資料的標題都很短，且只在改過視窗尺寸後量測 → 假資料要含超長標題與路徑，尺寸不變時新建的元件也要量。
- 版面工具點擊沒反應、實際可點 → `CTkLabel.bind` 綁在內層元件，對外層 `event_generate` 不觸發 → 對 `_label`／`_canvas` 送事件。
- 提示訊息使用者看不到 → 寫在同一個動作隨後會收起的區塊 → 放在重新整理後仍存在的位置，只在使用者下一個動作時清除。
- 換資料夾時清單整片空白 → 狀態分支用到畫面端殘留的舊清單 → 依 controller 的狀態判斷。
- 設定頁完全捲不動 → 子類別用 `self.bind("<Configure>", ...)` 蓋掉了 `CTkScrollableFrame` 更新捲動範圍的綁定 → 一律加 `add="+"`，版面檢查要實際捲到底。
- 版面工具會跳真的對話框、開瀏覽器、覆寫剪貼簿 → 假物件設到拼錯的屬性名，賦值不會報錯 → 先 `assert hasattr` 再替換，並在模組層級阻擋對話框、瀏覽器、剪貼簿讀寫、子行程與網路。第一次執行改過的工具前先讀它的注入段。
- 版面工具的檢查空過 → 用 `hasattr` 包住不存在的名稱、比對不存在的狀態名 → 直接用實際名稱，等待迴圈前先斷言前提狀態。
- 版面工具的重試檢查把項目又弄成失敗 → 只把 `DownloadManager.start` 換掉，但重試會直接處理佇列 → 隔離工具要連 `_process_queue` 一起換掉，並斷言沒有任何下載 worker 啟動。
- 中繼資料的片長是無限大或負數時，例外讓背景取資訊執行緒停掉，或顯示 `59:59` → `int(float(inf))` 丟 `OverflowError` → 換算前先確認是大於 0 的有限值。
- 審查指稱父元件銷毀不會清掉子元件的資源（實測不成立） → tkinter 的 `destroy()` 會呼叫每個子元件物件的 `destroy()` → 對審查意見先實測再裁決。
- 靜態掃描全過，畫面上仍有不合法的配色 → 掃描只看 `text_color` 那一行，看不到父容器的底色 → 驗收時在真實視窗走訪帶文字的元件，沿父層找出實際底色再比對 `TEXT_PAIRS`。
- 掃描 `COLORS["鍵"]` 的測試誤報不存在的色鍵 → regex 也比對到 `_VARIANT_COLORS["鍵"]` 的尾段 → 掃描識別字的 regex 前面加 `(?<![A-Za-z0-9_])`。
