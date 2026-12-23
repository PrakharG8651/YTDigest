"""Chunk-aware FAISS vector store with lazy local MiniLM embeddings and persistence."""

from __future__ import annotations

import bisect
import json
import threading
from pathlib import Path
from typing import Any

from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter

from .config import Settings, settings as default_settings
from .schemas import ChatMessage, Citation, TranscriptSegment, VideoMetadata, utc_now_iso
from .transcript import format_timestamp

_EMBEDDINGS_LOCK = threading.Lock()
_EMBEDDINGS_CACHE: dict[str, Any] = {}

OUTPUT_FILENAMES = ("notes.pdf", "lecture.pdf", "notes.md", "image_prompts.md", "study_package.json")


def _detect_device() -> str:
    try:
        import torch

        if torch.cuda.is_available():
            return "cuda"
    except Exception:
        pass
    return "cpu"


def get_embeddings(model_name: str | None = None, *, cfg: Settings | None = None) -> Any:
    """Return a lazily initialized singleton HuggingFaceEmbeddings instance."""
    active_cfg = cfg or default_settings
    target_model = model_name or active_cfg.local_embedding_model
    with _EMBEDDINGS_LOCK:
        cached = _EMBEDDINGS_CACHE.get(target_model)
        if cached is not None:
            return cached

        from langchain_huggingface import HuggingFaceEmbeddings

        device = _detect_device()
        embeddings = HuggingFaceEmbeddings(
            model_name=target_model,
            model_kwargs={"device": device},
            encode_kwargs={"normalize_embeddings": True},
        )
        _EMBEDDINGS_CACHE[target_model] = embeddings
        return embeddings


