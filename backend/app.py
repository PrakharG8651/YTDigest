"""FastAPI backend server for YouTube Lecture Notes Maker (Approach A)."""

from __future__ import annotations

import mimetypes
import re
import threading
import uuid
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from . import __version__
from .config import Settings, find_browser_binary, settings as default_settings
from .generator import StudyMaterialGenerator
from .llm import LLMGateway
from .schemas import (
    ChatHistoryResponse,
    ChatMessage,
    ChatRequest,
    ChatResponse,
    GenerateRequest,
    GenerateStartResponse,
    HealthResponse,
    IndexRequest,
    IndexResponse,
    JobStage,
    JobStatus,
    LibraryResponse,
    SettingsUpdateRequest,
    utc_now_iso,
)
from .transcript import (
    NoCaptionsError,
    compute_duration_seconds,
    extract_video_id,
    fetch_transcript,
    fetch_video_metadata,
)
from .vectorstore import VideoVectorStore
from .web_search import is_ddgs_available

_SAFE_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,64}$")
_SAFE_FILENAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,120}$")

DEFAULT_STAGES = [
    ("segmenting", "Segmenting transcript"),
    ("chapters", "Extracting chapters"),
    ("web_search", "Filling visual gaps"),
    ("synthesizing", "Synthesizing study guide"),
    ("visuals", "Visuals & prompt cards"),
    ("pdf", "Rendering PDFs"),
]


