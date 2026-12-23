# Docker Deployment Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Containerize the Approach A FastAPI backend inside `The extention/` so it runs reproducibly in Docker Desktop (Windows + WSL2) on `http://127.0.0.1:8765`, while the Chrome Side Panel (`The extention/extension/`) stays loaded unpacked in Chrome with zero changes.

**Architecture:** One backend container runs `uvicorn backend.app:app` bound to `0.0.0.0:8765`, published strictly to `127.0.0.1:8765:8765` on the Windows host. Headless PDF rendering uses Debian `chromium` + system fonts inside the image (reusing `find_browser_binary()` and the existing `--no-sandbox` / `--disable-dev-shm-usage` flags in `backend/pdf_chrome.py`). Persistent bind mounts preserve `data/` (FAISS indexes, chat history), `outputs/` (`notes.md`, `notes.pdf`, `lecture.pdf`), a named volume caches HuggingFace weights (`all-MiniLM-L6-v2`), and `C:\AI Models\Qwen` mounts read-only at `/models/qwen`. An optional GPU override enables NVIDIA CUDA passthrough for the RTX 3050 6 GB Laptop GPU when running local Qwen fallback inside Docker.

**Tech Stack:** Docker Desktop 29.9.3 (WSL2 backend), Docker Compose v2, `python:3.11-slim`, Debian `chromium`, FastAPI/Uvicorn, `sentence-transformers/all-MiniLM-L6-v2`, FAISS CPU, optional `nvidia-container-toolkit` GPU override.

**Spec:** User request to consolidate Approach A into `The extention/` and deploy the backend start flow on Docker.

## Global Constraints

- Project root: `The extention/` (exact folder name requested by user).
- Host port binding: `127.0.0.1:8765:8765` (container binds `0.0.0.0:8765`; never expose `0.0.0.0:8765` publicly on host).
- Secrets: `.env` (`GOOGLE_API_KEY`) must NEVER be baked into the Docker image; enforce in `.dockerignore` and load at runtime via `env_file`.
- Existing user data: bind-mount `./data:/app/data` and `./outputs:/app/outputs` so existing videos (`etnLX7m2MiA`, `U3rGOTxwXAI`) remain immediately available.
- Local Qwen model: mount host `C:\AI Models\Qwen` read-only to `/models/qwen` and set `LOCAL_QWEN_PATH=/models/qwen` inside container.
- VRAM safety: keep `QWEN_SECTION_CHAR_BUDGET=2600` for the RTX 3050 6 GB Laptop GPU.
- PDF engine: reuse `backend/pdf_chrome.py` as-is (already passes `--no-sandbox`, `--disable-dev-shm-usage`, and checks `CHROME_PATH` / `chromium`).
- Browser extension: stays unpacked in Chrome (`The extention/extension/`); no extension rebuild required.

## Review Focus

- **`.env` leak into build context or image:** `.dockerignore` must exclude `.env`, `.env.*` (except `.env.example`), `data/`, `outputs/`, `tests/`, `.git/`, and `extension/` so secrets and heavy local state never enter Docker layers.
- **Host vs container `LOCAL_QWEN_PATH`:** `.env` currently holds Windows path `C:\AI Models\Qwen`; Docker Compose `environment:` MUST override `LOCAL_QWEN_PATH=/models/qwen` (and `HOST=0.0.0.0`) because `config.py` never overwrites existing `os.environ` values when loading `.env`.
- **Chromium crash in small `/dev/shm`:** Compose should set `shm_size: "1gb"` (on top of `--disable-dev-shm-usage`) so large lecture PDFs with embedded base64 images render reliably.
- **Missing fonts in `python:3.11-slim`:** Install `fonts-liberation`, `fonts-dejavu-core`, and `fonts-noto-color-emoji` alongside `chromium` so `notes.pdf` / `lecture.pdf` typography and symbols don't render as tofu boxes.
- **Re-downloading HuggingFace weights on every restart:** Mount a named volume (`hf_cache:/home/appuser/.cache/huggingface`) and set `HF_HOME=/home/appuser/.cache/huggingface` so `all-MiniLM-L6-v2` downloads once.
- **Windows bind-mount path for Qwen containing spaces:** Quote or configure `QWEN_HOST_PATH` cleanly in Compose (default `C:/AI Models/Qwen`, forward slashes for Docker Desktop WSL2).
- **Non-root writable volumes:** Run container as a dedicated user (`appuser`, UID 1000) or verify write permissions on `/app/data`, `/app/outputs`, and `/home/appuser/.cache/huggingface` (note: Docker Desktop Windows bind mounts allow read/write for non-root UID 1000, and `tmp` works for Chromium profile).

