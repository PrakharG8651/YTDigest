"""Pydantic data models shared across backend modules and API endpoints."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# ---------------------------------------------------------------------------
# Transcript & metadata models
# ---------------------------------------------------------------------------


class TranscriptSegment(BaseModel):
    text: str
    start: float = Field(ge=0.0)
    duration: float = Field(default=0.0, ge=0.0)

    @property
    def end(self) -> float:
        return self.start + self.duration


class VideoMetadata(BaseModel):
    video_id: str
    url: str
    title: str
    author_name: str = "Unknown Channel"
    thumbnail_url: str = ""
    language: str = "en"
    duration_seconds: float = 0.0
    segment_count: int = 0
    chunk_count: int = 0
    indexed_at: str = Field(default_factory=utc_now_iso)
    generated_at: str | None = None
    last_model_used: str | None = None
    available_files: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Visual gaps, web enrichment & visual assets
# ---------------------------------------------------------------------------


class VisualGap(BaseModel):
    phrase: str
    context: str
    timestamp_start: float = 0.0
    timestamp_label: str = "00:00"
    suggested_query: str = ""


class WebEnrichmentSource(BaseModel):
    query: str
    title: str
    snippet: str
    url: str = ""
    tag: str = "[Web Enrichment]"
    timestamp_label: str = ""


class VisualAsset(BaseModel):
    id: str
    title: str
    concept: str
    prompt: str
    chapter_index: int = 0
    image_filename: str | None = None
    image_path: str | None = None
    mode: Literal["generated", "prompt_card"] = "prompt_card"
    notes: str = ""


# ---------------------------------------------------------------------------
# Structured notes & slide deck models
# ---------------------------------------------------------------------------


class FormulaItem(BaseModel):
    label: str = ""
    expression: str
    explanation: str = ""


class CodeSnippet(BaseModel):
    language: str = "text"
    caption: str = ""
    code: str


class ChapterSubsection(BaseModel):
    heading: str
    summary: str
    bullets: list[str] = Field(default_factory=list)


class ChapterSummary(BaseModel):
    chapter_number: int
    title: str
    timestamp_start: float = 0.0
    timestamp_end: float = 0.0
    timestamp_range: str = "00:00 - 00:00"
    overview: str = ""
    subsections: list[ChapterSubsection] = Field(default_factory=list)
    definitions: list[dict[str, str]] = Field(default_factory=list)
    formulas: list[FormulaItem] = Field(default_factory=list)
    code_snippets: list[CodeSnippet] = Field(default_factory=list)
    examples: list[str] = Field(default_factory=list)
    key_takeaways: list[str] = Field(default_factory=list)
    visual_gaps: list[str] = Field(default_factory=list)
    suggested_visual: str = ""
    image_prompt: str = ""


class QuizItem(BaseModel):
    question: str
    options: list[str] = Field(default_factory=list)
    answer: str
    explanation: str = ""


class SlideItem(BaseModel):
    slide_number: int
    kind: Literal[
        "title",
        "agenda",
        "concept",
        "visual",
        "web_enrichment",
        "cheat_sheet",
        "quiz",
        "answers",
    ] = "concept"
    section_tag: str = ""
    title: str
    subtitle: str = ""
    bullets: list[str] = Field(default_factory=list)
    takeaway: str = ""
    timestamp_range: str = ""
    visual_asset_id: str | None = None
    visual_prompt: str = ""
    code_snippet: CodeSnippet | None = None
    formula: FormulaItem | None = None
    sources: list[WebEnrichmentSource] = Field(default_factory=list)
    quiz_items: list[QuizItem] = Field(default_factory=list)


class StructuredStudyPackage(BaseModel):
    video_id: str
    title: str
    author_name: str
    url: str
    thumbnail_url: str = ""
    duration_label: str = ""
    model_used: str = ""
    generated_at: str = Field(default_factory=utc_now_iso)
    executive_summary: str = ""
    chapters: list[ChapterSummary] = Field(default_factory=list)
    cheat_sheet: list[str] = Field(default_factory=list)
    quiz: list[QuizItem] = Field(default_factory=list)
    web_sources: list[WebEnrichmentSource] = Field(default_factory=list)
    visual_assets: list[VisualAsset] = Field(default_factory=list)
    slides: list[SlideItem] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Chat & retrieval models
# ---------------------------------------------------------------------------


class Citation(BaseModel):
    text: str
    start_time: float = 0.0
    end_time: float = 0.0
    timestamp_label: str = "00:00"
    score: float | None = None


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str
    timestamp: str = Field(default_factory=utc_now_iso)
    model_used: str | None = None
    citations: list[Citation] = Field(default_factory=list)


class ChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    force_local: bool = False
    top_k: int | None = Field(default=None, ge=1, le=12)


class ChatResponse(BaseModel):
    video_id: str
    answer: str
    model_used: str
    fallback_used: bool = False
    citations: list[Citation] = Field(default_factory=list)
    history_length: int = 0


class ChatHistoryResponse(BaseModel):
    video_id: str
    messages: list[ChatMessage] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# API request / response & job tracking models
# ---------------------------------------------------------------------------


class IndexRequest(BaseModel):
    url: str = Field(min_length=3, max_length=500)
    languages: list[str] | None = None
    force_reindex: bool = False


class IndexResponse(BaseModel):
    video_id: str
    metadata: VideoMetadata
    already_indexed: bool = False
    message: str = "Indexed successfully"


class GenerateRequest(BaseModel):
    include_web_search: bool = True
    include_images: bool = True
    force_local: bool = False
    pdf_theme: str = "modern-academic"


class GenerateStartResponse(BaseModel):
    job_id: str
    video_id: str
    status: str = "queued"


class JobStage(BaseModel):
    key: str
    label: str
    status: Literal["pending", "active", "done", "skipped", "error"] = "pending"


class JobStatus(BaseModel):
    job_id: str
    video_id: str
    status: Literal["queued", "running", "completed", "failed"] = "queued"
    progress: int = Field(default=0, ge=0, le=100)
    current_stage: str = "queued"
    message: str = "Waiting to start..."
    model_used: str | None = None
    stages: list[JobStage] = Field(default_factory=list)
    logs: list[str] = Field(default_factory=list)
    files: dict[str, str] = Field(default_factory=dict)
    stats: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)


class LibraryResponse(BaseModel):
    videos: list[VideoMetadata] = Field(default_factory=list)


class SettingsUpdateRequest(BaseModel):
    gemini_model: str | None = None
    gemini_image_model: str | None = None
    local_qwen_path: str | None = None
    local_embedding_model: str | None = None
    retrieval_chunk_size: int | None = Field(default=None, ge=250, le=4000)
    retrieval_chunk_overlap: int | None = Field(default=None, ge=0, le=1000)
    retrieval_top_k: int | None = Field(default=None, ge=1, le=15)
    gemini_section_char_budget: int | None = Field(default=None, ge=1500, le=24000)
    qwen_section_char_budget: int | None = Field(default=None, ge=800, le=8000)
    web_search_enabled: bool | None = None
    image_gen_enabled: bool | None = None
    force_local_default: bool | None = None
    pdf_theme: str | None = None


class HealthResponse(BaseModel):
    status: str = "ok"
    version: str
    gemini_configured: bool
    gemini_model: str
    local_qwen_available: bool
    local_qwen_path: str
    cuda_available: bool
    cuda_device: str | None = None
    chrome_pdf_available: bool
    chrome_binary: str | None = None
    ddgs_available: bool
    indexed_videos: int
    embedding_model: str
