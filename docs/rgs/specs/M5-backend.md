# M5：後端：輸入、格式與檔案

> 交付後更正（以 `docs/rgs/reviews/M5.md` 為準）：封面失敗判定改為依序看 `ERROR:` 行內容；只有 `[EmbedThumbnail]` 送 `embedding_cover` 階段，`[ThumbnailsConvertor]` 發生在下載之前。

| 項目 | 內容 |
| :-- | :-- |
| 對應需求 | R-5、R-6 |
| 相依 | M2（已在 `main`） |
| 分支 | `rgs/m5` |

## 目標

後端能分辨輸入類型、展開播放清單、過濾批次網址，能下載 MP3 320k／M4A／OPUS（可嵌入封面），下載中間檔放在任務專屬暫存夾，**任何情況都不覆蓋、不修改下載資料夾裡原有的檔案**。本里程碑**不改任何畫面**（`gui/` 不可修改），現有畫面要照常可用。

## 可修改的檔案

- `src/ytdlp_gui/core/input_classifier.py`（新檔）
- `src/ytdlp_gui/core/audio_formats.py`（新檔）
- `src/ytdlp_gui/core/task_files.py`（新檔）
- `src/ytdlp_gui/core/ytdlp_wrapper.py`
- `src/ytdlp_gui/core/download_manager.py`
- `tests/conftest.py`
- `tests/test_input_classifier.py`（新檔）
- `tests/test_playlist.py`（新檔）
- `tests/test_download_formats.py`（新檔）
- `tests/test_task_files.py`（新檔）
- `tests/test_download_cancel.py`（**只可**調整假下載函式讓它符合新流程；不可刪除或放寬任何既有斷言）
- `tests/test_isolation.py`（只可增加對新網路函式的封鎖驗證）
- `tests/test_network_media.py`（新檔）
- `tests/network_samples.json`（新檔）

## 已實測的 yt-dlp 行為（Claude 用 `bin/` 的 yt-dlp 2026.11.23 實測，直接採用）

1. 三種格式加 `--embed-thumbnail --convert-thumbnails jpg` 都成功嵌入封面（含 OPUS），ffprobe 看到 `disposition.attached_pic=1` 的串流。
2. M4A、OPUS 的音軌 MD5 與原始音軌相同（沒有重新編碼）。
3. `--print-to-file after_move:filepath <檔>` 寫出 UTF-8（無 BOM）、以 CRLF 結尾的最終路徑。
4. **目的資料夾已有同名最終檔時**，yt-dlp 會當成「已下載」，直接拿那個既有檔案做後處理（可能改寫它的中繼資料／封面，或把舊檔當成新下載回報成功）。所以 yt-dlp 的輸出目錄**必須**是任務暫存夾，不可是下載資料夾。
5. 封面相關的主控台行：`[ThumbnailsConvertor] Converting thumbnail ...`、`[EmbedThumbnail] ffmpeg: Adding thumbnail to ...` 或 `[EmbedThumbnail] mutagen: Adding thumbnail to ...`。縮圖下載失敗在 yt-dlp 可能只是警告（結束碼 0 但沒有封面）。

## 設計

### 1. `input_classifier.py`（純函式，不做任何 I/O、不連網）

`classify_youtube_input(text) -> ClassifiedInput`（dataclass）：欄位 `kind`、`url`、`query`、`video_id`、`list_id`、`single_url`。

- 先去頭尾空白。空字串 → `kind="empty"`。
- 缺協定的 YouTube 網域要補 `https://`：`youtube.com`、`www.youtube.com`、`m.youtube.com`、`music.youtube.com`、`youtu.be`（後面是 `/` 才算，大小寫不分）。`youtube.com.evil.example`、`notyoutube.com` 不算 YouTube。
- 「網址」＝以 `http://` 或 `https://` 開頭且不含空白。其他 → `keyword`（`query` 為原字串）。
- YouTube 網域判斷用 `urllib.parse` 取 hostname 做**完整比對**（上列五個），不可用子字串。
- 「影片 ID」只在 YouTube 網域上認定，必須是 11 個 `[A-Za-z0-9_-]` 字元：`/watch?v=`、`youtu.be/<id>`、`/shorts/<id>`、`/live/<id>`、`/embed/<id>`。`/embed/videoseries` 的 `videoseries` **不是**影片 ID（它剛好 11 字元）。
- 依序判定：非網址 → `keyword`；YouTube 網址有影片 ID 且 `list` 以 `RD` 開頭 → `radio_url`；其他帶非空 `list=` 的 YouTube 網址 → `playlist_url`（含 `watch?v=…&list=PL…`、`playlist?list=RD…`）；其餘網址（含非 YouTube 網址）→ `single_url`。
- `url` 是正規化後（補過協定）的原網址。`radio_url` 時 `single_url` 欄位為 `https://www.youtube.com/watch?v=<id>`（介面預設當單曲用它；「展開播放清單」用 `url`）。

