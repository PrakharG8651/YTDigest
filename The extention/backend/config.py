"""Application configuration, .env loading, and persisted runtime settings."""

from __future__ import annotations

import json
import os
import shutil
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]

# Locate parent repo root when running inside `The extention/` or `.worktrees/<name>/`.
_PARENT_CANDIDATES: list[Path] = []
if len(PROJECT_ROOT.parents) >= 2 and PROJECT_ROOT.parent.name == ".worktrees":
    _PARENT_CANDIDATES.append(PROJECT_ROOT.parents[1])
elif PROJECT_ROOT.name.lower() in {"the extention", "the extension"}:
    _PARENT_CANDIDATES.append(PROJECT_ROOT.parent)

DEFAULT_CHROME_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]


def _parse_env_file(path: Path) -> None:
    """Load simple KEY=VALUE lines into os.environ without overwriting existing keys."""
    if not path.is_file():
        return
    try:
        raw = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return
    for line in raw.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, _, value = stripped.partition("=")
        key = key.strip()
        if not key:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        if key not in os.environ and value != "":
            os.environ[key] = value


def load_env_files() -> list[Path]:
    """Load .env from the worktree root first, then the parent repository root."""
    loaded: list[Path] = []
    candidates = [PROJECT_ROOT / ".env", *[p / ".env" for p in _PARENT_CANDIDATES]]
    for candidate in candidates:
        if candidate.is_file():
            _parse_env_file(candidate)
            loaded.append(candidate)
    return loaded


