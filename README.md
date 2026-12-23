<div align="center">
  <img src="backend/assets/brand_logo.png" alt="YTDigest Logo" width="84" />
  <h1>YTDigest</h1>
  <p>Turn any captioned YouTube lecture into textbook-style <code>notes.md</code> / <code>notes.pdf</code>, a 16:9 PPT-style <code>lecture.pdf</code>, and a timestamped RAG Q&amp;A chat right over YouTube's suggested videos (<code>Alt+L</code>).</p>
</div>

```mermaid
flowchart LR
    EXT["YTDigest MV3 Extension\n(Overlay + Side Panel)"] <-->|"REST + Job Polling"| API["FastAPI Backend\n127.0.0.1:8765"]
    API --> TR["YouTube Transcript + oEmbed\n(EN / auto-translated)"]
    API --> VS["FAISS + Local MiniLM\n(CUDA / CPU)"]
    API --> LLM["LLM Gateway\nGemini 3.1 Flash Lite -> Qwen Local"]
    API --> WEB["Visual-Gap Detector\nddgs / DDG HTML fallback"]
    API --> IMG["Gemini Image Gen\nor Prompt Cards"]
    API --> PDF["Chrome Headless HTML->PDF\n+ pypdf Bookmarks"]
```

## Key Features

- **Docked & Floating YouTube Panel (`Alt+L`)**: Clicking the toolbar icon (or the floating logo pill, or `Alt+L`) opens the panel right over YouTube's **"Up Next" column** so the video stays full width. Click the dock/float button to detach it into a draggable, resizable window (auto-floats in Theater Mode, auto-hides in Fullscreen, zero iframe reload). On non-YouTube tabs, it falls back to Chrome's native Side Panel.
- **Brand-Matched Light, Dark & System Themes**: Derived from the logo palette (`#FC3548` → `#D33184` → `#CC5BDF`) and persisted via `chrome.storage.local`.
- **4 Focused Tabs**:
  - **Chat**: Grounded transcript RAG with quick prompt chips, markdown rendering, copy button, clickable `[04:12]` timestamp pills that seek the YouTube player, `Gemini` / `Qwen Local` badges, and clear history.
  - **Generate**: Toggles for Web Gap-Fill, Image Generation, and Force Local Qwen; animated multi-stage stepper with live logs; Open & Save buttons for `notes.pdf`, `lecture.pdf`, `notes.md`, and `image_prompts.md`.
  - **Library**: Searchable list of indexed lectures with thumbnails, quick chat switching, and direct file access.
  - **Settings**: Backend URL test, live health pills (API / Gemini / Qwen / CUDA / Chrome PDF / Search), theme switcher, and chunking/budget controls.
- **Automatic LLM Fallback**: Uses **Gemini (`gemini-3.1-flash-lite`)** first and automatically falls back to lazy-loaded **local Qwen (`Qwen/Qwen2.5-1.5B-Instruct`)** with a compact 6 GB-VRAM-safe section budget (`2600` chars).
- **Non-English & No-Caption Handling**: Prefers manual English → auto-generated English → YouTube auto-translated English (`xx->en`) → raw original language. If a video has no captions at all, the backend returns HTTP `422` and the UI displays *"This video has no captions available, so we can't process it."*
- **Publication-Grade PDFs**:
  - `notes.pdf`: A4 portrait textbook layout with brand cover page, clickable Table of Contents, definitions, formulas, code cards, callouts, `[Web Enrichment]` supplement, cheat sheet, quiz + answer key, embedded diagrams / styled **Visual Prompt Cards**, and `pypdf` bookmarks.
  - `lecture.pdf`: 16:9 landscape PPT-style slide deck (title, agenda, max 5-bullet concept slides, visual/code/formula panels, takeaway bar, web enrichment, cheat sheet, quiz + answers) with `pypdf` bookmarks.

---

## Quick Start (After Cloning)

### Prerequisites
- **Python 3.11+** (CUDA-enabled PyTorch recommended for local Qwen fallback; CPU also works for Gemini + embeddings)
- **Google Chrome** or **Microsoft Edge** (used headless for PDF export)
- **Git**