`filter_batch_input(text, limit=50) -> BatchFilterResult`（dataclass）：`urls`（list）、`duplicate_count`、`not_url_count`、`non_youtube_count`、`playlist_only_count`、`no_video_count`、`over_limit_count`；另提供屬性 `invalid_count`（`not_url + non_youtube + playlist_only + no_video`）。

- 逐行處理（支援 `\r\n`），去頭尾空白，空行忽略且不計數。缺協定的 YouTube 網域同樣補上。
- 非網址（含一行中有空白）→ `not_url_count`。非 YouTube 網域 → `non_youtube_count`。
- 有影片 ID（含帶 `list=` 者，包括混音電台）→ 當單曲，輸出一律是正規化的 `https://www.youtube.com/watch?v=<id>`。
- YouTube 網址沒有影片 ID：帶 `list=` → `playlist_only_count`；其他（頻道、`@handle`、首頁、搜尋頁）→ `no_video_count`。**這些絕不可入列**（下載會抓整批）。
- 以影片 ID 去重，重複者計入 `duplicate_count`。超過 `limit` 筆的**不重複有效**網址不放進 `urls`，計入 `over_limit_count`。

### 2. `audio_formats.py`

定義 frozen dataclass `AudioFormat(key, label, ext, format_spec, extract_args, stored_quality)`，`AUDIO_FORMATS` 依序為 `mp3_320`、`m4a`、`opus`，`DEFAULT_AUDIO_FORMAT = "mp3_320"`，`get_audio_format(key)`（未知或空值回傳預設格式）。`COVER_ARGS = ("--embed-thumbnail", "--convert-thumbnails", "jpg")`。

| key | label | ext | `-f` | 其他參數 | stored_quality |
| :-- | :-- | :-- | :-- | :-- | :-- |
| mp3_320 | `MP3 320k` | mp3 | `bestaudio/best` | `--extract-audio --audio-format mp3 --audio-quality 320K` | `320K` |
| m4a | `M4A` | m4a | `bestaudio[ext=m4a]/bestaudio[acodec^=mp4a]/bestaudio/best` | `--extract-audio --audio-format m4a --audio-quality 0` | `0` |
| opus | `OPUS` | opus | `bestaudio[acodec=opus]/bestaudio/best` | `--extract-audio --audio-format opus` | 空字串 |

M4A／OPUS 的標籤不可寫位元率。

### 3. `task_files.py`（任務暫存夾與最終搬移；只做本機檔案操作）

- `task_dir_for(output_dir, task_id) -> Optional[Path]`：回傳 `<output_dir>/.ezdl-<token>`；`token` 是 `task_id` 去掉 `-` 後的前 16 字元。`task_id` 若去掉 `-` 後不是至少 16 個十六進位字元，或 `output_dir` 為空字串，回傳 `None`（佇列檔可能損毀或被改過，絕不可因此組出奇怪的路徑）。名稱刻意短，避免超過 Windows 路徑長度上限。
- `create_task_dir(output_dir, task_id) -> Path`：建立（含下載資料夾），Windows 上用 `SetFileAttributesW` 設隱藏屬性（失敗忽略）。`None` 時丟 `ValueError`。
- `remove_task_dir(output_dir, task_id)`：整個刪除該任務暫存夾。
- `clean_task_dir_keep_partial(output_dir, task_id)`：遞迴刪除夾內**副檔名不是 `.part`／`.ytdl`** 的檔案（比對不分大小寫；`.part-Frag3` 這類 yt-dlp 分段檔名稱含 `.part` 也要保留），並移除因此變空的子資料夾；整個夾變空時可一併移除。
- 兩個刪除函式的安全規則：目標必須是 `task_dir_for` 算出的路徑；若目標本身是 symlink 或 junction（reparse point）不可跟進去刪；夾內遇到 symlink／junction 只移除連結本身，不刪連結指向的內容。任何 `OSError` 只記 log，不往外丟。**絕不依檔名猜測刪除下載資料夾裡的任何其他檔案，也不掃描刪除其他 `.ezdl-*` 夾**（另一份免安裝程式可能共用同一下載夾）。
- `move_to_output(source: Path, output_dir: Path) -> Path`：把完成檔搬到下載資料夾。目的檔名已存在時改用 `名稱 (2).副檔名`、`名稱 (3).副檔名`…（上限 999，超過丟 `OSError`）。**任何情況都不可覆蓋既有檔案**：用 `os.rename`（Windows 上目的存在會丟 `FileExistsError`，捕捉後試下一個名稱），不可用 `os.replace`、`shutil.move`。非 Windows 先檢查存在與否。