class JobManager:
    """Thread-safe in-memory tracker for background generation jobs."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._jobs: dict[str, JobStatus] = {}

    def create(self, video_id: str) -> JobStatus:
        job_id = uuid.uuid4().hex[:12]
        job = JobStatus(
            job_id=job_id,
            video_id=video_id,
            status="queued",
            progress=0,
            current_stage="queued",
            message="Queued for generation...",
            stages=[JobStage(key=k, label=lbl, status="pending") for k, lbl in DEFAULT_STAGES],
        )
        with self._lock:
            self._jobs[job_id] = job
        return job.model_copy(deep=True)

    def get(self, job_id: str) -> JobStatus | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return job.model_copy(deep=True) if job is not None else None

    def mark_running(self, job_id: str) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            job.status = "running"
            job.updated_at = utc_now_iso()

    def update_progress(self, job_id: str, stage_key: str, _label: str, pct: int, message: str) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            job.status = "running"
            job.progress = max(job.progress, min(99 if stage_key != "done" else 100, pct))
            job.current_stage = stage_key
            job.message = message
            job.updated_at = utc_now_iso()
            if not job.logs or job.logs[-1] != message:
                job.logs.append(message)
                if len(job.logs) > 80:
                    job.logs = job.logs[-80:]

            seen_active = False
            for st in job.stages:
                if stage_key == "done":
                    st.status = "done"
                elif st.key == stage_key:
                    st.status = "active"
                    seen_active = True
                elif not seen_active:
                    st.status = "done"
                else:
                    st.status = "pending"

    def mark_completed(
        self,
        job_id: str,
        *,
        model_used: str,
        files: dict[str, str],
        stats: dict[str, Any],
    ) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            job.status = "completed"
            job.progress = 100
            job.current_stage = "done"
            job.model_used = model_used
            job.files = files
            job.stats = stats
            job.message = f"Completed with {model_used}!"
            job.updated_at = utc_now_iso()
            for st in job.stages:
                st.status = "done"
            job.logs.append(job.message)

    def mark_failed(self, job_id: str, error: str) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            job.status = "failed"
            job.error = error
            job.message = f"Generation failed: {error}"
            job.updated_at = utc_now_iso()
            for st in job.stages:
                if st.status == "active":
                    st.status = "error"
            job.logs.append(job.message)


def _validate_video_id(video_id: str) -> str:
    if not _SAFE_VIDEO_ID_RE.match(video_id or ""):
        raise HTTPException(status_code=400, detail="Invalid video_id format.")
    return video_id


def _detect_cuda() -> tuple[bool, str | None]:
    try:
        import torch

        if torch.cuda.is_available():
            return True, torch.cuda.get_device_name(0)
    except Exception:
        pass
    return False, None


def create_app(
    cfg: Settings | None = None,
    *,
    vectorstore: VideoVectorStore | None = None,
    llm: LLMGateway | None = None,
    generator: StudyMaterialGenerator | None = None,
    transcript_fetcher: Any | None = None,
    metadata_fetcher: Any | None = None,
) -> FastAPI:
    """Create and configure the FastAPI application (supports DI for clean unit tests)."""
    active_cfg = cfg or default_settings
    active_cfg.ensure_dirs()

    store = vectorstore or VideoVectorStore(active_cfg)
    gateway = llm or LLMGateway(active_cfg)
    study_gen = generator or StudyMaterialGenerator(active_cfg, llm=gateway)
    jobs = JobManager()

    fetch_transcript_fn = transcript_fetcher or fetch_transcript
    fetch_metadata_fn = metadata_fetcher or fetch_video_metadata

    app = FastAPI(
        title="YouTube Lecture Notes Maker API",
        version=__version__,
        description="Local FastAPI backend for transcript RAG chat, study notes, slide decks, and Chrome headless PDFs.",
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=r"^(chrome-extension://.*|http://localhost(:\d+)?|http://127\.0\.0\.1(:\d+)?)$",
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # ------------------------------------------------------------------
    # Health & Settings
    # ------------------------------------------------------------------

    @app.get("/api/health", response_model=HealthResponse)
    def health() -> HealthResponse:
        cuda_ok, cuda_name = _detect_cuda()
        chrome_bin = find_browser_binary()
        return HealthResponse(
            status="ok",
            version=__version__,
            gemini_configured=active_cfg.has_gemini_key,
            gemini_model=active_cfg.gemini_model,
            local_qwen_available=active_cfg.has_local_qwen,
            local_qwen_path=active_cfg.local_qwen_path,
            cuda_available=cuda_ok,
            cuda_device=cuda_name,
            chrome_pdf_available=bool(chrome_bin),
            chrome_binary=chrome_bin,
            ddgs_available=is_ddgs_available(),
            indexed_videos=len(store.list_videos()),
            embedding_model=active_cfg.local_embedding_model,
        )

    @app.get("/api/settings")
    def get_settings() -> dict[str, Any]:
        return active_cfg.public_dict()

    @app.post("/api/settings")
    def update_settings(payload: SettingsUpdateRequest) -> dict[str, Any]:
        updates = payload.model_dump(exclude_none=True)
        return active_cfg.apply_updates(updates, persist=True)

    # ------------------------------------------------------------------
    # Library & Indexing
    # ------------------------------------------------------------------

    @app.get("/api/videos", response_model=LibraryResponse)
    def list_videos() -> LibraryResponse:
        return LibraryResponse(videos=store.list_videos())

    @app.post("/api/videos/index", response_model=IndexResponse)
    def index_video(payload: IndexRequest) -> IndexResponse:
        try:
            video_id = extract_video_id(payload.url)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        if not payload.force_reindex and store.exists(video_id):
            existing = store.load_metadata(video_id)
            if existing is not None:
                return IndexResponse(
                    video_id=video_id,
                    metadata=existing,
                    already_indexed=True,
                    message="Loaded existing FAISS index from cache.",
                )

        try:
            metadata = fetch_metadata_fn(video_id)
            segments, language = fetch_transcript_fn(video_id, languages=payload.languages)
        except NoCaptionsError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        metadata.language = language
        metadata.duration_seconds = round(compute_duration_seconds(segments), 2)

        try:
            saved_meta = store.index_video(metadata, segments)
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Failed to build FAISS index: {exc}") from exc

        return IndexResponse(
            video_id=video_id,
            metadata=saved_meta,
            already_indexed=False,
            message=f"Indexed {saved_meta.chunk_count} timestamped chunks.",
        )

    # ------------------------------------------------------------------
    # Async Study Notes & Slides Generation
    # ------------------------------------------------------------------

    @app.post("/api/videos/{video_id}/generate", response_model=GenerateStartResponse)
    def start_generation(video_id: str, payload: GenerateRequest) -> GenerateStartResponse:
        _validate_video_id(video_id)
        metadata = store.load_metadata(video_id)
        if metadata is None:
            raise HTTPException(status_code=404, detail=f"Video '{video_id}' is not indexed yet. Call /api/videos/index first.")
        segments = store.load_segments(video_id)
        if not segments:
            raise HTTPException(status_code=404, detail=f"Transcript segments missing for video '{video_id}'.")

        job = jobs.create(video_id)

        def _worker() -> None:
            jobs.mark_running(job.job_id)
            try:
                def _on_progress(stage_key: str, label: str, pct: int, msg: str) -> None:
                    jobs.update_progress(job.job_id, stage_key, label, pct, msg)

                pkg, file_paths = study_gen.generate(
                    metadata,
                    segments,
                    include_web_search=payload.include_web_search,
                    include_images=payload.include_images,
                    force_local=payload.force_local,
                    pdf_theme=payload.pdf_theme,
                    render_pdfs=True,
                    on_progress=_on_progress,
                )

                # Update metadata with generation timestamp & available files.
                refreshed_files = store.list_output_files(video_id)
                updated_meta = metadata.model_copy(
                    update={
                        "generated_at": pkg.generated_at,
                        "last_model_used": pkg.model_used,
                        "available_files": refreshed_files,
                    }
                )
                store.save_metadata(updated_meta)

                download_urls = {
                    name: f"/api/videos/{video_id}/files/{name}"
                    for name in file_paths.keys()
                }
                jobs.mark_completed(
                    job.job_id,
                    model_used=pkg.model_used,
                    files=download_urls,
                    stats={
                        "chapters": len(pkg.chapters),
                        "slides": len(pkg.slides),
                        "web_sources": len(pkg.web_sources),
                        "visual_assets": len(pkg.visual_assets),
                        "quiz_questions": len(pkg.quiz),
                    },
                )
            except Exception as exc:
                jobs.mark_failed(job.job_id, str(exc))

        thread = threading.Thread(target=_worker, name=f"gen-{video_id}-{job.job_id}", daemon=True)
        thread.start()
        return GenerateStartResponse(job_id=job.job_id, video_id=video_id, status="queued")

    @app.get("/api/jobs/{job_id}", response_model=JobStatus)
    def get_job(job_id: str) -> JobStatus:
        job = jobs.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail=f"Job '{job_id}' not found.")
        return job

    # ------------------------------------------------------------------
    # Grounded RAG Q&A Chat
    # ------------------------------------------------------------------

    @app.get("/api/videos/{video_id}/chat", response_model=ChatHistoryResponse)
    def get_chat(video_id: str) -> ChatHistoryResponse:
        _validate_video_id(video_id)
        return ChatHistoryResponse(video_id=video_id, messages=store.get_chat_history(video_id))

    @app.delete("/api/videos/{video_id}/chat")
    def delete_chat(video_id: str) -> dict[str, Any]:
        _validate_video_id(video_id)
        store.clear_chat_history(video_id)
        return {"video_id": video_id, "cleared": True}

    @app.post("/api/videos/{video_id}/chat", response_model=ChatResponse)
    def chat(video_id: str, payload: ChatRequest) -> ChatResponse:
        _validate_video_id(video_id)
        if not store.exists(video_id):
            raise HTTPException(status_code=404, detail=f"Video '{video_id}' is not indexed yet.")

        metadata = store.load_metadata(video_id)
        video_title = metadata.title if metadata else video_id
        top_k = payload.top_k or active_cfg.retrieval_top_k

        try:
            citations = store.similarity_search(video_id, payload.question, k=top_k)
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Retrieval failed: {exc}") from exc

        context_blocks = [
            f"[{c.timestamp_label}] {c.text}" for c in citations
        ]
        recent_history = store.get_chat_history(video_id)[-6:]
        history_text = "\n".join(f"{m.role.upper()}: {m.content[:320]}" for m in recent_history)

        prompt = (
            f"You are a crisp, helpful YouTube lecture tutor answering questions strictly from the video transcript excerpts below.\n"
            f"Lecture: {video_title}\n\n"
            "Instructions:\n"
            "- Answer accurately using the transcript excerpts.\n"
            "- Cite exact timestamps inline in bracket format like [04:12] whenever referencing specific points.\n"
            "- Format cleanly with short paragraphs, bullet points, or code blocks if helpful.\n"
            "- If the excerpts do not contain the answer, say so honestly instead of hallucinating.\n\n"
            f"TRANSCRIPT EXCERPTS:\n" + "\n\n".join(context_blocks)
            + (f"\n\nRECENT CONVERSATION:\n{history_text}" if history_text else "")
            + f"\n\nUSER QUESTION:\n{payload.question.strip()}"
        )

        try:
            result = gateway.generate(
                prompt,
                system_prompt="Be concise, accurate, and always cite timestamps as [MM:SS].",
                force_local=payload.force_local,
                temperature=0.2,
                max_output_tokens=900,
            )
        except Exception as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

        history_len = store.append_chat_messages(
            video_id,
            [
                ChatMessage(role="user", content=payload.question.strip()),
                ChatMessage(
                    role="assistant",
                    content=result.text,
                    model_used=result.model_used,
                    citations=citations,
                ),
            ],
        )

        return ChatResponse(
            video_id=video_id,
            answer=result.text,
            model_used=result.model_used,
            fallback_used=result.fallback_used,
            citations=citations,
            history_length=history_len,
        )

    # ------------------------------------------------------------------
    # Path-traversal-safe Output File Serving
    # ------------------------------------------------------------------

    @app.get("/api/videos/{video_id}/files/{filename}")
    def download_file(
        video_id: str,
        filename: str,
        download: bool = Query(default=False),
    ) -> FileResponse:
        _validate_video_id(video_id)
        if not _SAFE_FILENAME_RE.match(filename or "") or ".." in filename or "/" in filename or "\\" in filename:
            raise HTTPException(status_code=400, detail="Invalid filename.")

        base_dir = active_cfg.video_output_dir(video_id).resolve()
        target = (base_dir / filename).resolve()
        try:
            target.relative_to(base_dir)
        except ValueError as exc:
            raise HTTPException(status_code=403, detail="Access denied.") from exc

        if not target.is_file():
            raise HTTPException(status_code=404, detail=f"File '{filename}' not found for video '{video_id}'.")

        media_type, _ = mimetypes.guess_type(str(target))
        if target.suffix.lower() == ".md":
            media_type = "text/markdown; charset=utf-8"
        elif target.suffix.lower() == ".pdf":
            media_type = "application/pdf"
        elif target.suffix.lower() == ".json":
            media_type = "application/json"

        headers: dict[str, str] = {}
        if download:
            headers["Content-Disposition"] = f'attachment; filename="{video_id}_{target.name}"'
        else:
            headers["Content-Disposition"] = f'inline; filename="{video_id}_{target.name}"'

        return FileResponse(path=str(target), media_type=media_type or "application/octet-stream", headers=headers)

    return app


app = create_app()