def find_browser_binary() -> str | None:
    """Locate an installed Chrome or Edge executable for headless PDF rendering."""
    env_override = os.environ.get("CHROME_PATH") or os.environ.get("BROWSER_PATH")
    if env_override and Path(env_override).is_file():
        return env_override

    for name in ("google-chrome", "chromium", "chromium-browser", "chrome", "msedge"):
        found = shutil.which(name)
        if found:
            return found

    for candidate in DEFAULT_CHROME_CANDIDATES:
        if Path(candidate).is_file():
            return candidate
    return None


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class Settings:
    """Central runtime configuration for the FastAPI backend and pipeline."""

    project_root: Path = field(default_factory=lambda: PROJECT_ROOT)
    data_dir: Path = field(default_factory=lambda: PROJECT_ROOT / "data")
    outputs_dir: Path = field(default_factory=lambda: PROJECT_ROOT / "outputs")

    google_api_key: str = ""
    gemini_model: str = "gemini-3.1-flash-lite"
    gemini_image_model: str = "imagen-3.0-generate-002"
    local_qwen_path: str = r"C:\AI Models\Qwen"
    local_embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"

    host: str = "127.0.0.1"
    port: int = 8765

    retrieval_chunk_size: int = 900
    retrieval_chunk_overlap: int = 180
    retrieval_top_k: int = 5
    gemini_section_char_budget: int = 9000
    qwen_section_char_budget: int = 2600
    qwen_max_new_tokens: int = 768

    web_search_enabled: bool = True
    image_gen_enabled: bool = True
    force_local_default: bool = False
    pdf_theme: str = "modern-academic"

    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)

    @property
    def videos_dir(self) -> Path:
        return self.data_dir / "videos"

    @property
    def settings_file(self) -> Path:
        return self.data_dir / "settings.json"

    @property
    def has_gemini_key(self) -> bool:
        key = (self.google_api_key or "").strip()
        return bool(key) and key != "your_gemini_api_key_here"

    @property
    def has_local_qwen(self) -> bool:
        path = Path(self.local_qwen_path)
        return path.is_dir() and (path / "config.json").is_file()

    def ensure_dirs(self) -> None:
        self.videos_dir.mkdir(parents=True, exist_ok=True)
        self.outputs_dir.mkdir(parents=True, exist_ok=True)

    def video_data_dir(self, video_id: str) -> Path:
        return self.videos_dir / video_id

    def video_output_dir(self, video_id: str) -> Path:
        return self.outputs_dir / video_id

    def public_dict(self) -> dict[str, Any]:
        """Return non-secret settings safe to expose over the API."""
        return {
            "gemini_configured": self.has_gemini_key,
            "gemini_model": self.gemini_model,
            "gemini_image_model": self.gemini_image_model,
            "local_qwen_path": self.local_qwen_path,
            "local_qwen_available": self.has_local_qwen,
            "local_embedding_model": self.local_embedding_model,
            "host": self.host,
            "port": self.port,
            "retrieval_chunk_size": self.retrieval_chunk_size,
            "retrieval_chunk_overlap": self.retrieval_chunk_overlap,
            "retrieval_top_k": self.retrieval_top_k,
            "gemini_section_char_budget": self.gemini_section_char_budget,
            "qwen_section_char_budget": self.qwen_section_char_budget,
            "web_search_enabled": self.web_search_enabled,
            "image_gen_enabled": self.image_gen_enabled,
            "force_local_default": self.force_local_default,
            "pdf_theme": self.pdf_theme,
        }

    def persist(self) -> None:
        """Persist non-secret user-configurable settings to disk."""
        self.ensure_dirs()
        payload = {
            "gemini_model": self.gemini_model,
            "gemini_image_model": self.gemini_image_model,
            "local_qwen_path": self.local_qwen_path,
            "local_embedding_model": self.local_embedding_model,
            "retrieval_chunk_size": self.retrieval_chunk_size,
            "retrieval_chunk_overlap": self.retrieval_chunk_overlap,
            "retrieval_top_k": self.retrieval_top_k,
            "gemini_section_char_budget": self.gemini_section_char_budget,
            "qwen_section_char_budget": self.qwen_section_char_budget,
            "web_search_enabled": self.web_search_enabled,
            "image_gen_enabled": self.image_gen_enabled,
            "force_local_default": self.force_local_default,
            "pdf_theme": self.pdf_theme,
        }
        with self._lock:
            self.settings_file.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    def apply_updates(self, updates: dict[str, Any], *, persist: bool = True) -> dict[str, Any]:
        """Apply validated runtime updates to editable settings fields."""
        int_bounds = {
            "retrieval_chunk_size": (250, 4000),
            "retrieval_chunk_overlap": (0, 1000),
            "retrieval_top_k": (1, 15),
            "gemini_section_char_budget": (1500, 24000),
            "qwen_section_char_budget": (800, 8000),
        }
        bool_fields = {"web_search_enabled", "image_gen_enabled", "force_local_default"}
        str_fields = {
            "gemini_model",
            "gemini_image_model",
            "local_qwen_path",
            "local_embedding_model",
            "pdf_theme",
        }
        with self._lock:
            for key, value in updates.items():
                if value is None:
                    continue
                if key in int_bounds:
                    low, high = int_bounds[key]
                    coerced = max(low, min(high, int(value)))
                    setattr(self, key, coerced)
                elif key in bool_fields:
                    setattr(self, key, bool(value))
                elif key in str_fields and isinstance(value, str) and value.strip():
                    setattr(self, key, value.strip())

            # Keep overlap strictly smaller than chunk size.
            if self.retrieval_chunk_overlap >= self.retrieval_chunk_size:
                self.retrieval_chunk_overlap = max(0, self.retrieval_chunk_size // 5)

        if persist:
            self.persist()
        return self.public_dict()

    def load_persisted(self) -> None:
        """Overlay persisted settings.json if present."""
        if not self.settings_file.is_file():
            return
        try:
            data = json.loads(self.settings_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if isinstance(data, dict):
            self.apply_updates(data, persist=False)


def build_settings() -> Settings:
    """Create a Settings instance initialized from .env, environment, and settings.json."""
    load_env_files()
    cfg = Settings(
        google_api_key=os.environ.get("GOOGLE_API_KEY", "").strip(),
        gemini_model=os.environ.get("GEMINI_MODEL", "gemini-3.1-flash-lite").strip() or "gemini-3.1-flash-lite",
        gemini_image_model=os.environ.get("GEMINI_IMAGE_MODEL", "imagen-3.0-generate-002").strip()
        or "imagen-3.0-generate-002",
        local_qwen_path=os.environ.get("LOCAL_QWEN_PATH", r"C:\AI Models\Qwen").strip() or r"C:\AI Models\Qwen",
        local_embedding_model=os.environ.get(
            "LOCAL_EMBEDDING_MODEL", "sentence-transformers/all-MiniLM-L6-v2"
        ).strip()
        or "sentence-transformers/all-MiniLM-L6-v2",
        host=os.environ.get("HOST", "127.0.0.1").strip() or "127.0.0.1",
        port=_env_int("PORT", 8765),
        retrieval_chunk_size=_env_int("RETRIEVAL_CHUNK_SIZE", 900),
        retrieval_chunk_overlap=_env_int("RETRIEVAL_CHUNK_OVERLAP", 180),
        retrieval_top_k=_env_int("RETRIEVAL_TOP_K", 5),
        gemini_section_char_budget=_env_int("GEMINI_SECTION_CHAR_BUDGET", 9000),
        qwen_section_char_budget=_env_int("QWEN_SECTION_CHAR_BUDGET", 2600),
        qwen_max_new_tokens=_env_int("QWEN_MAX_NEW_TOKENS", 768),
        web_search_enabled=_env_bool("WEB_SEARCH_ENABLED", True),
        image_gen_enabled=_env_bool("IMAGE_GEN_ENABLED", True),
        force_local_default=_env_bool("FORCE_LOCAL_DEFAULT", False),
    )
    cfg.load_persisted()
    return cfg


settings = build_settings()