### 4. `ytdlp_wrapper.py`

- 新增 `extract_playlist_entries(url, max_entries=50, extra_args=None, timeout=30) -> PlaylistResult`（dataclass：`title`、`entries`（`_normalize_entry` 格式的 list）、`truncated: bool`、`skipped_count: int`、`error: str`）。
  - 指令含 `--flat-playlist --dump-single-json --playlist-end <max_entries+1>`、`--no-check-certificate`、`Accept-Language` header、ffmpeg 參數；**不可**帶 `--no-playlist`。
  - 子行程用 `process_tracker.tracker.spawn(group="parse")`，逾時、取消、釋放的處理比照 `search_youtube`（取消時 `error="已取消"`）。
  - 私人／已刪除條目（標題為 `[Private video]`、`[Deleted video]`、沒有標題，或 `availability` 為 `private`）略過並計入 `skipped_count`。
  - 原始條目數大於 `max_entries` 時 `truncated=True`；`entries` 是有效條目的前 `max_entries` 筆。
  - 回傳 JSON 不是清單（沒有 `entries`）時：若是單一影片就回傳 1 筆。失敗時 `entries=[]`、`error` 為主要錯誤字串，並照現有慣例設定 `_set_last_error` 與診斷。
- `download()` 簽名不變。內部：
  - 每次呼叫用 `tempfile.mkstemp` 建立獨立的路徑檔，加上 `--print-to-file after_move:filepath <路徑檔>`（這個參數的檔名也會被當樣板，路徑中的 `%` 要寫成 `%%`）。結束後以 UTF-8（`errors="replace"`）讀回，取最後一個非空行並去除換行；`finally` 一定刪除路徑檔（成功、失敗、取消、例外都要）。
  - 讀回的路徑存在就用它當最終路徑；讀不到才退回 `_DEST_RE` 偵測到的路徑。`_DEST_RE` 的備援要接受 `.mp3`、`.m4a`、`.opus`。
  - 進度階段：`[ThumbnailsConvertor]`、`[EmbedThumbnail]` 開頭的行 → `stage="embedding_cover"`；`[ExtractAudio]`、`[Metadata]` → `stage="converting"`。百分比沿用 94。
  - 成功時 `completed` payload 帶 `filepath`（若有）與 `cover_embedded`（是否看過 `[EmbedThumbnail]` 開頭且含 `Adding thumbnail` 的行）。
  - 失敗時 `failed` payload 帶 `cover_failed: bool`：只有當 (a) 指令含 `--embed-thumbnail`，且 (b) 某一行 `ERROR:` 提到 thumbnail／cover art／mutagen／AtomicParsley（不分大小寫），**或**失敗前最後一個後處理行是 `[ThumbnailsConvertor]`／`[EmbedThumbnail]` 時為 True。下載階段的錯誤（403、年齡限制、網路中斷）必須是 False。

### 5. `download_manager.py`

