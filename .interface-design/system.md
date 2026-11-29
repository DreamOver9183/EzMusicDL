# Design System Contract — 音樂下載工具 (EasyMusicDL)

> Single Dark Theme Design System Contract (M4 Milestone).
> Grounded in `.agents/skills/impeccable`, `.agents/skills/interface-design`, and `.agents/skills/elderly-ui-audit`.

## 1. Intent & Aesthetic Direction
- **Who**: High-age / senior Windows desktop users listening to Mandarin/Taiwanese classic songs at home.
- **What they must do**: Search a song by title or paste a YouTube link, download it as a pure MP3 to the Windows `Downloads` folder, and play or open it.
- **Feel**: **Native Windows 11 Fluent Utility (Single Dark)** — calm, dignified, restrained, high-contrast, instantly legible without visual clutter. Zero decorative noise, zero emojis, zero competing rainbow buttons.
- **Note on Dimensions**: 依使用者訪談決定放寬原本 46–50px 的主按鈕高度（主要動作點擊高度至少 44px，一般點擊高度至少 38px）。舊畫面在後續里程碑才套用新尺寸，本里程碑只換色。

## 2. Color Tokens (Single Dark Theme)
All color tokens map directly to `src/ytdlp_gui/gui/theme.py` as single `#RRGGBB` strings (no tuples, no light mode).

| Token | Hex Value | Role |
| :--- | :--- | :--- |
| `bg_canvas` | `#0F0F11` | Main window canvas & DWM titlebar caption background |
| `bg_chrome` | `#141417` | Navigation bar, search banner background |
| `bg_surface` | `#18181C` | Toolbar, status bar, card containers, dialog panels |
| `bg_elevated` | `#222228` | Elevated surfaces, secondary controls, button default |
| `bg_input` | `#121215` | Inset text entry background |
| `bg_control_hover` | `#2C2C34` | Hover state for controls and secondary buttons |
| `thumb_bg` | `#222228` | Thumbnail placeholder background |
| `border_hairline` | `#2A2A32` | 1px dividers, hairline panel borders |
| `border_input` | `#363642` | Input field borders, button stroke |
| `text_primary` | `#F4F4F6` | Primary headings, song titles, main labels (WCAG AAA) |
| `text_secondary` | `#9CA3AF` | Supporting text, channel info, metadata (WCAG AA+) |
| `text_muted` | `#969CA8` | Subtle metadata, timestamps, placeholder glyphs |
| `accent_text` | `#FFFFFF` | Text on brand fill / brand hover buttons |
| `danger_text` | `#FF8A8A` | High-contrast error message text |
| `brand_fill` | `#E03131` | Primary CTA background, progress fill |
| `brand_hover` | `#C92A2A` | Primary CTA hover state |
| `brand_accent` | `#FF4545` | Bright coral accent for active indicators and icon accents |
| `brand_subtle` | `#2B1719` | Subtle brand-tinted card background |
| `status_downloading` | `#38BDF8` | Cyan status indicator (downloading) |
| `status_converting` | `#F59E0B` | Amber status indicator (converting/processing) |
| `status_success` | `#10B981` | Emerald status indicator (completed, ready, healthy) |
| `status_danger` | `#EF4444` | Red status indicator (failed, error icon) |
| `status_neutral` | `#6B7280` | Neutral status indicator (idle, skipped) |
| `danger_bg` | `#331A1A` | Error banner and toast background |
| `danger_border` | `#6E2B2A` | Error banner and toast border |

### Legacy Aliases (Maintained for Backward Compatibility until M11)
- `accent` → `brand_fill`
- `accent_hover` → `brand_hover`
- `accent_subtle` → `brand_subtle`
- `accent_border` → `brand_accent`
- `bg_control` → `bg_elevated`
- `bg_surface_subtle` → `bg_elevated`
- `danger` → `danger_text`

## 3. Legal Text Pairs (Contrast Rules)
To guarantee WCAG AA (>= 4.5:1) accessibility, text colors may only be paired with specific backgrounds:

1. **Standard Dark Surfaces** (`bg_canvas`, `bg_chrome`, `bg_surface`, `bg_elevated`, `bg_input`, `bg_control_hover`):
   - `text_primary`, `text_secondary`, `text_muted`, `danger_text`, `status_downloading`, `status_converting`, `status_success`
2. **Error Banner Surface** (`danger_bg`):
   - `text_primary`, `danger_text`
3. **Subtle Brand Surface** (`brand_subtle`):
   - `text_primary`
4. **Primary CTA Buttons** (`brand_fill`, `brand_hover`):
   - `accent_text`

**Text Color Constraint**: Never use `accent`, `accent_hover`, `brand_fill`, `brand_hover`, `brand_accent`, or `status_danger` for `text_color`. Success/complete states must use `status_success`, in-progress text uses `text_primary`, and error text uses `danger_text` (`danger`).

## 4. Typography (Dual-Track System)
- **Content Track**: `Microsoft JhengHei UI` for all general UI, titles, descriptions, and labels.
- **Technical Track**: `mono_font()` (prefers `Cascadia Mono`, fallbacks to `Consolas`) for technical data: durations, bitrates, percentages, speeds, file sizes, error codes, and version numbers (fixed-width, right-aligned).
- **Scale**: `12–18px` (no text smaller than 12px anywhere).
  - Splash / Main Title: `18–20px` Bold
  - Section Headings / Song Titles: `16–18px` Bold
  - Buttons / Inputs / Navigation: `14–16px` Bold / Regular
  - Body / Descriptions: `14–15px` Regular
  - Metadata / Secondary Info: `13–14px` Regular
  - Minimum text floor: `12px`

## 5. Spacing, Radii & Hit Targets
- **Corner Radii**:
  - Cards & Containers: `12px`
  - Buttons & Inputs: `8px`
  - Status Capsules / Badges: `14px`
- **Border Width**: Strictly `1px` (hairline) stroke (never `2px` heavy borders).
- **Hit Targets**:
  - Primary actions (search, download, parse): height at least `44px`
  - Secondary / toolbar controls: height at least `38px`
  - Minimum touch/click target floor: `38px`

## 6. Iconography & Microcopy
- **Zero Emojis**: All icons rendered from Windows `Segoe Fluent Icons` (`SegoeIcons.ttf` / `segmdl2.ttf`) via Pillow into monochrome `CTkImage`.
- **Semantic Icon Variants**: `default`, `muted`, `on_accent`, `brand`, `cyan`, `amber`, `emerald`, `danger`.
- **Status Icons**: Engine health and completion checkmarks use `emerald`.
- **Voice & Language**: Pure Traditional Chinese (繁體中文), direct verb+object phrasing (`搜尋`, `下載`, `播放`, `開啟資料夾`, `設定與修復`), no cutesy particles, no excessive punctuation.
