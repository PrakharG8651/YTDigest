# YouTube Lecture Notes Maker & Chatbot — Approach A

**Approach A** pairs a local **FastAPI backend** with a **zero-build Vanilla HTML/CSS/JS MV3 Chrome Side Panel** and **Chrome/Edge Headless HTML→PDF** rendering (plus clickable `pypdf` bookmark outlines).

```mermaid
flowchart LR
    EXT["Chrome MV3 Side Panel\n(Chat · Generate · Library · Settings)"] <-->|"REST + Job Polling"| API["FastAPI Backend\n127.0.0.1:8765"]
    API --> TR["YouTube Transcript + oEmbed"]
    API --> VS["FAISS + Local MiniLM\n(CUDA / CPU)"]
    API --> LLM["LLM Gateway\nGemini 3.1 Flash Lite -> Qwen Local"]
    API --> WEB["Visual-Gap Detector\nddgs / DDG HTML fallback"]
    API --> IMG["Gemini Image Gen\nor Prompt Cards"]
    API --> PDF["Chrome Headless HTML->PDF\n+ pypdf Bookmarks"]
```

## Key Features

- **Zero-build Chrome MV3 Side Panel**: Load `extension/` directly in Chrome — no bundler or `npm build` required.
- **Light, Dark & System Themes**: Persisted via `chrome.storage.local` with instant switching.
- **4 Focused Tabs**:
  - **Chat**: Grounded transcript RAG with quick prompt chips, markdown rendering, copy button, clickable `[04:12]` timestamp pills that seek the YouTube player, `Gemini` / `Qwen Local` badges, and clear history.
  - **Generate**: Toggles for Web Gap-Fill, Image Generation, and Force Local Qwen; animated multi-stage stepper with live logs; Open & Save buttons for `notes.pdf`, `lecture.pdf`, `notes.md`, and `image_prompts.md`.
  - **Library**: Searchable list of indexed lectures with thumbnails, quick chat switching, and direct file access.
  - **Settings**: Backend URL test, live health pills (API / Gemini / Qwen / CUDA / Chrome PDF / Search), theme switcher, and chunking/budget controls.
- **Automatic LLM Fallback**: Uses **Gemini (`gemini-3.1-flash-lite`)** first and automatically falls back to lazy-loaded **local Qwen** (`C:\AI Models\Qwen`) with a compact 6GB-VRAM-safe section budget (`2600` chars).
- **Publication-Grade PDFs**:
  - `notes.pdf`: A4 portrait textbook layout with cover page, clickable Table of Contents, definitions, formulas, code cards, callouts, `[Web Enrichment]` supplement, cheat sheet, quiz + answer key, embedded diagrams / styled **Visual Prompt Cards**, and `pypdf` bookmarks.
  - `lecture.pdf`: 16:9 landscape PPT-style slide deck (title, agenda, max 5-bullet concept slides, visual/code/formula panels, takeaway bar, web enrichment, cheat sheet, quiz + answers) with `pypdf` bookmarks.

## Setup & Usage

1. **Configure `.env`** (optional for local-only mode):
   Copy `.env.example` to `.env` and set `GOOGLE_API_KEY` (automatically loaded from the worktree root or parent repo root).
2. **Start the backend**:
   ```powershell
   .\start_backend.ps1
   ```
   Verify health at `http://127.0.0.1:8765/api/health`.
3. **Load the Chrome Extension**:
   - Open `chrome://extensions`
   - Enable **Developer mode**
   - Click **Load unpacked** and select the `extension/` folder inside this repository
   - Click the toolbar icon on any YouTube lecture to open the side panel.

## Optional Dependencies

- `pip install ddgs` — improves web enrichment reliability. Without `ddgs`, the backend automatically falls back to a built-in `httpx` DuckDuckGo HTML/Lite parser with graceful offline error handling.

## Project Structure

```text
backend/
  config.py        # .env loader, settings persistence, Chrome/Edge binary detection
  schemas.py       # Pydantic models for API & pipeline
  transcript.py    # YouTube ID parser, oEmbed metadata, timestamped transcripts
  vectorstore.py   # Lazy MiniLM embeddings, timestamp-mapped chunks, FAISS CRUD
  llm.py           # Gemini primary + lazy local Qwen fallback + JSON extractor
  web_search.py    # Visual-gap regex detector + ddgs / DuckDuckGo HTML fallback
  images.py        # Gemini Imagen / multimodal image gen + image_prompts.md
  pdf_chrome.py    # A4 book HTML, 16:9 slide HTML, Chrome headless + pypdf bookmarks
  generator.py     # Chunk-budget map-reduce study material pipeline
  app.py           # FastAPI server, async job manager, safe file serving
extension/
  manifest.json    # MV3 side panel manifest
  background.js    # Side panel behavior + YouTube message relay
  content.js       # YouTube SPA video detector & SEEK_VIDEO handler
  sidepanel.html   # 4-tab side panel markup
  styles.css       # Light/Dark/System design tokens & UI styles
  theme.js         # Theme persistence helper
  api.js           # Backend HTTP client
  markdown.js      # Safe markdown renderer with clickable [MM:SS] pills
  app.js           # Side panel controller
  icons/           # icon16.png, icon48.png, icon128.png
tests/             # unittest suite covering all backend modules & PDF smoke test
```

## Testing Checklist

```powershell
python -m unittest discover -s tests -v
Get-ChildItem extension\*.js | ForEach-Object { node --check $_.FullName }
```

## Troubleshooting

- **Backend offline in extension**: Run `.\start_backend.ps1` and check Settings → Test.
- **No Gemini API key**: The backend automatically routes chat and generation to local Qwen (`C:\AI Models\Qwen`) when available.
- **Chrome PDF export fails**: Ensure Google Chrome or Microsoft Edge is installed, or set `CHROME_PATH` in `.env`.
- **No transcript available**: Some videos disable captions or restrict embedding; try another lecture with captions enabled.