### 1. Clone and enter the repository
```powershell
git clone https://github.com/PrakharG8651/YTDigest.git
cd YTDigest
```

### 2. Create a virtual environment and install dependencies
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
pip install ddgs   # optional: improves DuckDuckGo web enrichment reliability
```

### 3. Download the local models (recommended)
The app uses two local HuggingFace models:

| Purpose | Model Repo ID | Approx. Size | Required? |
|---|---|---|---|
| **Local Embeddings (RAG)** | `sentence-transformers/all-MiniLM-L6-v2` | ~90 MB | Yes (also auto-downloads on first run) |
| **Local Fallback LLM** | `Qwen/Qwen2.5-1.5B-Instruct` | ~3.1 GB | Optional (needed if Gemini fails or for offline/local-only mode) |

**Option A — Automatic helper script (downloads both & writes the exact path into `.env`):**
```powershell
# Downloads into .\models\Qwen, caches all-MiniLM-L6-v2, and writes paths to .env
python download_models.py --write-env

# Or pick a custom folder (e.g. C:\AI Models\Qwen):
python download_models.py --qwen-dir "C:\AI Models\Qwen" --write-env

# Or skip Qwen if you only plan to use Gemini API:
python download_models.py --skip-qwen --write-env
```
The script automatically skips re-downloading if `config.json` already exists in the target folder and prints the exact `LOCAL_QWEN_PATH` it configured.

**Option B — Manual download with Hugging Face CLI:**
```powershell
pip install -U huggingface_hub
hf download Qwen/Qwen2.5-1.5B-Instruct --local-dir "C:\AI Models\Qwen"
```
Then copy the folder path you used into `LOCAL_QWEN_PATH` inside `.env` (for example, `LOCAL_QWEN_PATH=C:\AI Models\Qwen`).

### 4. Configure `.env`
Copy `.env.example` to `.env` (skipped automatically if you already ran `--write-env`):
```powershell
Copy-Item .env.example .env
```
Fill in your key and verify your local model path:
```env
GOOGLE_API_KEY=your_gemini_api_key_here
GEMINI_MODEL=gemini-3.1-flash-lite
GEMINI_IMAGE_MODEL=imagen-3.0-generate-002
LOCAL_QWEN_PATH=C:\AI Models\Qwen
LOCAL_EMBEDDING_MODEL=sentence-transformers/all-MiniLM-L6-v2
HOST=127.0.0.1
PORT=8765
```
> Leave `GOOGLE_API_KEY` empty only if you have downloaded local Qwen and want fully local mode. Never commit `.env`.

### 5. Start the backend

**Option A — Auto-start in the background with Docker (recommended):**
1. Open **Docker Desktop → Settings → General** and enable **"Start Docker Desktop when you sign in"**.
2. Run once:
   ```powershell
   .\start_docker.ps1         # CPU mode (~2.5 GB, fast Gemini + local embeddings)
   # or, for CUDA-accelerated local Qwen fallback on NVIDIA GPUs:
   .\start_docker.ps1 -Gpu    # GPU mode (~6-7 GB, requires Docker Desktop WSL2 + NVIDIA driver)
   ```
   The container uses `restart: unless-stopped`, so every time you restart your laptop and sign in, the backend starts automatically in the background on `http://127.0.0.1:8765`.
   - View logs: `.\start_docker.ps1 -Logs`
   - Stop it: `.\start_docker.ps1 -Down`
   - If your local Qwen folder is somewhere other than `C:\AI Models\Qwen`, set `QWEN_HOST_PATH` in your shell or `.env` before starting Compose.
   - Your `.env` is injected at runtime (never baked into the image), and `data/`, `outputs/`, and HuggingFace embeddings persist across restarts.

**Option B — Run directly on Windows (without Docker):**
```powershell
.\start_backend.ps1
```
Verify health at `http://127.0.0.1:8765/api/health` (check `gemini_configured`, `local_qwen_available`, `browser_available`, and `cuda_available`).