---

## File Structure

| File | Responsibility |
|---|---|
| `The extention/.dockerignore` | Exclude `.env`, `data/`, `outputs/`, `extension/`, `__pycache__/`, `.git/`, `sample.ipynb`, `logo.png` from Docker build context. |
| `The extention/Dockerfile` | Multi-layer `python:3.11-slim` image with `chromium`, fonts, `ddgs`, CPU PyTorch + `requirements.txt`, `backend/` code, non-root `appuser`, `HEALTHCHECK`, and `uvicorn` entrypoint on `0.0.0.0:8765`. |
| `The extention/docker-compose.yml` | Primary Compose config: builds backend, publishes `127.0.0.1:8765:8765`, loads `.env`, overrides `HOST=0.0.0.0`, `LOCAL_QWEN_PATH=/models/qwen`, `CHROME_PATH=/usr/bin/chromium`, mounts `./data`, `./outputs`, `C:/AI Models/Qwen` (read-only), and `hf_cache`. |
| `The extention/docker-compose.gpu.yml` | Optional override for NVIDIA CUDA passthrough (`build.args.TORCH_INDEX=cu124`, `deploy.resources.reservations.devices` for 1 NVIDIA GPU). |
| `The extention/start_docker.ps1` | One-command Windows helper: checks Docker daemon, runs `docker compose up -d --build` (with `-Gpu` switch), waits for `/api/health`, prints URLs & logs command. |
| `The extention/tests/test_docker_config.py` | Static unit tests validating `.dockerignore` blocks `.env`, `Dockerfile` installs `chromium` & sets `CHROME_PATH`, and Compose maps `127.0.0.1:8765:8765` and overrides `LOCAL_QWEN_PATH`. |
| `The extention/README.md` | Add concise "Run with Docker" section alongside local PowerShell startup. |

---

### Task 1: Add `.dockerignore` and verify build context hygiene

**Files:**
- Create: `The extention/.dockerignore`
- Test: `The extention/tests/test_docker_config.py`

**Interfaces:**
- Produces: `.dockerignore` covering `.env`, `.env.*`, `!.env.example`, `data/`, `outputs/`, `extension/`, `docs/`, `tests/`, `__pycache__/`, `*.pyc`, `.git/`, `sample.ipynb`, `*.md` (except none needed in runtime image).

- [ ] **Step 1: Write failing static test `test_dockerignore_excludes_secrets_and_state` in `The extention/tests/test_docker_config.py`**
  Assert `.dockerignore` exists and contains entries blocking `.env`, `data/`, `outputs/`, and `extension/`.
- [ ] **Step 2: Run test to verify it fails**
  Run: `python -m unittest tests.test_docker_config -v` (from `The extention/`)
  Expected: FAIL (`AssertionError: .dockerignore missing`).
- [ ] **Step 3: Create `The extention/.dockerignore`**
  Include secrets, runtime state, browser extension files, notebooks, docs, tests, and Python caches.
- [ ] **Step 4: Re-run `test_docker_config` to verify pass**
  Expected: PASS.
- [ ] **Step 5: Commit**
  `git add "The extention/.dockerignore" "The extention/tests/test_docker_config.py"`
  `git commit -m "chore(docker): add .dockerignore and config test scaffold"`

