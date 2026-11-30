# M11b：清理舊元件、打包腳本、文案與原始碼規則

| 項目 | 內容 |
| :-- | :-- |
| 對應需求 | R-13、R-4 |
| 相依 | M11a（已在 `main`） |
| 分支 | `rgs/m11b` |

## 可修改的檔案（每行一個）

- `build.py`
- `pyproject.toml`
- `README.md`
- `tools/ui_smoke.py`
- `src/ytdlp_gui/gui/theme.py`
- `src/ytdlp_gui/gui/main_window.py`
- `src/ytdlp_gui/gui/components/settings_view.py`
- `src/ytdlp_gui/core/binary_manager.py`
- `src/ytdlp_gui/core/download_manager.py`
- `src/ytdlp_gui/core/ytdlp_wrapper.py`
- `src/ytdlp_gui/utils/error_translations.py`
- `src/ytdlp_gui/gui/components/help_dialog.py`
- `src/ytdlp_gui/gui/components/music_search_view.py`
- `src/ytdlp_gui/gui/components/download_options.py`
- `src/ytdlp_gui/gui/components/download_queue.py`
- `src/ytdlp_gui/gui/components/progress_display.py`
- `src/ytdlp_gui/gui/components/simple_url_input.py`
- `src/ytdlp_gui/gui/components/video_preview.py`
- `src/ytdlp_gui/gui/components/placeholder_views.py`
- `src/ytdlp_gui/core/format_detector.py`
- `tests/test_theme.py`
- `tests/test_error_translations.py`
- `tests/test_shell_models.py`
- `tests/test_source_rules.py`
- `tests/test_imports.py`
- `tests/test_build.py`

你不能執行程式：寫任何名稱或簽章前先在原始碼中找到它。**不要執行 `build.py`**。

## 1. 刪除舊元件

刪除上列 9 個舊檔（`help_dialog`、`music_search_view`、`download_options`、`download_queue`（元件檔）、`progress_display`、`simple_url_input`、`video_preview`、`placeholder_views`、`core/format_detector`）。刪除前用搜尋確認沒有其他程式匯入它們；有的話停下來在回覆說明。若你的工具無法刪除檔案，在回覆中明確列出，由驗收者刪除。注意：`download_queue` 也是屬性名與佇列檔名，不要改到那些。

`theme.py` 移除舊色鍵別名 `_LEGACY_COLOR_ALIASES`；先搜尋整個 `src`、`tools`、`main.py` 確認沒有任何地方還用 `accent`、`accent_hover`、`accent_subtle`、`accent_border`、`bg_control`、`bg_surface_subtle`、`danger` 作色鍵（含以變數傳入色鍵的寫法與 `icons.py`）。`tests/test_theme.py` 把「別名存在」的檢查改成「別名不存在、且原始碼沒有使用它們」；對比與配對檢查不放寬。

`main_window.py`：`_open_help_dialog`／`_open_help_for_update` 這類名稱改成描述實際行為的名稱（例如 `_open_update_settings`），沒有用到的移除。檔頭與類別說明不再寫只做 MP3。

## 2. 文案

所有使用者看得到的「設定與修復」「協助與修復」「右上角」指引改成實際位置：「系統設定」頁的按鈕（檢查並更新下載引擎、複製診斷紀錄、變更資料夾、檢查應用程式更新——按鈕文字以 `settings_view.py` 為準）。`error_translations.py` 中只講 MP3 的描述改成涵蓋三種格式（例如「轉換音訊格式」）；錯誤代碼、分類與比對規則**不可改**，只改顯示文字。`binary_manager.py`、`download_manager.py`、`ytdlp_wrapper.py`、`settings_view.py` 只改註解與 docstring 中過時的「Help dialog」「HelpDialog」「Pure MP3」描述，**不改任何程式行為**。

`pyproject.toml`：`description` 改成支援 MP3、M4A、OPUS。`README.md`：確認沒有過時敘述（不要改測試數量，驗收者會更新）。

## 3. `build.py`

- 把 hiddenimports 清單抽成函式 `get_hidden_imports() -> list`。清單中的 `ytdlp_gui` 模組要與 `src/ytdlp_gui` 底下實際存在的模組**完全一致**（不多不少，含套件本身的子模組；`__init__` 套件名稱依實際需要列出）。
- `clean_build(build_dir=BUILD_DIR, dist_dir=DIST_DIR, version=APP_VERSION, spec_path=Path(f"{APP_NAME}.spec"))`：只刪 `build_dir`、`dist_dir/EasyMusicDL/`、`dist_dir/EasyMusicDL-v<version>-win64-portable.zip` 與其 `.sha256`、以及 `spec_path`。`dist_dir` 內其他任何檔案與資料夾都要保留（包括 `EasyMusicDL.rar` 與其他版本的 zip）；不再刪根目錄其他 `*.spec`。要刪的資料夾本身若是符號連結或 junction（reparse point），不可遞迴刪進去：停止並回報清楚的錯誤。
- `create_portable_zip` 排除任何檔名符合 `*cookies*.txt`（不分大小寫）的檔案，不只 `cookies.txt`；原有的 `data`、`logs`、`.update_backup`、`bin` 引擎排除不變。
- `write_portable_helpers` 產生的使用說明改成目前的實際操作（網址解析頁、格式 MP3 320k／M4A／OPUS、下載佇列、我的音樂、系統設定頁），不提不存在的按鈕。繁體中文、零 Emoji。

