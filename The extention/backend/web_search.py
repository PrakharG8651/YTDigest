"""Visual-gap detection and web enrichment search with ddgs + pure-HTTP DuckDuckGo fallback."""

from __future__ import annotations

import html
import importlib.util
import logging
import re
import urllib.parse
from html.parser import HTMLParser
from typing import Callable

from .schemas import TranscriptSegment, VisualGap, WebEnrichmentSource
from .transcript import format_timestamp

logger = logging.getLogger(__name__)

_VISUAL_GAP_PATTERNS = [
    re.compile(r"\bas you can see\b", re.IGNORECASE),
    re.compile(r"\bon (?:the|this|my) (?:screen|board|whiteboard|slide|chart|graph|diagram|table|plot)\b", re.IGNORECASE),
    re.compile(r"\b(?:this|that|the) (?:diagram|chart|graph|table|equation|formula|code|slide|figure|plot|matrix|curve|architecture)\b", re.IGNORECASE),
    re.compile(r"\b(?:look at|looking at|shown in|as shown|right here|highlighted here|circled here)\b", re.IGNORECASE),
    re.compile(r"\b(?:you can see|we can see) (?:here|how|that|this)\b", re.IGNORECASE),
]

_STOPWORDS = {
    "the", "and", "for", "that", "this", "with", "you", "your", "can", "see", "here", "look",
    "like", "just", "have", "from", "they", "will", "about", "what", "when", "where", "which",
    "there", "their", "into", "more", "some", "very", "also", "then", "than", "right", "now",
    "okay", "yeah", "going", "actually", "basically", "screen", "slide", "board", "shown",
}


def is_ddgs_available() -> bool:
    return importlib.util.find_spec("ddgs") is not None


def _extract_topic_keywords(text: str, limit: int = 5) -> list[str]:
    words = re.findall(r"[A-Za-z][A-Za-z0-9_+-]{2,}", text)
    keywords: list[str] = []
    seen: set[str] = set()
    for word in words:
        lower = word.lower()
        if lower in _STOPWORDS or lower in seen:
            continue
        seen.add(lower)
        keywords.append(word)
        if len(keywords) >= limit:
            break
    return keywords


def detect_visual_gaps(
    segments: list[TranscriptSegment],
    *,
    video_title: str = "",
    max_gaps: int = 8,
    min_spacing_seconds: float = 25.0,
) -> list[VisualGap]:
    """Detect transcript moments where the speaker references unshown visuals or diagrams."""
    gaps: list[VisualGap] = []
    last_time = -999.0

    for idx, seg in enumerate(segments):
        text = seg.text.strip()
        if not text:
            continue

        matched_phrase: str | None = None
        for pattern in _VISUAL_GAP_PATTERNS:
            m = pattern.search(text)
            if m:
                matched_phrase = m.group(0)
                break

        if not matched_phrase:
            continue
        if seg.start - last_time < min_spacing_seconds:
            continue

        prev_text = segments[idx - 1].text if idx > 0 else ""
        next_text = segments[idx + 1].text if idx + 1 < len(segments) else ""
        context = " ".join(p.strip() for p in (prev_text, text, next_text) if p.strip())

        keywords = _extract_topic_keywords(context, limit=5)
        title_hint = " ".join(_extract_topic_keywords(video_title, limit=3))
        query_parts = [p for p in (title_hint, " ".join(keywords)) if p]
        query = " ".join(query_parts).strip() or f"{video_title} diagram explanation".strip()

        gaps.append(
            VisualGap(
                phrase=matched_phrase,
                context=context[:360],
                timestamp_start=round(seg.start, 2),
                timestamp_label=format_timestamp(seg.start),
                suggested_query=query,
            )
        )
        last_time = seg.start
        if len(gaps) >= max_gaps:
            break

    return gaps


class _DuckDuckGoHTMLParser(HTMLParser):
    """Minimal stdlib parser for DuckDuckGo HTML search result pages."""

    def __init__(self, max_results: int = 3) -> None:
        super().__init__()
        self.max_results = max_results
        self.results: list[dict[str, str]] = []
        self._in_title = False
        self._in_snippet = False
        self._current_url = ""
        self._current_title: list[str] = []
        self._current_snippet: list[str] = []

    def _flush(self) -> None:
        title = " ".join("".join(self._current_title).split()).strip()
        snippet = " ".join("".join(self._current_snippet).split()).strip()
        url = _clean_ddg_url(self._current_url)
        if title and (snippet or url):
            self.results.append(
                {
                    "title": html.unescape(title),
                    "snippet": html.unescape(snippet),
                    "url": url,
                }
            )
        self._current_url = ""
        self._current_title = []
        self._current_snippet = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = {k: (v or "") for k, v in attrs}
        cls = attr_map.get("class", "")
        if tag == "a" and ("result__a" in cls or "result-link" in cls):
            if self._current_title and len(self.results) < self.max_results:
                self._flush()
            self._in_title = True
            self._current_url = attr_map.get("href", "")
        elif tag in {"a", "div", "td"} and ("result__snippet" in cls or "result-snippet" in cls):
            self._in_snippet = True

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._in_title:
            self._in_title = False
        elif tag in {"a", "div", "td"} and self._in_snippet:
            self._in_snippet = False
            if len(self.results) < self.max_results:
                self._flush()

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self._current_title.append(data)
        elif self._in_snippet:
            self._current_snippet.append(data)

    def finalize(self) -> list[dict[str, str]]:
        if self._current_title and len(self.results) < self.max_results:
            self._flush()
        return self.results[: self.max_results]


