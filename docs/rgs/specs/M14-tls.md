# M14：恢復 HTTPS 憑證驗證

- 移除 5 處關閉驗證的參數；憑證來源只由 `ytdlp_wrapper._tls_args()` 決定。`tests/test_source_rules.py` 禁止任何關閉驗證的寫法。
- 先用 yt-dlp 內附憑證；只有憑證被拒（不是其他 SSL 錯誤）才改用 Windows 憑證重試一次。
  以 Windows 憑證成功後，本次執行期間直接使用；失敗、取消或其他錯誤不記住。每次呼叫開始時就固定憑證來源，不受其他執行緒影響。
- 憑證被拒時不再換瀏覽器 Cookie 重試。`Confirm you are on the latest version` 是每個 yt-dlp 錯誤都有的結尾，不再當成需要登入。
- 重試前的失敗不回報給下載管理員，畫面不會閃過「失敗」。取消的工作不重試。
- 不提供略過驗證的選項。

## 查證（2026-12-01，這台電腦）

- 連到 github.com：內附憑證與 Windows 憑證都成功。
- 本機自簽憑證伺服器：兩種憑證都拒絕，伺服器收不到任何請求；加回略過驗證的參數就收得到。
- FFmpeg（BtbN 2026-11-24，schannel）預設就會驗證，`-tls_verify 0` 才不驗證。對非 TLS 來源加 `-tls_verify 1` 會出錯，所以不加參數。

## 已知限制

- 備用來源 gyan.dev 的 FFmpeg 正式版若預設不驗證，yt-dlp 把工作交給 FFmpeg 連線時（例如加密的 HLS）就沒有驗證；一般音訊由 yt-dlp 自己下載。
- 使用者電腦上的 yt-dlp 設定檔仍可能加入略過驗證的參數（程式沒有帶 `--ignore-config`，既有行為）。