---

### Task 2: Author `Dockerfile` (with Chromium, fonts, `ddgs`, and CPU/CUDA arg)

**Files:**
- Create: `The extention/Dockerfile`
- Modify: `The extention/tests/test_docker_config.py`

**Interfaces:**
- Build args: `TORCH_INDEX_URL` (default `https://download.pytorch.org/whl/cpu`; GPU override passes `https://download.pytorch.org/whl/cu124`).
- Env defaults: `PYTHONDONTWRITEBYTECODE=1`, `PYTHONUNBUFFERED=1`, `HOST=0.0.0.0`, `PORT=8765`, `CHROME_PATH=/usr/bin/chromium`, `LOCAL_QWEN_PATH=/models/qwen`, `HF_HOME=/home/appuser/.cache/huggingface`.
- Runtime command: `uvicorn backend.app:app --host 0.0.0.0 --port 8765`.
- Healthcheck: Python `urllib.request.urlopen("http://127.0.0.1:8765/api/health", timeout=5)` every 30s (`start_period=20s`).

- [ ] **Step 1: Add failing test `test_dockerfile_configures_chromium_and_nonroot_user`**
  Assert `Dockerfile` installs `chromium`, `fonts-liberation`, `fonts-dejavu-core`, sets `CHROME_PATH=/usr/bin/chromium`, creates non-root `USER appuser`, defines `HEALTHCHECK`, and binds `uvicorn` to `0.0.0.0`.
- [ ] **Step 2: Run test to verify it fails**
  Expected: FAIL.
- [ ] **Step 3: Write `The extention/Dockerfile`**
  - Base `python:3.11-slim`.
  - Apt install `chromium`, `fonts-liberation`, `fonts-dejavu-core`, `fonts-noto-color-emoji`, `libgomp1` (required by FAISS), with `--no-install-recommends` and apt list cleanup.
  - Install `torch` from `ARG TORCH_INDEX_URL` first (avoids pulling huge CUDA wheels on CPU builds), then `requirements.txt` + `ddgs`.
  - Copy `backend/` and create `/app/data`, `/app/outputs`, `/home/appuser/.cache/huggingface` owned by `appuser`.
  - Switch to `USER appuser`, `EXPOSE 8765`, `HEALTHCHECK`, `CMD`.
- [ ] **Step 4: Re-run `test_docker_config` to verify pass**
  Expected: PASS.
- [ ] **Step 5: Commit**
  `git add "The extention/Dockerfile" "The extention/tests/test_docker_config.py"`
  `git commit -m "feat(docker): add slim backend Dockerfile with Chromium and fonts"`

---

### Task 3: Author `docker-compose.yml`, optional `docker-compose.gpu.yml`, and `start_docker.ps1`

**Files:**
- Create: `The extention/docker-compose.yml`
- Create: `The extention/docker-compose.gpu.yml`
- Create: `The extention/start_docker.ps1`
- Modify: `The extention/tests/test_docker_config.py`

**Interfaces:**
- Service name: `backend`, container name: `lecturelens-backend`.
- Port mapping: `"127.0.0.1:8765:8765"`.
- Env file: `./.env` (with `required: false` if running Qwen-only).
- Environment overrides: `HOST=0.0.0.0`, `PORT=8765`, `LOCAL_QWEN_PATH=/models/qwen`, `CHROME_PATH=/usr/bin/chromium`, `QWEN_SECTION_CHAR_BUDGET=2600`.
- Volumes: `./data:/app/data`, `./outputs:/app/outputs`, `${QWEN_HOST_PATH:-C:/AI Models/Qwen}:/models/qwen:ro`, `hf_cache:/home/appuser/.cache/huggingface`.
- `shm_size: "1gb"`, `restart: unless-stopped`.
- `docker-compose.gpu.yml`: sets `build.args.TORCH_INDEX_URL=https://download.pytorch.org/whl/cu124` and reserves 1 NVIDIA GPU (`driver: nvidia`, `capabilities: [gpu]`).
- `start_docker.ps1`: supports `-Gpu` and `-Down` flags, verifies Docker daemon is running, calls `docker compose up -d --build`, polls `http://127.0.0.1:8765/api/health`.