def _clean_ddg_url(raw_href: str) -> str:
    href = raw_href.strip()
    if href.startswith("//"):
        href = "https:" + href
    parsed = urllib.parse.urlparse(href)
    if "duckduckgo.com" in (parsed.hostname or "") and parsed.path.startswith("/l/"):
        qs = urllib.parse.parse_qs(parsed.query)
        target = qs.get("uddg", [""])[0]
        if target:
            return urllib.parse.unquote(target)
    return href


def _search_with_ddgs(query: str, max_results: int) -> list[dict[str, str]]:
    from ddgs import DDGS

    out: list[dict[str, str]] = []
    with DDGS() as ddgs:
        for item in ddgs.text(query, max_results=max_results):
            out.append(
                {
                    "title": str(item.get("title") or "").strip(),
                    "snippet": str(item.get("body") or item.get("snippet") or "").strip(),
                    "url": str(item.get("href") or item.get("url") or "").strip(),
                }
            )
    return [r for r in out if r["title"]]


def _search_with_ddg_html(query: str, max_results: int, timeout: float = 8.0) -> list[dict[str, str]]:
    import httpx

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "en-US,en;q=0.9",
    }
    encoded = urllib.parse.quote_plus(query)
    urls = [
        f"https://html.duckduckgo.com/html/?q={encoded}",
        f"https://lite.duckduckgo.com/lite/?q={encoded}",
    ]
    for target in urls:
        try:
            with httpx.Client(timeout=timeout, follow_redirects=True, headers=headers) as client:
                resp = client.get(target)
            if resp.status_code != 200 or not resp.text:
                continue
            parser = _DuckDuckGoHTMLParser(max_results=max_results)
            parser.feed(resp.text)
            results = parser.finalize()
            if results:
                return results
        except Exception as exc:
            logger.debug("DuckDuckGo HTML fallback failed for %s: %s", target, exc)
    return []


class WebSearcher:
    """Enriches lecture visual gaps via ddgs (if installed) or DuckDuckGo HTML fallback."""

    def __init__(
        self,
        *,
        search_fn: Callable[[str, int], list[dict[str, str]]] | None = None,
        timeout: float = 8.0,
    ) -> None:
        self._search_fn = search_fn
        self.timeout = timeout

    def search(self, query: str, max_results: int = 2) -> list[dict[str, str]]:
        cleaned_query = " ".join(query.split()).strip()
        if not cleaned_query:
            return []

        if self._search_fn is not None:
            try:
                return self._search_fn(cleaned_query, max_results)[:max_results]
            except Exception as exc:
                logger.warning("Custom web search function failed: %s", exc)
                return []

        if is_ddgs_available():
            try:
                results = _search_with_ddgs(cleaned_query, max_results)
                if results:
                    return results[:max_results]
            except Exception as exc:
                logger.debug("ddgs search failed (%s); falling back to DDG HTML.", exc)

        return _search_with_ddg_html(cleaned_query, max_results, timeout=self.timeout)

    def enrich_gaps(
        self,
        gaps: list[VisualGap],
        *,
        extra_topics: list[str] | None = None,
        video_title: str = "",
        max_queries: int = 4,
        results_per_query: int = 2,
    ) -> list[WebEnrichmentSource]:
        """Run web searches for detected visual gaps and LLM-reported missing topics."""
        query_items: list[tuple[str, str]] = []
        seen_queries: set[str] = set()

        for gap in gaps:
            q = (gap.suggested_query or "").strip()
            key = q.lower()
            if q and key not in seen_queries:
                seen_queries.add(key)
                query_items.append((q, gap.timestamp_label))

        for topic in extra_topics or []:
            t = topic.strip()
            if not t:
                continue
            q = f"{video_title} {t}".strip() if video_title else t
            key = q.lower()
            if key not in seen_queries:
                seen_queries.add(key)
                query_items.append((q, ""))

        sources: list[WebEnrichmentSource] = []
        seen_urls: set[str] = set()

        for query, ts_label in query_items[:max_queries]:
            hits = self.search(query, max_results=results_per_query)
            for hit in hits:
                url = (hit.get("url") or "").strip()
                title = (hit.get("title") or "").strip()
                snippet = (hit.get("snippet") or "").strip()
                dedupe_key = url.lower() or title.lower()
                if not title or dedupe_key in seen_urls:
                    continue
                seen_urls.add(dedupe_key)
                sources.append(
                    WebEnrichmentSource(
                        query=query,
                        title=title[:180],
                        snippet=snippet[:360],
                        url=url,
                        tag="[Web Enrichment]",
                        timestamp_label=ts_label,
                    )
                )

        return sources
