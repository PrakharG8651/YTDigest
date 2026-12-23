"""YouTube URL parsing, oEmbed metadata fetching, and timestamped transcript ingestion."""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Iterable

from .schemas import TranscriptSegment, VideoMetadata

_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
_YOUTUBE_URL_PATTERNS = [
    re.compile(r"(?:youtu\.be/)([A-Za-z0-9_-]{11})"),
    re.compile(r"youtube\.com/embed/([A-Za-z0-9_-]{11})"),
    re.compile(r"youtube\.com/shorts/([A-Za-z0-9_-]{11})"),
    re.compile(r"youtube\.com/live/([A-Za-z0-9_-]{11})"),
    re.compile(r"youtube\.com/v/([A-Za-z0-9_-]{11})"),
]

DEFAULT_LANGUAGES = ["en", "en-US", "en-GB"]
NO_CAPTIONS_MESSAGE = "This video has no captions available, so we can't process it."


class NoCaptionsError(RuntimeError):
    """Raised when a YouTube video has disabled or missing captions."""


def _is_no_captions_error(exc: Exception) -> bool:
    cls_name = type(exc).__name__
    if cls_name in {"TranscriptsDisabled", "NoTranscriptFound"}:
        return True
    msg = str(exc).lower()
    markers = (
        "no transcripts are available",
        "no transcript found",
        "no transcripts found",
        "subtitles are disabled",
        "transcripts are disabled",
        "could not retrieve a transcript",
        "captions are disabled",
    )
    return any(m in msg for m in markers)