- `DownloadItem` 新增（全部有預設值）：`uploader=""`、`thumbnail=""`、`duration_str=""`、`audio_format=""`、`audio_quality_label=""`、`embed_thumbnail=False`、`status_note=""`。
- **舊佇列項**（`audio_format` 為空字串）：維持原行為——`-f bestaudio/best`、`--extract-audio --audio-format mp3 --audio-quality 0`、不嵌封面；載入時 `audio_quality_label` 補 `"MP3"`。舊 JSON 沒有任何新欄位也要能載入；未知欄位照舊忽略。
- `add_download(url, format_info=None, output_path=None, video_title=None, audio_format=None, embed_thumbnail=None, uploader="", thumbnail="", duration_str="") -> str`
  - `audio_format`／`embed_thumbnail` 為 `None` 時讀設定 `default_audio_format`（預設 `mp3_320`）與 `embed_thumbnail`（預設 `True`）。未知格式退回 `mp3_320`。
  - 不再強制 mp3。舊呼叫端傳入的 `format_info`（現有畫面仍傳 `audio_format: mp3`）**不影響**格式選擇；`format_info` 依所選格式產生（`audio_only`、`audio_format`＝副檔名、`audio_quality`、`format_id`），保留供歷史紀錄使用。
  - `classify_youtube_input(url)` 為 `playlist_url` 且沒有影片 ID 時丟 `ValueError`（直接下載會抓整份清單）。
  - 沒有 `video_title` 時沿用同步 `_get_video_info`（M6 才改非阻塞）；取得資訊成功時，空白的 `uploader`、`thumbnail`、`duration_str` 一併補上。
- 通知與日誌文字不可再寫死 MP3：完成通知為「「<曲名>」已存成 <audio_quality_label> 音樂檔！」；「開始下載」「最終失敗」等日誌改成通用字樣。
- 下載流程（`_download_worker` 與 `_prepare_ydl_options`）
  - 每次嘗試開始前：`clean_task_dir_keep_partial`，再 `create_task_dir`。建立失敗視為該次下載失敗（走既有錯誤處理）。
  - yt-dlp 的輸出：`--paths home:<任務暫存夾絕對路徑>`，`-o` 樣板為相對檔名 `%(title)s.%(ext)s`。保留 `--no-playlist`、`--add-metadata`、`--windows-filenames` 與既有 header、cookie 邏輯。
  - 進度回呼中的 `filepath` 指向暫存夾，**不可**直接寫進 `saved_filepath`；`saved_filepath` 只在搬移成功後設為下載資料夾中的最終路徑。`stage="completed"` 的進度回呼也**不可**讓介面在搬移完成前看到完成狀態（`status` 仍只由 worker 改）。
  - 結束碼 0 之後：決定產出檔——用 payload 的 `filepath`，它必須是任務暫存夾**之內**且存在的檔案；否則在暫存夾中找唯一一個副檔名等於預期格式的檔案。找不到就當作這次嘗試失敗（錯誤訊息要說明「下載程式回報成功但找不到輸出檔」），**不可**標為完成。
  - 找到後：在 `queue_lock` 內檢查是否已取消；未取消則在鎖外 `move_to_output`；之後再進鎖檢查取消並寫入 `COMPLETED`、`saved_filepath`、`file_size`（用 `format_bytes` 格式化實際大小）。搬移完成後才取消的情況：檔案保留在下載資料夾，狀態維持已取消。搬移丟 `OSError` → 這次嘗試失敗。
  - **封面降級**：本次嘗試帶了封面參數、結束碼非 0、且 `cover_failed` 為 True 時，**同一個 cookie 策略**不帶封面參數立刻重試一次（重試前照樣做部分清理；仍要檢查取消）。重試成功 → 完成，`status_note="封面未嵌入"`。重試失敗 → 以重試的錯誤走既有失敗／換瀏覽器流程；之後的策略也不再帶封面（每個下載項目最多降級一次）。`cover_failed` 為 False 時絕不走這個分支。
  - 帶封面且成功、但 `cover_embedded` 明確為 False 時，同樣設 `status_note="封面未嵌入"`（payload 沒有這個鍵時不要設）。
  - `status_note` 在每次下載開始（`_process_queue` 啟動時）清空。
- 暫存夾清理（worker 結束時，在 `finally` 內、鎖外；此時子行程已結束）：
  - 完成 → `remove_task_dir`。
  - 項目已不在佇列中（被移除）→ `remove_task_dir`。
  - 其他（失敗、取消但項目保留、程式停止中）→ `clean_task_dir_keep_partial`。
- `stop_all_downloads()`：在 `process_tracker.tracker.shutdown()` 之後，對停止時正在下載的項目做 `clean_task_dir_keep_partial`（worker 是 daemon，程式可能在它清理前就結束）。仍須在 3 秒內返回，且維持「停止後不啟動新行程、不送 UI 回呼、不 join」。
- **統一移除函式** `_remove_items(predicate) -> int`：在 `queue_lock` 內只做清單過濾並記下被移除的項目；鎖外處理暫存夾：不在 `active_downloads` 的立刻 `remove_task_dir`；仍在下載中的交給它的 worker 在結束時刪除。`clear_failed_downloads`、`clear_completed_downloads_simple`、`load_queue` 丟棄已取消項、`_cleanup_old_failed_downloads` 全部改走它。各方法原本的存檔／通知行為與清除範圍不變（M6 才調整語意）。
- 持有 `queue_lock` 時不可呼叫任何回呼、追蹤器、存檔或檔案操作。