def build_timestamped_documents(
    video_id: str,
    segments: list[TranscriptSegment],
    chunk_size: int = 900,
    chunk_overlap: int = 180,
) -> list[Document]:
    """Split transcript segments into overlapping retrieval chunks with real start/end timestamps."""
    if not segments:
        return []

    spans: list[tuple[int, int, float, float]] = []
    starts: list[int] = []
    parts: list[str] = []
    cursor = 0

    for seg in segments:
        text = " ".join(seg.text.split()).strip()
        if not text:
            continue
        start_char = cursor
        end_char = start_char + len(text)
        seg_end = max(seg.start, seg.start + seg.duration)
        spans.append((start_char, end_char, seg.start, seg_end))
        starts.append(end_char)
        parts.append(text)
        cursor = end_char + 1  # account for joining space

    full_text = " ".join(parts)
    if not full_text.strip():
        return []

    safe_overlap = max(0, min(chunk_overlap, max(0, chunk_size - 50)))
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=max(100, chunk_size),
        chunk_overlap=safe_overlap,
        separators=["\n\n", "\n", ". ", "? ", "! ", "; ", " ", ""],
    )
    chunks = splitter.split_text(full_text)

    docs: list[Document] = []
    search_cursor = 0
    for idx, chunk in enumerate(chunks):
        chunk_clean = chunk.strip()
        if not chunk_clean:
            continue

        # Locate chunk in full_text while allowing backward match for overlap.
        probe_from = max(0, search_cursor - safe_overlap - 64)
        pos = full_text.find(chunk_clean, probe_from)
        if pos == -1:
            prefix = chunk_clean[: min(48, len(chunk_clean))]
            pos = full_text.find(prefix, probe_from)
        if pos == -1:
            pos = search_cursor

        chunk_end_char = min(len(full_text), pos + len(chunk_clean))
        search_cursor = max(search_cursor, pos + max(1, len(chunk_clean) // 3))

        first_idx = bisect.bisect_right(starts, pos)
        first_idx = min(first_idx, len(spans) - 1)
        last_idx = first_idx
        while last_idx + 1 < len(spans) and spans[last_idx + 1][0] < chunk_end_char:
            last_idx += 1

        start_time = round(spans[first_idx][2], 2)
        end_time = round(max(spans[last_idx][3], start_time), 2)

        docs.append(
            Document(
                page_content=chunk_clean,
                metadata={
                    "video_id": video_id,
                    "chunk_index": idx,
                    "start_time": start_time,
                    "end_time": end_time,
                    "timestamp_label": format_timestamp(start_time),
                },
            )
        )

    return docs


class VideoVectorStore:
    """Manages per-video FAISS indices, transcript segments, metadata, and chat history."""

    def __init__(self, cfg: Settings | None = None, embeddings: Any | None = None) -> None:
        self.cfg = cfg or default_settings
        self._injected_embeddings = embeddings
        self._lock = threading.Lock()
        self._index_cache: dict[str, tuple[float, Any]] = {}

    def _embeddings(self) -> Any:
        if self._injected_embeddings is not None:
            return self._injected_embeddings
        return get_embeddings(self.cfg.local_embedding_model, cfg=self.cfg)

    def video_dir(self, video_id: str) -> Path:
        return self.cfg.video_data_dir(video_id)

    def faiss_dir(self, video_id: str) -> Path:
        return self.video_dir(video_id) / "faiss_index"

    def metadata_path(self, video_id: str) -> Path:
        return self.video_dir(video_id) / "metadata.json"

    def segments_path(self, video_id: str) -> Path:
        return self.video_dir(video_id) / "segments.json"

    def chat_history_path(self, video_id: str) -> Path:
        return self.video_dir(video_id) / "chat_history.json"

    def exists(self, video_id: str) -> bool:
        return (self.faiss_dir(video_id) / "index.faiss").is_file() and self.metadata_path(video_id).is_file()

    def index_video(
        self,
        metadata: VideoMetadata,
        segments: list[TranscriptSegment],
    ) -> VideoMetadata:
        """Build and persist FAISS index, segments, and metadata for a video."""
        from langchain_community.vectorstores import FAISS

        video_id = metadata.video_id
        vdir = self.video_dir(video_id)
        fdir = self.faiss_dir(video_id)
        vdir.mkdir(parents=True, exist_ok=True)
        fdir.mkdir(parents=True, exist_ok=True)

        docs = build_timestamped_documents(
            video_id=video_id,
            segments=segments,
            chunk_size=self.cfg.retrieval_chunk_size,
            chunk_overlap=self.cfg.retrieval_chunk_overlap,
        )
        if not docs:
            raise ValueError(f"No text chunks could be created for video '{video_id}'.")

        store = FAISS.from_documents(docs, self._embeddings())
        store.save_local(str(fdir))

        updated_meta = metadata.model_copy(
            update={
                "segment_count": len(segments),
                "chunk_count": len(docs),
                "indexed_at": utc_now_iso(),
                "available_files": self.list_output_files(video_id),
            }
        )
        self.save_metadata(updated_meta)
        self.segments_path(video_id).write_text(
            json.dumps([s.model_dump() for s in segments], indent=2),
            encoding="utf-8",
        )

        # Ensure chat history file exists
        chat_path = self.chat_history_path(video_id)
        if not chat_path.is_file():
            chat_path.write_text("[]", encoding="utf-8")

        with self._lock:
            index_file = fdir / "index.faiss"
            mtime = index_file.stat().st_mtime if index_file.is_file() else 0.0
            self._index_cache[video_id] = (mtime, store)

        return updated_meta

    def load_store(self, video_id: str) -> Any:
        """Load the FAISS store for video_id (cached by index.faiss mtime)."""
        from langchain_community.vectorstores import FAISS

        fdir = self.faiss_dir(video_id)
        index_file = fdir / "index.faiss"
        if not index_file.is_file():
            raise FileNotFoundError(f"Video '{video_id}' has not been indexed yet.")

        mtime = index_file.stat().st_mtime
        with self._lock:
            cached = self._index_cache.get(video_id)
            if cached is not None and cached[0] == mtime:
                return cached[1]

        store = FAISS.load_local(
            str(fdir),
            self._embeddings(),
            allow_dangerous_deserialization=True,
        )
        with self._lock:
            self._index_cache[video_id] = (mtime, store)
        return store

    def similarity_search(self, video_id: str, query: str, k: int | None = None) -> list[Citation]:
        """Search the video's FAISS index and return timestamped Citation results."""
        store = self.load_store(video_id)
        top_k = k or self.cfg.retrieval_top_k
        results = store.similarity_search_with_score(query, k=top_k)

        citations: list[Citation] = []
        for doc, score in results:
            meta = doc.metadata or {}
            start_t = float(meta.get("start_time", 0.0) or 0.0)
            end_t = float(meta.get("end_time", start_t) or start_t)
            citations.append(
                Citation(
                    text=doc.page_content,
                    start_time=start_t,
                    end_time=end_t,
                    timestamp_label=str(meta.get("timestamp_label") or format_timestamp(start_t)),
                    score=round(float(score), 4),
                )
            )
        return citations

    def save_metadata(self, metadata: VideoMetadata) -> None:
        vdir = self.video_dir(metadata.video_id)
        vdir.mkdir(parents=True, exist_ok=True)
        self.metadata_path(metadata.video_id).write_text(
            json.dumps(metadata.model_dump(), indent=2),
            encoding="utf-8",
        )

    def load_metadata(self, video_id: str) -> VideoMetadata | None:
        path = self.metadata_path(video_id)
        if not path.is_file():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            meta = VideoMetadata.model_validate(data)
            meta.available_files = self.list_output_files(video_id)
            return meta
        except (OSError, ValueError, json.JSONDecodeError):
            return None

    def load_segments(self, video_id: str) -> list[TranscriptSegment]:
        path = self.segments_path(video_id)
        if not path.is_file():
            return []
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            return [TranscriptSegment.model_validate(item) for item in raw]
        except (OSError, ValueError, json.JSONDecodeError):
            return []

    def list_output_files(self, video_id: str) -> list[str]:
        out_dir = self.cfg.video_output_dir(video_id)
        if not out_dir.is_dir():
            return []
        files = [name for name in OUTPUT_FILENAMES if (out_dir / name).is_file()]
        return files

    def list_videos(self) -> list[VideoMetadata]:
        """Return all indexed videos ordered by most recently generated/indexed."""
        videos_root = self.cfg.videos_dir
        if not videos_root.is_dir():
            return []
        items: list[VideoMetadata] = []
        for child in videos_root.iterdir():
            if not child.is_dir():
                continue
            meta = self.load_metadata(child.name)
            if meta is not None:
                items.append(meta)
        items.sort(key=lambda m: (m.generated_at or m.indexed_at or ""), reverse=True)
        return items

    def get_chat_history(self, video_id: str) -> list[ChatMessage]:
        path = self.chat_history_path(video_id)
        if not path.is_file():
            return []
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            return [ChatMessage.model_validate(item) for item in raw]
        except (OSError, ValueError, json.JSONDecodeError):
            return []

    def append_chat_messages(self, video_id: str, messages: list[ChatMessage]) -> int:
        history = self.get_chat_history(video_id)
        history.extend(messages)
        # Keep the latest 100 messages to avoid unbounded JSON growth.
        if len(history) > 100:
            history = history[-100:]
        vdir = self.video_dir(video_id)
        vdir.mkdir(parents=True, exist_ok=True)
        self.chat_history_path(video_id).write_text(
            json.dumps([m.model_dump() for m in history], indent=2),
            encoding="utf-8",
        )
        return len(history)

    def clear_chat_history(self, video_id: str) -> None:
        vdir = self.video_dir(video_id)
        vdir.mkdir(parents=True, exist_ok=True)
        self.chat_history_path(video_id).write_text("[]", encoding="utf-8")