## 4. 原始碼規則與匯入測試

`tests/test_source_rules.py`（讀檔掃描，不匯入 GUI）。掃描 `src/**/*.py`、`main.py`、`build.py`、`README.md`、`pyproject.toml`、`tools/**/*.py`：
- (a) 沒有 U+1F000–U+1FAFF、U+2600–U+27BF 字元；
- (b) 沒有「設定與修復」「協助與修復」「純 MP3」「下載 MP3」「已存成 MP3」「轉換 MP3」；
- (c) 對 `src`、`main.py`、`build.py`：沒有舊模組的匯入路徑或 hiddenimport。比對 `components.<舊名>`、`from . ... import <舊名>`／相對匯入形式、與 `format_detector`；**不可**用單字 `download_queue` 比對（它也是屬性與佇列檔名）；
- (d) 沒有 `theme_mode` 與主題切換元件（`set_appearance_mode` 只允許固定的 `"dark"`）。
每條規則要有「放入違規字串時會抓到」的自我驗證（對記憶體中的假內容呼叫同一個比對函式，不寫檔到 repo）。掃描清單要斷言非空且包含幾個已知檔案，避免空過。

`tests/test_imports.py`：用 `pkgutil.walk_packages` 匯入 `ytdlp_gui` 下全部模組，斷言模組數量合理且包含已知模組，且匯入不建立 Tk 根視窗。

`tests/test_build.py`（**所有檔案操作只在 `tmp_path`**）：
- hidden imports 與 `walk_packages` 結果一致（缺少與多餘都列出）；
- `clean_build` 在假的 `dist`（含 `EasyMusicDL.rar`、其他版本 zip、其他資料夾、本版本 zip／sha256、`EasyMusicDL/` 子目錄、其他 `.spec`）上只刪指定項目。呼叫時**四個參數全部明確傳 `tmp_path` 下的路徑**，並在呼叫前斷言每個路徑都在 `tmp_path` 內；
- 目標資料夾是 junction 時不刪除連結目的地的檔案（Windows 上用 `_winapi.CreateJunction` 或 `mklink /J` 以外的方式建立；建不起來要 `fail` 而不是 `skip`）；
- zip 不含假的 `cookies.txt`、`my_cookies.txt`、`YouTube-Cookies.TXT`、`data/`、`logs/`、`bin` 引擎，但含一般檔案（先斷言一般檔案在 zip 內，避免空過）。
匯入 `build` 模組時它會讀版本號（相對路徑）；測試要能在 `app_root` fixture 改變工作目錄後仍正確匯入（用絕對路徑載入模組）。

## 5. `tools/ui_smoke.py`

- 新增參數 `--scale {1.0,1.25,1.5}`（選填）：用 CustomTkinter 的 `set_widget_scaling`／`set_window_scaling` 模擬該顯示縮放（倍率 = 目標 ÷ `ScalingTracker.get_window_dpi_scaling(app.root)`），套用後重跑應用程式的起始幾何夾限。輸出開頭明確標示「模擬縮放，未更改系統設定」與系統實際縮放。**不可更改任何系統設定**。
- 兩個量測尺寸改為：大尺寸 = 應用程式依工作區夾限後的起始尺寸（`window_geometry` 的結果），小尺寸 = 夾限後的最小尺寸；不帶 `--scale` 且工作區夠大時仍是 1200×760 與 1020×660。截圖檔名沿用實際尺寸。字級與高度檢查維持以邏輯像素比較。
- 其他隔離與阻擋（對話框、瀏覽器、剪貼簿讀寫、子行程、網路）不可放寬。

## 不要做

- 不改下載、更新、佇列等行為；不改 `update_checker.py`、`release.ps1`、版本號。
- 不新增相依套件。不執行打包。

## 驗收條件

- [ ] 舊模組零引用；`python -I -m compileall -q src main.py build.py` 與全模組匯入通過。
- [ ] `clean_build()` 保留 `dist/` 內其他檔案（暫存目錄測試）。
- [ ] zip 不含引擎、`data/`、`logs/`、任何 cookie 檔。
- [ ] 原始碼規則測試通過且能抓到違規。
- [ ] `python tools/ui_smoke.py` 與三種 `--scale` 結束碼 0。

## 先前里程碑的教訓

1. 刪除檔案的程式與測試，所有路徑都在暫存目錄內並在執行前斷言；不可用會跟進 junction 的遞迴方式。
2. 替換函式的測試要斷言替身被呼叫；掃描類測試要斷言掃描清單非空。
3. 版面工具直接用實際名稱，不用 `hasattr` 包住。
4. 修改的檔案結尾剛好一個換行，不要多空行；不要改換行格式。
