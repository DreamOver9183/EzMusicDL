# M4：視覺地基（單一深色）

| 項目 | 內容 |
| :-- | :-- |
| 對應需求 | R-4 |
| 相依 | M1–M3（已在 `main`） |
| 分支 | `rgs/m4` |

## 目標

整個程式改成**單一深色**設計：沒有淺色模式、沒有主題切換；啟動檢查視窗、主視窗、對話框、通知與 Windows 標題列全部深色。提供之後里程碑要用的色票、等寬字型與圖示。**版面配置與功能不變**。

## 可修改的檔案

- `src/ytdlp_gui/gui/theme.py`：深色色票、舊鍵名別名、`mono_font()`、標題列
- `src/ytdlp_gui/gui/icons.py`：單一顏色渲染、語意色變體、新圖示
- `src/ytdlp_gui/core/settings_manager.py`：移除 `theme_mode` 預設，加兩個新設定
- `src/ytdlp_gui/gui/main_window.py`：移除主題切換，固定深色
- `src/ytdlp_gui/main.py`：啟動檢查視窗改用色票
- `src/ytdlp_gui/gui/components/help_dialog.py`：深色標題列、文字顏色
- `src/ytdlp_gui/gui/components/music_search_view.py`：只改不合法的文字顏色與相關圖示變體
- `src/ytdlp_gui/gui/components/my_music_view.py`：只有在需要時調整顏色或圖示變體
- `src/ytdlp_gui/utils/notifications.py`：只有在需要時調整顏色或圖示變體
- `.interface-design/system.md`：改寫設計契約
- `tests/test_theme.py`（新檔）

## 設計

### 色票（`theme.py` 的 `COLORS`，值一律是單一 `"#RRGGBB"` 字串，不再是 tuple）

| 鍵 | 值 |
| :-- | :-- |
| `bg_canvas` | `#0F0F11` |
| `bg_chrome` | `#141417` |
| `bg_surface` | `#18181C` |
| `bg_elevated` | `#222228` |
| `bg_input` | `#121215` |
| `bg_control_hover` | `#2C2C34` |
| `thumb_bg` | `#222228` |
| `border_hairline` | `#2A2A32` |
| `border_input` | `#363642` |
| `text_primary` | `#F4F4F6` |
| `text_secondary` | `#9CA3AF` |
| `text_muted` | `#969CA8` |
| `accent_text` | `#FFFFFF` |
| `danger_text` | `#FF8A8A` |
| `brand_fill` | `#E03131` |
| `brand_hover` | `#C92A2A` |
| `brand_accent` | `#FF4545` |
| `brand_subtle` | `#2B1719` |
| `status_downloading` | `#38BDF8` |
| `status_converting` | `#F59E0B` |
| `status_success` | `#10B981` |
| `status_danger` | `#EF4444` |
| `status_neutral` | `#6B7280` |
| `danger_bg` | `#331A1A` |
| `danger_border` | `#6E2B2A` |

**舊鍵名別名**（舊畫面仍在使用，M11 才移除；在 `theme.py` 用另一個明確的區塊定義並加註解，值必須引用上表的值）：`accent`→`brand_fill`、`accent_hover`→`brand_hover`、`accent_subtle`→`brand_subtle`、`accent_border`→`brand_accent`、`bg_control`→`bg_elevated`、`bg_surface_subtle`→`bg_elevated`、`danger`→`danger_text`。

**合法文字配對**（其他組合不得用於文字）：
- `text_primary`、`text_secondary`、`text_muted`、`danger_text`、`status_downloading`、`status_converting`、`status_success` × `bg_canvas`、`bg_chrome`、`bg_surface`、`bg_elevated`、`bg_input`、`bg_control_hover`
- `text_primary`、`danger_text` × `danger_bg`
- `text_primary` × `brand_subtle`
- `accent_text` × `brand_fill`、`brand_hover`

在 `theme.py` 提供模組層級常數 `TEXT_PAIRS`（`(文字鍵, 底色鍵)` 的清單或 tuple，內容就是上面的矩陣），供測試使用。

