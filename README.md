<h1>
  <img src="assets/logo.png?v=2" width="32" height="32" style="vertical-align: text-bottom; margin-right: 8px;" />
  <sup>EasyMusicDL</sup>
</h1>

輸入歌名或貼上 YouTube 連結，下載成 MP3、M4A 或 OPUS。介面簡潔、字體清楚，不需要任何設定，引擎會自動更新。

## 功能

- 以歌名搜尋，或直接貼上 YouTube 單曲、混音電台、播放清單連結；也可以批次匯入多個網址（一次最多 50 首）
- 格式可選 MP3 320k、M4A、OPUS（M4A 與 OPUS 保留原始音軌），可嵌入專輯封面
- 「下載佇列」頁可依狀態篩選、批次重試或清除（清除不刪除已下載的檔案）
- 右側即時佇列顯示進度，可取消、重試或開啟資料夾；存到 Windows「下載」資料夾（可在設定中更改），遇到同名檔案不覆蓋
- 「我的音樂」頁面：列出下載資料夾內的 MP3、M4A、OPUS（不含子資料夾），可搜尋；點選曲目後用系統播放器開啟，或開啟所在資料夾（程式不內建播放器）
- 「音量標準化」頁面：把資料夾內忽大忽小的歌調到一致音量（類似 MP3Gain）。MP3 與 OPUS 無損調整、可還原，不重新編碼；M4A 只分析不修改。不含子資料夾
- 加入佇列前會檢查是否已下載過或已在佇列中，可選擇略過重複、全部加入或取消
- 加入前可修改歌名與演出者（有建議可套用），會寫入檔名與標籤
- 播放清單可存到以清單命名的資料夾、檔名前加曲序；「我的音樂」會一併列出這些資料夾的歌
- 「我的音樂」可依時間、歌名、格式、大小排序，並把歌曲移到資源回收筒（沒有資源回收筒的位置會拒絕，不會永久刪除）
- 「下載紀錄」頁：查詢以前的下載、重新下載、開啟資料夾；移除或清除只會刪除紀錄，不會刪除音樂檔
- 下載佇列重新啟動後仍會保留，未完成的下載會接著下載
- 自動下載並更新 yt-dlp、ffmpeg，程式本身也會自動檢查更新
- 左側欄切換網址解析、下載佇列、我的音樂、音量標準化與系統設定；底部顯示引擎與 Cookie 狀態
- 「系統設定」頁：下載偏好（同時下載數、預設格式、封面）、檢查與套用程式更新、檢查與修復下載引擎（期間下載會暫停，完成後自動繼續）、更改存檔位置、Cookie 狀態與診斷紀錄
- 深色介面

## 技術

- Python 3.9+
- CustomTkinter
- yt-dlp
- Pillow
- PyInstaller

## 安裝

1. 從 [Releases](../../releases) 下載最新版的 `EasyMusicDL-v<版本>-win64-portable.zip`（免安裝版，僅支援 Windows 10/11）。同名的 `.sha256` 檔可用來核對下載內容
2. 把整個資料夾解壓縮到可寫入的位置，執行裡面的 `EasyMusicDL.exe`。程式沒有簽章，SmartScreen 可能會跳出提示：點「其他資訊」，再點「仍要執行」
3. 開啟後就能貼上網址或加入佇列。第一次啟動會在背景下載 yt-dlp、FFmpeg 與 Deno（約 270 MB，需要網路連線），準備好就自動開始；之後啟動不會重複檢查沒有變更的引擎

### 從原始碼執行

```bash
git clone https://github.com/DreamOver9183/EzMusicDL.git
cd EzMusicDL
pip install -r requirements.txt
python main.py
```

打包免安裝版：`pip install pyinstaller`，然後執行 `python build.py --zip`。

### 執行測試

```bash
pip install pytest
python -m pytest tests -q
```

預設執行約 1,580 個離線測試（含在暫存目錄實際執行更新用 PowerShell 腳本的情境，約需四分鐘）。需要外部工具或外網的測試標記為 `network`，以 `python -m pytest tests -q -m network` 另外執行。其中實際下載音訊的測試另需設定環境變數 `EZDL_ALLOW_DOWNLOAD=1`。介面版面可用 `python tools/ui_smoke.py` 檢查（需要 Windows 桌面）。

## 使用方式

1. 開啟程式，在「網址解析」頁輸入歌名，或貼上 YouTube 連結
2. 從結果中選擇歌曲與格式，按「加入下載佇列」
3. 在「我的音樂」頁點選曲目，用系統播放器開啟，或開啟所在的資料夾
4. 音量忽大忽小時，到「音量標準化」頁選資料夾，按「分析音量」，再按「標準化」；不滿意可按「還原」
   - 部分防毒軟體（例如 PC-cillin）的勒索軟體防護，可能在途中關閉未簽章的程式。遇到時，在防毒軟體把 `EasyMusicDL.exe` 加入信任的程式，重新開啟後再執行一次。歌曲不會損壞，已調整的仍可還原；留下的 `.ezdl-gain-*.tmp` 之後執行時會自動清除。搬移程式資料夾後可能要重新加入信任

- 若下載失敗或引擎異常，到「系統設定」頁按「檢查並更新下載引擎」
- 部分地區的 YouTube 可能需要使用 VPN

## 致謝

本專案衍生自 [vokrob/yt-dlp-gui](https://github.com/vokrob/yt-dlp-gui)，並以 [yt-dlp](https://github.com/yt-dlp/yt-dlp) 作為下載核心。授權條款見 [LICENSE](LICENSE)。
