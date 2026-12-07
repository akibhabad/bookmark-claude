# Bookmark Claude

Silent, zero-notification Claude responses rendered directly onto your Google Chrome bookmarks bar — and synced in near real time across devices via Chrome Sync.

Built for macOS + Chrome Manifest V3 using only the Python standard library (zero third-party dependencies). Works seamlessly under Do Not Disturb.

## How it works

```
Highlighted text (or ⌘C clipboard on canvas apps like Google Docs)
        │
        ▼  Ctrl+Shift+B (Chrome command) or macOS Services Quick Action
  ask_bookmark.py  ──▶  Anthropic Messages API (prompt.txt + Keychain key)
        │
        ▼  Deterministic width-aware packer (zero "..." truncation)
  127.0.0.1:47821  ──▶  native_host.py (Chrome Native Messaging stdio bridge)
        │
        ▼
  Chrome Extension ──▶  chrome.bookmarks.update() left-to-right in place
                                │
                                ▼
                        Chrome Sync (near real-time)
```

### Key features
- **Dual-mode trigger (`⌃⇧B`):**
  - **Normal web pages:** highlight text → press **`⌃⇧B`** (reads `window.getSelection()` directly across frames, no copy needed).
  - **Canvas-based apps (e.g. Google Docs) or other Mac apps:** highlight → **`⌘C`** → press **`⌃⇧B`** (automatically falls back to the macOS clipboard via `pbpaste`).
  - Also installs a macOS **Services → Text → Bookmark Claude** Quick Action for any native Mac app.
- **In-place left-to-right bookmark renaming + 1-click restore:**
  - Renames your existing Bookmarks Bar items starting from the far left without creating extra bookmarks.
  - Automatically backs up every modified bookmark's original title; unused slots restore automatically on shorter runs, and **Restore Names** in the popup resets the entire bar in one click.
- **Structured JSON → width-aware bookmark packing (zero `...` truncation):**
  - Given a mixed list of multiple-choice and fill-in-the-blank questions, Claude returns structured JSON (`prompt.txt`), and `ask_bookmark.py` packs:
    - **Key stream** (`1`–`9` for 1-based MCQ option index, `_` for fill-in-the-blank) chunked to `max_key_chars_per_bookmark` (default `14`) across the first bookmark(s) so index alignment stays 1-to-1 and Chrome never truncates to `...`.
    - **Fill-in-the-blank answers** placed in exact order in subsequent bookmarks, wrapped cleanly across adjacent slots at `max_text_chars_per_bookmark` (default `15`).
  - Falls back to plain-line wrapping automatically if you rewrite `prompt.txt` to output plain text instead of JSON.
- **Silent & self-managing:**
  - Zero macOS notifications (Do Not Disturb friendly). Bookmark #1 briefly flashes `...` while Claude responds.
  - Chrome automatically starts and stops `native_host.py` via Native Messaging, authenticated with a local `0600` `.bridge_token` bound strictly to `127.0.0.1`.

### Example output
For 10 MCQs, 1 fill-in-the-blank (`mitochondria`), 3 MCQs, and 1 fill-in-the-blank (`ATP`):

| Bookmark # | Title | Meaning |
|---|---|---|
| 1 | `2314213421_314` | Q1–Q14 (`_` = Q11 blank) |
| 2 | `_` | Q15 blank |
| 3 | `mitochondria` | 1st `_` answer |
| 4 | `ATP` | 2nd `_` answer |

## Quick Start (macOS)

### 1. Clone and run the installer
```bash
git clone https://github.com/akibhabad/bookmark-claude.git
cd bookmark-claude
./install.sh
```
`install.sh` registers the Chrome Native Messaging host manifest (pinned to the extension's deterministic ID) and installs the `Bookmark Claude` macOS Quick Action.

### 2. Add your Anthropic API key
Save your key in macOS Keychain (or export `ANTHROPIC_API_KEY`):
```bash
security add-generic-password -a "$USER" -s "anthropic_api_key" -w "YOUR_ANTHROPIC_API_KEY" -U
```

### 3. Load the unpacked Chrome extension
1. Open `chrome://extensions` and enable **Developer mode** (top right).
2. Click **Load unpacked** and select the `extension/` folder inside this repo.
3. Click the **Bookmark Claude** (`B`) toolbar icon and confirm the green **`Connected :47821`** status pill.

### 4. Use it
- **Web pages:** highlight text → press **`⌃⇧B`**
- **Google Docs / other apps:** highlight → **`⌘C`** → press **`⌃⇧B`**
- **Customize shortcut or set Global scope:** `chrome://extensions/shortcuts`
- **Restore your bar:** click the **`B`** icon → **Restore Names**

## Customization

- **System prompt ([`prompt.txt`](prompt.txt)):** Edit anytime; takes effect on the very next run with no reload. Keep JSON output for indexed MCQ + blank packing, or replace with any plain-text prompt for general bookmark replies.
- **Configuration ([`config.json`](config.json)):**
  - `model`: Anthropic model ID (default `"claude-sonnet-5-5"`).
  - `max_tokens`: Token budget for Claude's response (default `2500`).
  - `slots`: Max bookmarks to populate left-to-right (default `10`).
  - `max_key_chars_per_bookmark` / `max_text_chars_per_bookmark`: Per-bookmark character limits tuned to avoid Chrome's `...` truncation (`14` / `15`).
  - `key_group_size`: Set to `5` to insert spaces every 5 questions (default `0`).
  - `prefix_blanks`: `"none"`, `"index"` (`1:answer`), or `"question"` (`11:answer`).
  - `show_loading_indicator`: Flashes `"..."` in Bookmark #1 while waiting (default `true`).
  - `copy_to_clipboard`: Also copy Claude's raw output via `pbcopy` (default `false`).

## Testing from Terminal

```bash
# Test direct bookmark update without calling Claude
/usr/bin/python3 test_update.py "2314_2134" "mitochondria" "ATP"

# Test the full Claude API -> Chrome bookmarks pipeline
/usr/bin/python3 ask_bookmark.py "1. Capital of France? A) Rome B) Paris C) Madrid D) Berlin
2. Powerhouse of the cell: ____"
```

Runtime logs (gitignored) are written to `last_run.log` and `bridge.log`.

## Uninstall

```bash
./uninstall.sh
```
Then remove **Bookmark Claude** from `chrome://extensions`.

## License

[MIT](LICENSE)