## 測試（離線測試不可連網、不可啟動真實 yt-dlp／FFmpeg）

`conftest.py`：`offline_guard` 一併封鎖 `extract_playlist_entries`；`original_wrapper_functions` 加上它。`test_isolation.py` 增加對應驗證。

1. `test_input_classifier.py`：四種分類與 empty；缺協定（`youtu.be/…`、`youtube.com/…`、`www.`、`m.`、`music.`）；`youtu.be/<id>?list=PL…`、`shorts/`、`live/`、`embed/`、`embed/videoseries?list=`、`music.youtube.com/watch?v=`、`watch?v=&list=PL`、`watch?v=&list=RD`、`playlist?list=RD`、仿冒網域、非 YouTube 網址、含空白的字串；批次：各計數分開驗證、CRLF、空行、去重（不同寫法同一 ID）、超過 50 筆、頻道與 `@handle` 不入列。
2. `test_playlist.py`：用假的 `process_tracker.tracker.spawn`（或假 yt-dlp 腳本）驗證指令參數（有 `--flat-playlist`、`--playlist-end 51`、沒有 `--no-playlist`）、超過 50 筆截斷、私人／已刪除略過且計數、略過後仍能湊滿 50、失敗回傳 error、取消。
3. `test_download_formats.py`：
   - 三格式 × 封面開關，斷言傳給 `ytdlp_wrapper.download` 的完整 `-f` 與參數（含不帶封面時沒有任何封面參數、M4A／OPUS 沒有 `320K`）。
   - 舊佇列 JSON（沒有新欄位）載入後的參數與標籤。
   - 設定預設值生效；舊呼叫端 `format_info={"audio_format":"mp3"}` 時仍用設定的格式；純清單網址 `ValueError`。
   - 封面降級：第一次 `cover_failed=True` 失敗、第二次不帶封面成功 → 完成且有 `status_note`；`cover_failed=False` 的失敗不走降級；最多降級一次。
   - 結束碼 0 但沒有產出檔 → 失敗。
   - 下載資料夾已有同名檔 → 原檔內容與雜湊不變，新檔存成 `(2)`，`saved_filepath` 指向新檔。
   - 非 ASCII（中文、單引號、空格、`%`）下載資料夾。
4. `test_download_formats.py` 或另一組：`ytdlp_wrapper.download` 本身用假的子行程驗證：路徑檔在成功／失敗／取消後都被刪除、非 ASCII 路徑正確讀回、讀不到時退回 `_DEST_RE`（三種副檔名）、階段 `embedding_cover`、`cover_embedded` 與 `cover_failed` 的判定（含「403 下載錯誤時為 False」）。
5. `test_task_files.py`：`task_dir_for` 對惡意或損毀的 id（`..`、空字串、含路徑分隔字元、太短）回傳 `None`；各清理規則（成功、清除失敗、清除已完成、載入時丟棄已取消與逾 24 小時失敗項 → 整夾刪除；封面重試前、下載失敗、`stop_all_downloads()` → 只留 `.part`／`.ytdl`）；其他 id 的暫存夾與下載資料夾內同名圖片不受影響；暫存夾內的 junction 指向外部資料夾時外部內容不被刪（Windows 用 `mklink /J` 在 `tmp_path` 內建立）；`move_to_output` 不覆蓋。
6. 所有會刪除或搬移檔案的測試，路徑一律在 `tmp_path` 內，並在呼叫前斷言路徑位於 `tmp_path`。
7. `test_download_cancel.py`：既有假下載若回傳 0，需要在 `--paths home:` 指定的夾內寫出假輸出檔並在 payload 回報路徑。可寫一個共用的小輔助函式。**不可改動斷言**。

### `test_network_media.py`（全部標 `@pytest.mark.network`）

會實際下載音訊，所以模組層級另外要求環境變數 `EZDL_ALLOW_DOWNLOAD=1`，沒設就 `pytest.skip`（避免任何代理人或腳本意外下載）。樣本寫在 `tests/network_samples.json`，內容如下（照抄）：