**文字顏色規則**：任何 `text_color`（含 `configure`）都不可使用 `accent`、`accent_hover`、`brand_fill`、`brand_hover`、`brand_accent`、`status_danger`。目前違規處：`help_dialog.py`（回饋訊息、更新狀態、引擎修復訊息等）與 `music_search_view.py`（「已完成」狀態）。表示成功或完成的改 `status_success`，一般進行中說明改 `text_primary`，錯誤維持 `danger`（別名即 `danger_text`）。「已完成」旁的圖示改用成功色變體。

### 字型

- 保留 `font()`。新增純函式 `pick_mono_family(available) -> str`：`available` 內有 `"Cascadia Mono"` 就回傳它，否則回傳 `"Consolas"`。
- 新增 `mono_font(size: int = 14, bold: bool = False) -> ctk.CTkFont`：用 `tkinter.font.families()` 取得可用字型（需已有 Tk root；取得失敗退回 `"Consolas"`），結果可快取。**匯入 `theme.py` 時不可建立任何 Tk 物件。**

### 標題列

`apply_windows_titlebar(window) -> None`：移除 `mode` 參數，一律深色；標題列底色用 `COLORS["bg_canvas"]`、文字用 `COLORS["text_primary"]`（沿用 `_hex_to_colorref`）。更新所有呼叫端。

### `icons.py`

- 因為色票是單一字串：`_VARIANT_COLORS` 的值改為單一字串；圖示與 `get_placeholder_thumb` 只渲染一張圖，同時當 `light_image` 與 `dark_image`。**不可再把顏色解包成兩個值。**
- 保留變體 `default`、`muted`、`on_accent`、`accent`（`brand_accent`）、`danger`（`status_danger`）；新增 `brand`（`brand_accent`）、`cyan`（`status_downloading`）、`amber`（`status_converting`）、`emerald`（`status_success`）。
- 找不到變體時退回 `default`（目前的退回值會讓解包出錯）。
- `GLYPHS` 新增 Segoe Fluent／MDL2 圖示：`queue`、`batch`、`image`、`clear`、`open_external`、`filter`。
- 底部引擎狀態與「已完成」類的打勾圖示用 `emerald`。

### `main_window.py`

- 啟動時固定 `ctk.set_appearance_mode("dark")`，不讀 `theme_mode`。
- 移除淺色／深色切換元件與 `_on_theme_selected`；`_setup_ui` 不再需要 `theme_mode` 參數。其他工具列按鈕與功能不變。

### `main.py`（啟動檢查視窗）

- 所有寫死的顏色改用 `COLORS`（背景 `bg_canvas`、卡片 `bg_surface`、邊框 `border_hairline`、文字用合法配對、主按鈕 `brand_fill`＋`accent_text`、次要按鈕 `bg_elevated`＋`text_primary`、進度條 `brand_fill`、失敗文字 `danger_text`）。**檔案中不可再出現任何 `#RRGGBB` 字面值。** 標題列用新的 `apply_windows_titlebar(root)`。
- 這個視窗用原生 `tkinter`：按鈕要設 `activebackground`／`activeforeground`，否則按下時會閃回系統淺色。
- 版面、文字與啟動流程不變。

### `help_dialog.py`、`notifications.py`、其他畫面

- `help_dialog.py` 不再讀 `theme_mode`，呼叫新的標題列函式。
- 通知視窗（`overrideredirect` 的 `CTkToplevel`）在深色下要清楚可讀；只在必要時調整顏色。

### `settings_manager.py`

`DEFAULT_SETTINGS` 移除 `"theme_mode"`；新增 `"default_audio_format": "mp3_320"` 與 `"embed_thumbnail": True`。舊 `settings.json` 裡殘留的 `theme_mode` 可以保留在檔案中但**任何程式都不再讀取**。不要做其他遷移。

### `.interface-design/system.md`

改寫成單一深色的設計契約：色票表（上表）、合法文字配對、字級 `12–18px`（任何文字不小於 12px）、點擊高度至少 38px、主要動作至少 44px、圓角（卡片 12、按鈕與輸入框 8、膠囊 14）、1px 邊框、雙軌字型（內容用 `Microsoft JhengHei UI`，技術數據用 `mono_font()`）、零 Emoji、繁體中文。保留原本的使用者描述，並註明：依使用者訪談決定放寬原本 46–50px 的主按鈕高度。標明舊畫面在後續里程碑才套用新尺寸，本里程碑只換色。

## 測試（`tests/test_theme.py`，離線、**不可建立任何 Tk／CTk 視窗**）