- [ ] **Step 1: Add failing test `test_compose_binds_localhost_and_overrides_linux_paths`**
  Assert `docker-compose.yml` maps `127.0.0.1:8765:8765`, overrides `LOCAL_QWEN_PATH=/models/qwen` and `HOST=0.0.0.0`, mounts `./data:/app/data`, `./outputs:/app/outputs`, and `hf_cache`, and sets `shm_size`.
- [ ] **Step 2: Run test to verify it fails**
  Expected: FAIL.
- [ ] **Step 3: Create `docker-compose.yml`, `docker-compose.gpu.yml`, and `start_docker.ps1`**
- [ ] **Step 4: Re-run full unit tests (`python -m unittest discover -s tests -v`)**
  Expected: all existing 16 tests + new `test_docker_config` tests PASS.
- [ ] **Step 5: Commit**
  `git add "The extention/docker-compose.yml" "The extention/docker-compose.gpu.yml" "The extention/start_docker.ps1" "The extention/tests/test_docker_config.py"`
  `git commit -m "feat(docker): add Compose configs (CPU + GPU override) and startup script"`

---

### Task 4: Update `README.md` and run live Docker smoke test

**Files:**
- Modify: `The extention/README.md`

- [ ] **Step 1: Document Docker setup (CPU default, optional GPU mode, stopping, logs, backup of `data/` & `outputs/`, and keeping `extension/` unpacked in Chrome)**
- [ ] **Step 2: Build and start container (requires Docker Desktop running outside sandbox)**
  Run: `cd "The extention"; .\start_docker.ps1`
  Expected: `/api/health` returns `status: "ok"`, `browser_available: true`, `gemini_configured: true`, `local_qwen_available: true`.
- [ ] **Step 3: Smoke-test library + PDF rendering inside container**
  - `GET http://127.0.0.1:8765/api/videos` lists `etnLX7m2MiA` and `U3rGOTxwXAI`.
  - Run a quick Chromium PDF export check inside the container:
    `docker exec lecturelens-backend python -c "from pathlib import Path; from backend.pdf_chrome import render_html_to_pdf; p=render_html_to_pdf('<h1>Docker PDF OK</h1>', Path('/tmp/test.pdf')); print(p.stat().st_size)"`
  Expected: non-zero byte count (> 500).
- [ ] **Step 4: Verify `.env` is NOT inside the image**
  Run: `docker exec lecturelens-backend ls -la /app`
  Expected: NO `.env` file present inside `/app` (only injected as runtime env vars).
- [ ] **Step 5: Commit README update**
  `git add "The extention/README.md"`
  `git commit -m "docs(docker): document Docker deployment and GPU/CPU startup"`

---

## Self-Review Summary

- **Spec coverage:** Covers containerizing the backend start flow, preserving Approach A data/outputs, Gemini API key security, local Qwen read-only mount, RTX 3050 6 GB GPU optional override, and keeping Chrome extension unpacked without changes.
- **No unnecessary code changes:** `backend/pdf_chrome.py` already passes `--no-sandbox` and `--disable-dev-shm-usage`, and `backend/config.py` already respects `CHROME_PATH`, `HOST`, `PORT`, and `LOCAL_QWEN_PATH` env overrides before loading `.env` — zero backend refactors needed!
- **One tradeoff to keep in mind:** CPU Docker image is ~2.5 GB and fast to build (recommended if you mostly use Gemini + `all-MiniLM-L6-v2` embeddings). The GPU image (`-Gpu`) is larger (~6–7 GB) and only needed if you want Qwen 1.5B fallback running fast on CUDA inside Docker.