```json
{
  "download_video": "https://www.youtube.com/watch?v=jNQXAC9IVRw",
  "parse_ok_video": "https://www.youtube.com/watch?v=4rgSzQwe5DQ",
  "age_restricted_video": "https://www.youtube.com/watch?v=07FYdnEawAQ",
  "long_playlist": "https://www.youtube.com/playlist?list=UU_x5XG1OV2P6uZZ5FSM9Ttw"
}
```

- 引擎用 repo 的 `bin/`（把 `binary_manager.get_bin_dir` 指向 `real_bin_dir`，並確認 `get_ffmpeg_location` 也跟著指向它）；缺任何一個引擎就 skip 並說明原因。app root 與下載夾維持 conftest 的暫存位置。
- **絕不使用瀏覽器 Cookie**：把 `CookieManager.get_cookie_options` 換成永遠回傳空值。
- 解析：`parse_ok_video` 成功取得標題；`age_restricted_video` 解析失敗且 `analyze_error(...)` 代碼為 `YT_AGE_RESTRICTED`；`long_playlist` 30 秒內回傳 50 筆且 `truncated`。這三項不下載媒體。
- 下載：用真實 `DownloadManager`，6 種組合各下載一次到各自的子資料夾，等到完成或失敗（每筆上限 180 秒，逾時要呼叫 `stop_all_downloads()`）。斷言：狀態完成、`saved_filepath` 存在且在下載資料夾（不在暫存夾）、暫存夾已刪除、下載資料夾只多出一個音訊檔（沒有殘留縮圖）、`status_note` 為空；ffprobe（`-of json -show_streams -show_format`）的音訊 codec 依序為 mp3、aac、opus；開封面者有 `disposition.attached_pic=1` 的串流或 `METADATA_BLOCK_PICTURE` 標籤，關封面者兩者皆無。
- 未重新編碼：M4A 與 OPUS 各用相同 `-f`、**不帶** `--extract-audio` 與封面參數另下載一份參考音軌到獨立資料夾；參考檔與開／關封面的產出各跑 `ffmpeg -i <檔> -map 0:a -c copy -f md5 -`，雜湊相同。同一個 module 內參考音軌只下載一次（module 範圍的暫存資料夾）。
- 同名保護：同一支影片同格式下載第二次到同一資料夾 → 第一個檔雜湊不變，第二個存成 `(2)`。

## 不要做

- 不要改 `gui/`、`utils/`。
- 不要做批次背景取資訊、`remove_download`、`retry_download`、並發調整、全域監聽、Cookie 燈號、`start()`（M6）。
- 不要用 `shell=True`；不要新增相依套件。

## 驗收條件

- [ ] 分類與批次過濾符合上述全部情境。
- [ ] 清單超過 50 首時標示截斷並略過私人／已刪除條目。
- [ ] 三格式 × 封面的參數完全符合表格；舊佇列行為不變。
- [ ] 下載資料夾原有檔案在任何情境下都不被覆蓋或修改。
- [ ] 暫存夾依清理規則處理；不刪其他任何檔案。
- [ ] 封面失敗降級且註明；非封面錯誤不走此分支。
- [ ] `--print-to-file` 路徑檔一定被刪除。
- [ ] 既有測試全部通過。

（`-m network` 整合由 Claude 在經使用者同意後執行。）

## 先前里程碑的教訓

1. 持有 `queue_lock` 時不可呼叫會再取鎖的方法或任何回呼。
2. 背景工作的狀態轉換，「檢查取消」與「寫入狀態」必須在同一個鎖區塊。
3. 子行程確定結束前不可解除追蹤；離開函式前結束整棵行程樹。
4. 測試中可能死結或等待的呼叫放在 daemon 執行緒並設逾時；行程間用檔案傳資料要先寫暫存檔再 `os.replace`。
5. 否定斷言要同時斷言前提成立（例如「原檔未變」要先確認同名情境真的發生，新檔確實存成 `(2)`）。
6. 會刪除、搬移檔案的測試，所有路徑在 `tmp_path` 內並在執行前斷言。
7. 掃描識別字的 regex 要加邊界。
8. 新增檔案確認沒有被 `.gitignore` 忽略（`tests/**/test_*.py` 已有例外）。
9. 修改的檔案結尾剛好一個換行；不要改換行格式；不要重排無關程式碼。