1. `COLORS` 所有值都是符合 `^#[0-9A-Fa-f]{6}$` 的字串；上表每個鍵的值完全正確；每個別名等於它指向的鍵。
2. `TEXT_PAIRS` 包含規格矩陣的**全部**配對（測試中自行列出期望矩陣來比對，不可只檢查 `TEXT_PAIRS` 自己）；依 WCAG 相對亮度公式（在測試中實作）計算，期望矩陣中每一組對比 ≥ 4.5。
3. 靜態掃描 `src/ytdlp_gui/**/*.py`（排除 `utils/logger.py`，它的 `COLORS` 是終端機色碼；排除 `gui/components/` 內的 `download_options.py`、`download_queue.py`、`progress_display.py`、`simple_url_input.py`、`video_preview.py`）：
   - 每個 `COLORS["鍵"]`／`COLORS['鍵']` 的鍵都存在；掃描到的引用數量要大於 50（避免掃描寫錯而空過）。
   - 沒有任何 `text_color` 指定為禁止清單中的鍵（含 `text_color=COLORS[...]` 與條件運算式寫法；以含 `text_color` 的行檢查）。
   - 沒有 `theme_mode`、沒有 `set_appearance_mode("light")`、沒有 `apply_windows_titlebar(` 帶第二個參數的呼叫。
   - `main.py`、`gui/main_window.py`、`gui/components/help_dialog.py`、`utils/notifications.py`、`gui/components/music_search_view.py`、`gui/components/my_music_view.py` 沒有 `"#RRGGBB"` 字面值。
4. 每個 `get_icon(..., variant="x")` 使用的變體名稱都在 `icons._VARIANT_COLORS`；每個 `get_icon("name"` 的圖示名稱都在 `GLYPHS`；`_VARIANT_COLORS` 每個值是單一色字串；新增的 6 個圖示與 4 個變體存在。
5. `pick_mono_family`：有、沒有 `Cascadia Mono`、空集合。
6. 圖片層級：`icons._render_glyph_image` 與 `get_placeholder_thumb` 的內部繪圖不需要 Tk；若 `ctk.CTkImage` 可在沒有 root 時建立，呼叫 `get_icon` 每個變體與未知變體不丟例外（做不到就只測 `_VARIANT_COLORS` 與繪圖函式，不要建立視窗）。
7. 設定：全新 `SettingsManager` 的預設沒有 `theme_mode`、`default_audio_format == "mp3_320"`、`embed_thumbnail is True`；寫入後重新載入保留；既有 `settings.json` 含 `{"theme_mode": "light"}` 時可正常載入且新預設存在（路徑由 conftest 隔離）。

## 實作要點

1. 你不能執行程式。改完後用搜尋確認：沒有任何地方還把 `COLORS[...]` 或圖示顏色當 tuple 解包（例如 `a, b = COLORS[...]`、`light_hex, dark_hex = ...`）。
2. CustomTkinter 的 `fg_color` 等參數接受單一字串。
3. 修改的檔案結尾剛好一個換行；不要重排無關程式碼；不要改換行格式。

## 不要做

- 不要改版面、尺寸、字級、按鈕文字或任何功能（新版面在 M7 之後）。
- 不要刪除舊元件或舊鍵名別名。
- 不要修改清單以外的檔案。

## 驗收條件

- [ ] 沒有淺色模式與主題切換；舊設定 `theme_mode="light"` 不影響外觀。
- [ ] 合法配對矩陣全部 ≥4.5:1，沒有違規的文字顏色。
- [ ] 所有引用的色鍵、圖示、變體都存在。
- [ ] 新設定可存讀。
- [ ] 既有測試全部通過；原有畫面可啟動。

（真實視窗與截圖驗收由 Claude 執行。）

## 先前里程碑的教訓

1. 修改色票時 `theme.py` 與 `icons.py` 要一起改。
2. 否定斷言要同時斷言前提成立（例如靜態掃描要確認真的掃到了引用），否則可能空過。
3. 把缺陷放回程式時要有測試失敗；測試不可只比對被測常數自己。
4. 新增檔案後確認沒有被 `.gitignore` 忽略。
5. 修改的檔案結尾不得有空白行或缺少結尾換行，局部編輯做不到時整檔覆寫。
