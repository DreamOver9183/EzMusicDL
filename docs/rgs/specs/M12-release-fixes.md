# M12：正式版發佈前修正

試跑發佈流程時找到四個問題。本次由 Claude 實作、唯讀 Claude 子代理審查（使用者於 2026-11-30 同意，僅限本次）。

## 要做的事

### 1. 代理帳密不得寫進紀錄與診斷紀錄
重現：環境變數代理網址為 `http://alice:<密碼>/x@127.0.0.1:9`、`…<密碼>#x@…`、`…<密碼>@127.0.0.1:abc` 時，
`binary_manager.fetch_latest_ytdlp_tag()` 把完整密碼寫進紀錄。

- 第一層（呼叫點）：`binary_manager.py` 的網路相關紀錄比照 `update_checker.py`：用安全的例外文字，只記堆疊位置，不用 `exc_info`。
- 第二層（寫出前）：所有紀錄 handler 的最終字串（含 traceback 與 `Exception: %(exc_info)s`）都經過清除：
  目前設定的代理（環境變數、系統代理、`settings.json` 的 `proxy_url`）中的帳密字串逐一刪除，格式正常的網址帳密換成 `***`。
- `get_diagnostic_report()` 的輸出同樣經過第二層（涵蓋舊紀錄與 `updater.log`）。
- 第二層不可套用「多一個 `@` 就整段省略」：`https://www.youtube.com/@name` 這類正常紀錄要完整保留。
- 清除過程不可丟出例外；無法處理時整筆省略，不可退回原文。
- 共用程式放 `utils/redaction.py`（不匯入 Tk）；`update_checker.redact_credentials` 保持可匯入、行為不變。

### 2. `release.ps1`
- 以 UTF-8（無 BOM）讀寫，非 ASCII 內容與換行原樣保留；版本字串在每個檔案必須剛好出現一次。
- 任何 git 指令失敗就停止；不在失敗後繼續建立 tag 或推送。
- 動手前檢查：目前在 `main`、已追蹤檔案沒有未提交變更、`HEAD` 與 `origin/main` 相同、本機與遠端都沒有同名 tag。
- `main` 與 tag 用 `git push --atomic` 一起推送。
- 腳本保持純 ASCII。

### 3. 打包附上 `LICENSE`
`write_portable_helpers` 把 repo 根目錄的 `LICENSE` 放進套件根目錄（`LICENSE.txt`）；缺檔時打包失敗，不可靜默略過。

### 4. CI 建立草稿 Release
`build.yml` 的發佈步驟改為 `draft: true`，移除 `generate_release_notes`（發佈說明由人工填入）。

## 可修改的檔案

- `src/ytdlp_gui/utils/redaction.py`
- `src/ytdlp_gui/utils/logger.py`
- `src/ytdlp_gui/core/update_checker.py`
- `src/ytdlp_gui/core/binary_manager.py`
- `src/ytdlp_gui/core/ytdlp_wrapper.py`
- `src/ytdlp_gui/core/settings_manager.py`
- `build.py`
- `release.ps1`
- `.github/workflows/build.yml`
- `tests/test_redaction.py`
- `tests/test_release_script.py`
- `tests/test_build.py`
- `tests/test_logger_privacy.py`
- `tests/conftest.py`
- `CLAUDE.md`
- `README.md`

## 驗收
- 離線測試全過；`compileall` 通過。
- 假密碼在測試執行時產生；用真正的 `requests` 觸發上述三種寫法，所有紀錄檔與診斷紀錄都不含密碼，且斷言該分支確實有寫出紀錄。
- `release.ps1` 在暫存目錄的假 repo（remote 是本機 bare repo）實際執行：成功案例、各前置檢查、git 失敗即停、中文與換行保留。測試不得碰到本專案 repo 或任何遠端。
- 把各缺陷放回去要有測試失敗。
- repo 以外的複本打包：zip 含 `LICENSE.txt`，仍不含引擎、使用者資料與 cookie。

## 不做
發佈、建立或推送任何 tag、修改公開 Release、版本號變更。M11c 的已知限制（代理密碼為數字緊接 `/`、`?`、`#` 時，
連線錯誤只回顯帳號與數字）不在本次範圍。

> 範圍追加：獨立審查發現 yt-dlp 輸出「先截斷、後遮蔽」，因此加入 `ytdlp_wrapper.py`。

> 交付差異：依審查加嚴。代理值可能讓 URL 解析器把帳密當成位址時，網路例外文字整段省略；yt-dlp 輸出改為先遮蔽再截斷；M11c 的已知限制在值含 `@` 時一併解決。見 `docs/rgs/reviews/M12.md`。