def extract_video_id(url_or_id: str) -> str:
    """Extract the 11-character YouTube video ID from any supported URL or raw ID."""
    raw = (url_or_id or "").strip()
    if not raw:
        raise ValueError("Please provide a YouTube URL or 11-character video ID.")

    if _VIDEO_ID_RE.match(raw):
        return raw

    candidate = raw
    if not re.match(r"^https?://", candidate, re.IGNORECASE):
        if "youtube." in candidate or "youtu.be" in candidate:
            candidate = "https://" + candidate

    parsed = urllib.parse.urlparse(candidate)
    host = (parsed.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if host.startswith("m."):
        host = host[2:]

    if host in {"youtube.com", "youtube-nocookie.com", "music.youtube.com"}:
        qs = urllib.parse.parse_qs(parsed.query)
        if "v" in qs and qs["v"]:
            vid = qs["v"][0].strip()
            if _VIDEO_ID_RE.match(vid):
                return vid

    for pattern in _YOUTUBE_URL_PATTERNS:
        match = pattern.search(candidate)
        if match:
            return match.group(1)

    raise ValueError(f"Could not extract a valid YouTube video ID from: {raw!r}")


def canonical_watch_url(video_id: str) -> str:
    return f"https://www.youtube.com/watch?v={video_id}"


def format_timestamp(seconds: float) -> str:
    """Format seconds into MM:SS or H:MM:SS."""
    total = max(0, int(round(seconds)))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours > 0:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def parse_timestamp(label: str) -> float:
    """Parse MM:SS or H:MM:SS back into seconds."""
    parts = [int(p) for p in label.strip().strip("[]").split(":")]
    if len(parts) == 2:
        return float(parts[0] * 60 + parts[1])
    if len(parts) == 3:
        return float(parts[0] * 3600 + parts[1] * 60 + parts[2])
    raise ValueError(f"Invalid timestamp label: {label!r}")


def fetch_video_metadata(video_id: str, timeout: float = 8.0) -> VideoMetadata:
    """Fetch title, author, and thumbnail via YouTube oEmbed with graceful fallback."""
    url = canonical_watch_url(video_id)
    default_thumb = f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"
    oembed_url = (
        "https://www.youtube.com/oembed?format=json&url="
        + urllib.parse.quote(url, safe="")
    )
    req = urllib.request.Request(
        oembed_url,
        headers={"User-Agent": "YouTubeLectureNotesMaker/1.0"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
        return VideoMetadata(
            video_id=video_id,
            url=url,
            title=(payload.get("title") or f"YouTube Lecture ({video_id})").strip(),
            author_name=(payload.get("author_name") or "Unknown Channel").strip(),
            thumbnail_url=(payload.get("thumbnail_url") or default_thumb).strip(),
        )
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError):
        return VideoMetadata(
            video_id=video_id,
            url=url,
            title=f"YouTube Lecture ({video_id})",
            author_name="Unknown Channel",
            thumbnail_url=default_thumb,
        )


def _normalize_segments(raw_items: Iterable[object]) -> list[TranscriptSegment]:
    segments: list[TranscriptSegment] = []
    for item in raw_items:
        if isinstance(item, dict):
            text = str(item.get("text", ""))
            start = float(item.get("start", 0.0) or 0.0)
            duration = float(item.get("duration", 0.0) or 0.0)
        else:
            text = str(getattr(item, "text", ""))
            start = float(getattr(item, "start", 0.0) or 0.0)
            duration = float(getattr(item, "duration", 0.0) or 0.0)
        cleaned = " ".join(text.replace("\n", " ").split()).strip()
        if not cleaned:
            continue
        segments.append(TranscriptSegment(text=cleaned, start=max(0.0, start), duration=max(0.0, duration)))
    return segments


def _select_and_fetch_from_transcript_list(transcript_list: object, preferred_languages: list[str]) -> tuple[list[TranscriptSegment], str]:
    """Prefer manual English, then generated English, then translated English, then any track."""
    # 1. Manual preferred languages
    try:
        t = transcript_list.find_manually_created_transcript(preferred_languages)  # type: ignore[attr-defined]
        return _normalize_segments(t.fetch()), getattr(t, "language_code", preferred_languages[0])
    except Exception:
        pass

    # 2. Auto-generated preferred languages
    try:
        t = transcript_list.find_generated_transcript(preferred_languages)  # type: ignore[attr-defined]
        return _normalize_segments(t.fetch()), getattr(t, "language_code", preferred_languages[0])
    except Exception:
        pass

    # 3. Any available track (prefer translating to 'en' if supported)
    available = list(transcript_list)  # type: ignore[arg-type]
    if not available:
        raise NoCaptionsError(NO_CAPTIONS_MESSAGE)

    for t in available:
        if getattr(t, "is_translatable", False):
            try:
                translated = t.translate("en")
                return _normalize_segments(translated.fetch()), f"{getattr(t, 'language_code', 'auto')}->en"
            except Exception:
                continue

    first = available[0]
    return _normalize_segments(first.fetch()), getattr(first, "language_code", "unknown")


def fetch_transcript(
    video_id: str,
    languages: list[str] | None = None,
) -> tuple[list[TranscriptSegment], str]:
    """Fetch timestamped transcript segments using youtube-transcript-api (v1.x or legacy v0.x)."""
    preferred = [lang.strip() for lang in (languages or DEFAULT_LANGUAGES) if lang.strip()]
    if not preferred:
        preferred = list(DEFAULT_LANGUAGES)

    from youtube_transcript_api import YouTubeTranscriptApi

    api_cls = YouTubeTranscriptApi
    errors: list[str] = []

    # youtube-transcript-api >= 1.0 instance API
    try:
        ytt = api_cls()
        if hasattr(ytt, "list"):
            transcript_list = ytt.list(video_id)
            segments, lang = _select_and_fetch_from_transcript_list(transcript_list, preferred)
            if segments:
                return segments, lang
        if hasattr(ytt, "fetch"):
            fetched = ytt.fetch(video_id, languages=preferred)
            segments = _normalize_segments(fetched)
            lang = getattr(fetched, "language_code", preferred[0])
            if segments:
                return segments, lang
    except NoCaptionsError:
        raise
    except Exception as exc:
        if _is_no_captions_error(exc):
            raise NoCaptionsError(NO_CAPTIONS_MESSAGE) from exc
        errors.append(str(exc))

    # Legacy youtube-transcript-api 0.x static API fallback
    if hasattr(api_cls, "get_transcript"):
        try:
            raw = api_cls.get_transcript(video_id, languages=preferred)  # type: ignore[attr-defined]
            segments = _normalize_segments(raw)
            if segments:
                return segments, preferred[0]
        except Exception as exc:
            if _is_no_captions_error(exc):
                raise NoCaptionsError(NO_CAPTIONS_MESSAGE) from exc
            errors.append(str(exc))

    if not errors:
        raise NoCaptionsError(NO_CAPTIONS_MESSAGE)
    detail = "; ".join(errors)
    raise RuntimeError(f"Could not fetch transcript for video '{video_id}': {detail}")


def compute_duration_seconds(segments: list[TranscriptSegment]) -> float:
    if not segments:
        return 0.0
    last = segments[-1]
    return max(last.start + last.duration, last.start)