### 6. Load the Chrome Extension
1. Open `chrome://extensions/`
2. Enable **Developer mode** (top right)
3. Click **Load unpacked** and select the `extension` folder at the repo root
4. Pin the icon, open any captioned YouTube lecture, and click the toolbar icon, the bottom-right **YTDigest** pill, or press **`Alt+L`** to toggle the overlay over the "Up Next" column (falls back to Chrome's native Side Panel on non-YouTube tabs).

*(Optional: see [`docs/superpowers/plans/2026-12-23-docker-deployment.md`](docs/superpowers/plans/2026-12-23-docker-deployment.md) for the Docker backend deployment plan.)*

---

## Project Structure

```text
YTDigest/
  backend/
    config.py              # .env loader, settings persistence, Chrome/Edge binary detection
    schemas.py             # Pydantic models for API & pipeline
    transcript.py          # YouTube ID parser, oEmbed metadata, timestamped transcripts, NoCaptionsError
    vectorstore.py         # Lazy MiniLM embeddings, timestamp-mapped chunks, FAISS CRUD
    llm.py                 # Gemini primary + lazy local Qwen fallback + JSON extractor
    web_search.py          # Visual-gap regex detector + ddgs / DuckDuckGo HTML fallback
    images.py              # Gemini Imagen / multimodal image gen + image_prompts.md
    pdf_chrome.py          # A4 book HTML, 16:9 slide HTML, Chrome headless + pypdf bookmarks
    generator.py           # Chunk-budget map-reduce study material pipeline
    app.py                 # FastAPI server, async job manager, safe file serving
    assets/                # brand_logo.png embedded into PDF covers & title slides
  extension/
    manifest.json          # MV3 manifest (overlay resources, Alt+L shortcut, side panel fallback)
    background.js          # Toolbar/Alt+L toggle routing + tab-scoped YouTube message relay
    content.js             # Shadow-DOM docked/floating overlay, SPA detector & SEEK_VIDEO handler
    sidepanel.html         # 4-tab UI markup (reused in overlay iframe & native Side Panel)
    styles.css             # Light/Dark/System logo-matched design tokens & UI styles
    theme.js               # Theme persistence helper
    api.js                 # Backend HTTP client
    markdown.js            # Safe markdown renderer with clickable [MM:SS] pills
    app.js                 # UI controller + PANEL_READY iframe handshake
    icons/                 # icon16.png, icon48.png, icon128.png
  tests/                   # unittest suite covering backend, API, Docker config, & PDF smoke test
  Dockerfile               # python:3.11-slim + Chromium + fonts + CPU/CUDA torch arg
  docker-compose.yml       # Auto-starting backend (restart: unless-stopped)
  docker-compose.gpu.yml   # Optional NVIDIA GPU override for local Qwen fallback
  .dockerignore            # Keeps secrets, data, outputs, and extension out of Docker image
  download_models.py       # Downloads Qwen2.5-1.5B-Instruct & MiniLM and writes .env paths
  start_docker.ps1         # Docker launcher (-Gpu, -Logs, -Down)
  start_backend.ps1        # Local Windows FastAPI launcher (without Docker)
  requirements.txt         # Python dependencies
  .env.example             # Environment variable template
  logo.png                 # Master source logo
```

## Testing Checklist

```powershell
python -m unittest discover -s tests -v
Get-ChildItem extension\*.js | ForEach-Object { node --check $_.FullName }
```

## Troubleshooting

- **Backend offline in extension**: Start it with `.\start_docker.ps1` (or `.\start_backend.ps1`) and check **Settings → Test**.
- **`local_qwen_available: false` in `/api/health`**: Run `python download_models.py --write-env` or verify `LOCAL_QWEN_PATH` points to the folder containing `config.json` and `model.safetensors`.
- **No Gemini API key / quota hit**: The backend automatically falls back to local Qwen (`LOCAL_QWEN_PATH`) if available.
- **Chrome PDF export fails**: Ensure Google Chrome or Microsoft Edge is installed, or set `CHROME_PATH` in `.env`.
- **"This video has no captions available, so we can't process it."**: That video has captions disabled or missing on YouTube; try another video with captions enabled.
