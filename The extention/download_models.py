"""Download local fallback LLM (Qwen2.5-1.5B-Instruct) and MiniLM embedding model.

Usage:
    python download_models.py
    python download_models.py --qwen-dir "C:\\AI Models\\Qwen" --write-env
    python download_models.py --skip-qwen
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

DEFAULT_QWEN_REPO = "Qwen/Qwen2.5-1.5B-Instruct"
DEFAULT_EMBEDDING_REPO = "sentence-transformers/all-MiniLM-L6-v2"
PROJECT_ROOT = Path(__file__).resolve().parent
DEFAULT_QWEN_DIR = PROJECT_ROOT / "models" / "Qwen"


def update_env_key(env_path: Path, key: str, value: str) -> None:
    """Create or update a single KEY=VALUE entry in .env without touching other keys."""
    lines: list[str] = []
    if env_path.is_file():
        lines = env_path.read_text(encoding="utf-8", errors="ignore").splitlines()
    elif (env_path.parent / ".env.example").is_file():
        lines = (env_path.parent / ".env.example").read_text(encoding="utf-8", errors="ignore").splitlines()

    prefix = f"{key}="
    updated = False
    new_lines: list[str] = []
    for line in lines:
        if line.strip().startswith(prefix):
            new_lines.append(f"{key}={value}")
            updated = True
        else:
            new_lines.append(line)

    if not updated:
        if new_lines and new_lines[-1].strip():
            new_lines.append("")
        new_lines.append(f"{key}={value}")

    env_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")


def download_qwen(repo_id: str, target_dir: Path, *, force: bool = False) -> Path:
    """Download Qwen model files into target_dir (skips if config.json already exists)."""
    resolved = target_dir.expanduser().resolve()
    if not force and (resolved / "config.json").is_file():
        print(f"[Qwen] Already present at: {resolved}")
        return resolved

    try:
        from huggingface_hub import snapshot_download
    except ImportError as exc:
        raise RuntimeError(
            "huggingface_hub is not installed. Run: pip install -r requirements.txt"
        ) from exc

    resolved.mkdir(parents=True, exist_ok=True)
    print(f"[Qwen] Downloading {repo_id} -> {resolved} (~3.1 GB)...")
    snapshot_download(
        repo_id=repo_id,
        local_dir=str(resolved),
        local_dir_use_symlinks=False,
    )
    print(f"[Qwen] Ready at: {resolved}")
    return resolved


def download_embeddings(repo_id: str) -> str:
    """Pre-cache the sentence-transformers embedding model locally."""
    try:
        from sentence_transformers import SentenceTransformer
    except ImportError as exc:
        raise RuntimeError(
            "sentence-transformers is not installed. Run: pip install -r requirements.txt"
        ) from exc

    print(f"[Embeddings] Caching {repo_id} (~90 MB)...")
    model = SentenceTransformer(repo_id, device="cpu")
    _ = model.encode(["health check"], normalize_embeddings=True)
    print(f"[Embeddings] Ready: {repo_id}")
    return repo_id


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Download local Qwen and MiniLM models and optionally update .env paths."
    )
    parser.add_argument("--qwen-repo", default=DEFAULT_QWEN_REPO, help="HuggingFace repo ID for local LLM.")
    parser.add_argument(
        "--qwen-dir",
        type=Path,
        default=DEFAULT_QWEN_DIR,
        help="Destination folder for the Qwen model (default: ./models/Qwen).",
    )
    parser.add_argument("--embedding-repo", default=DEFAULT_EMBEDDING_REPO, help="HuggingFace embedding repo ID.")
    parser.add_argument("--skip-qwen", action="store_true", help="Skip downloading the Qwen fallback LLM.")
    parser.add_argument("--skip-embeddings", action="store_true", help="Skip caching the embedding model.")
    parser.add_argument("--force", action="store_true", help="Re-download even if config.json already exists.")
    parser.add_argument(
        "--write-env",
        action="store_true",
        help="Write the resolved LOCAL_QWEN_PATH and LOCAL_EMBEDDING_MODEL into .env.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    env_path = PROJECT_ROOT / ".env"

    qwen_path: Path | None = None
    if not args.skip_qwen:
        qwen_path = download_qwen(args.qwen_repo, args.qwen_dir, force=args.force)

    emb_repo: str | None = None
    if not args.skip_embeddings:
        emb_repo = download_embeddings(args.embedding_repo)

    if args.write_env:
        if qwen_path is not None:
            update_env_key(env_path, "LOCAL_QWEN_PATH", str(qwen_path))
        if emb_repo is not None:
            update_env_key(env_path, "LOCAL_EMBEDDING_MODEL", emb_repo)
        print(f"[env] Updated {env_path}")

    print("\nSummary:")
    if qwen_path is not None:
        print(f"  LOCAL_QWEN_PATH={qwen_path}")
    if emb_repo is not None:
        print(f"  LOCAL_EMBEDDING_MODEL={emb_repo}")
    if not args.write_env:
        print("\nTip: Re-run with --write-env or copy the values above into your .env file.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
