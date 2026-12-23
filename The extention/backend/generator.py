"""Chunk-size-aware map-reduce study notes, slide deck, and PDF generation pipeline."""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .config import Settings, find_browser_binary, settings as default_settings
from .images import ImageAssetService
from .llm import LLMGateway, extract_json_payload
from .pdf_chrome import render_study_pdfs
from .schemas import (
    ChapterSubsection,
    ChapterSummary,
    CodeSnippet,
    FormulaItem,
    QuizItem,
    SlideItem,
    StructuredStudyPackage,
    TranscriptSegment,
    VideoMetadata,
    VisualAsset,
    WebEnrichmentSource,
    utc_now_iso,
)
from .transcript import compute_duration_seconds, format_timestamp
from .web_search import WebSearcher, detect_visual_gaps

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[str, str, int, str], None]


@dataclass
class TranscriptSection:
    index: int
    start_time: float
    end_time: float
    text: str

    @property
    def timestamp_range(self) -> str:
        return f"{format_timestamp(self.start_time)} - {format_timestamp(self.end_time)}"


def group_segments_into_sections(
    segments: list[TranscriptSegment],
    char_budget: int = 9000,
    max_sections: int = 8,
) -> list[TranscriptSection]:
    """Group timestamped transcript segments into coherent sections within char_budget."""
    if not segments:
        return []

    budget = max(600, int(char_budget))
    sections: list[TranscriptSection] = []
    current_lines: list[str] = []
    current_len = 0
    sec_start = segments[0].start
    sec_end = segments[0].end

    for seg in segments:
        cleaned = " ".join(seg.text.split()).strip()
        if not cleaned:
            continue
        stamped = f"[{format_timestamp(seg.start)}] {cleaned}"
        line_len = len(stamped) + 1

        if current_lines and current_len + line_len > budget:
            sections.append(
                TranscriptSection(
                    index=len(sections) + 1,
                    start_time=round(sec_start, 2),
                    end_time=round(sec_end, 2),
                    text="\n".join(current_lines),
                )
            )
            current_lines = []
            current_len = 0
            sec_start = seg.start

        current_lines.append(stamped)
        current_len += line_len
        sec_end = max(sec_end, seg.end)

    if current_lines:
        sections.append(
            TranscriptSection(
                index=len(sections) + 1,
                start_time=round(sec_start, 2),
                end_time=round(sec_end, 2),
                text="\n".join(current_lines),
            )
        )

    # Cap total sections to keep local/API latency predictable while preserving coverage.
    if len(sections) > max_sections:
        step = len(sections) / max_sections
        sampled = [sections[min(len(sections) - 1, int(i * step))] for i in range(max_sections)]
        sections = [
            TranscriptSection(index=i + 1, start_time=s.start_time, end_time=s.end_time, text=s.text)
            for i, s in enumerate(sampled)
        ]

    return sections


def _fallback_chapter_from_section(section: TranscriptSection, video_title: str) -> ChapterSummary:
    """Create a structured fallback chapter when an LLM returns unparseable text."""
    raw_lines = [re.sub(r"^\[\d+:\d+(?::\d+)?\]\s*", "", ln).strip() for ln in section.text.splitlines()]
    plain = " ".join(ln for ln in raw_lines if ln)
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", plain) if len(s.strip()) > 20]
    overview = " ".join(sentences[:3]) if sentences else plain[:320]
    bullets = sentences[:5] if sentences else [plain[:180]]
    return ChapterSummary(
        chapter_number=section.index,
        title=f"{video_title[:36]} — Part {section.index}",
        timestamp_start=section.start_time,
        timestamp_end=section.end_time,
        timestamp_range=section.timestamp_range,
        overview=overview[:420],
        subsections=[
            ChapterSubsection(
                heading="Core Explanation",
                summary=overview[:260],
                bullets=[b[:220] for b in bullets[:4]],
            )
        ],
        key_takeaways=[b[:180] for b in bullets[:3]],
        suggested_visual=f"Concept map for Part {section.index} of {video_title}",
    )


def _coerce_chapter(data: object, section: TranscriptSection, video_title: str) -> ChapterSummary:
    if not isinstance(data, dict):
        return _fallback_chapter_from_section(section, video_title)

    subsections: list[ChapterSubsection] = []
    for sub in data.get("subsections") or []:
        if isinstance(sub, dict):
            heading = str(sub.get("heading") or "Key Concept").strip()
            summary = str(sub.get("summary") or "").strip()
            bullets = [str(b).strip() for b in (sub.get("bullets") or []) if str(b).strip()][:5]
            subsections.append(ChapterSubsection(heading=heading, summary=summary, bullets=bullets))

    definitions: list[dict[str, str]] = []
    for d in data.get("definitions") or []:
        if isinstance(d, dict) and (d.get("term") or d.get("definition")):
            definitions.append(
                {
                    "term": str(d.get("term") or "Term").strip(),
                    "definition": str(d.get("definition") or "").strip(),
                }
            )

    formulas: list[FormulaItem] = []
    for f in data.get("formulas") or []:
        if isinstance(f, dict) and f.get("expression"):
            formulas.append(
                FormulaItem(
                    label=str(f.get("label") or "").strip(),
                    expression=str(f.get("expression")).strip(),
                    explanation=str(f.get("explanation") or "").strip(),
                )
            )
        elif isinstance(f, str) and f.strip():
            formulas.append(FormulaItem(expression=f.strip()))

    code_snippets: list[CodeSnippet] = []
    for c in data.get("code_snippets") or []:
        if isinstance(c, dict) and c.get("code"):
            code_snippets.append(
                CodeSnippet(
                    language=str(c.get("language") or "text").strip(),
                    caption=str(c.get("caption") or "").strip(),
                    code=str(c.get("code")).strip(),
                )
            )

    takeaways = [str(x).strip() for x in (data.get("key_takeaways") or []) if str(x).strip()][:5]
    examples = [str(x).strip() for x in (data.get("examples") or []) if str(x).strip()][:4]
    gaps = [str(x).strip() for x in (data.get("visual_gaps") or []) if str(x).strip()][:4]

    title = str(data.get("title") or f"Section {section.index}").strip()
    overview = str(data.get("overview") or "").strip()
    if not overview and subsections:
        overview = subsections[0].summary
    if not takeaways and subsections:
        takeaways = [b for sub in subsections for b in sub.bullets][:3]

    return ChapterSummary(
        chapter_number=section.index,
        title=title[:110],
        timestamp_start=section.start_time,
        timestamp_end=section.end_time,
        timestamp_range=section.timestamp_range,
        overview=overview,
        subsections=subsections,
        definitions=definitions[:6],
        formulas=formulas[:4],
        code_snippets=code_snippets[:3],
        examples=examples,
        key_takeaways=takeaways,
        visual_gaps=gaps,
        suggested_visual=str(data.get("suggested_visual") or "").strip(),
        image_prompt=str(data.get("image_prompt") or "").strip(),
    )


def _fallback_synthesis(chapters: list[ChapterSummary], video_title: str) -> tuple[str, list[str], list[QuizItem]]:
    overview_bits = [c.overview for c in chapters if c.overview][:3]
    exec_summary = " ".join(overview_bits)[:600] or f"Comprehensive structured study guide for {video_title}."
    cheat_sheet = [tk for c in chapters for tk in c.key_takeaways[:2]][:8]
    if not cheat_sheet:
        cheat_sheet = [f"{c.title}: {c.overview[:140]}" for c in chapters[:6]]
    quiz: list[QuizItem] = []
    for c in chapters[:4]:
        ans = c.key_takeaways[0] if c.key_takeaways else c.overview[:180]
        quiz.append(
            QuizItem(
                question=f"What is the central takeaway from '{c.title}'?",
                options=[],
                answer=ans,
                explanation=f"Covered around {c.timestamp_range}.",
            )
        )
    return exec_summary, cheat_sheet, quiz


def build_slide_deck(pkg: StructuredStudyPackage) -> list[SlideItem]:
    """Assemble a concise, visually balanced PPT-style slide deck from structured notes."""
    slides: list[SlideItem] = []
    assets_by_chapter: dict[int, VisualAsset] = {}
    for asset in pkg.visual_assets:
        assets_by_chapter.setdefault(asset.chapter_index, asset)

    def _add(slide: SlideItem) -> None:
        slide.slide_number = len(slides) + 1
        slides.append(slide)

    # 1. Title slide
    _add(
        SlideItem(
            slide_number=1,
            kind="title",
            title=pkg.title,
            subtitle=f"{pkg.author_name}  •  Structured Lecture Notes & Study Deck",
        )
    )

    # 2. Agenda slide
    if pkg.chapters:
        _add(
            SlideItem(
                slide_number=2,
                kind="agenda",
                section_tag="ROADMAP",
                title="Lecture Agenda & Chapters",
                bullets=[f"{c.title} ({c.timestamp_range})" for c in pkg.chapters[:8]],
                takeaway=f"{len(pkg.chapters)} structured modules distilled for rapid comprehension.",
            )
        )

    # 3. Concept + visual slides per chapter (max 5 bullets per slide)
    for ch in pkg.chapters:
        core_bullets: list[str] = []
        for sub in ch.subsections:
            if sub.bullets:
                core_bullets.extend(sub.bullets[:2])
            elif sub.summary:
                core_bullets.append(sub.summary[:160])
        if not core_bullets:
            core_bullets = ch.key_takeaways[:5] or [ch.overview[:180]]

        # Keep concise slide density: max 5 bullets
        core_bullets = [b[:155] for b in core_bullets[:5]]
        asset = assets_by_chapter.get(ch.chapter_number)

        _add(
            SlideItem(
                slide_number=0,
                kind="concept",
                section_tag=f"CHAPTER {ch.chapter_number:02d}",
                title=ch.title,
                timestamp_range=ch.timestamp_range,
                bullets=core_bullets,
                takeaway=(ch.key_takeaways[0][:150] if ch.key_takeaways else ch.overview[:150]),
                visual_asset_id=asset.id if asset else None,
                visual_prompt=(asset.prompt if asset else ch.image_prompt),
                code_snippet=(ch.code_snippets[0] if (not asset and ch.code_snippets) else None),
                formula=(ch.formulas[0] if (not asset and not ch.code_snippets and ch.formulas) else None),
            )
        )

    # 4. Web enrichment slide if sources were retrieved
    if pkg.web_sources:
        _add(
            SlideItem(
                slide_number=0,
                kind="web_enrichment",
                section_tag="WEB ENRICHMENT",
                title="Visual-Gap Web Enrichment Supplement",
                sources=pkg.web_sources[:4],
                takeaway="Supplementary references gathered for diagrams or visuals referenced on screen.",
            )
        )

    # 5. Summary Cheat Sheet
    if pkg.cheat_sheet:
        _add(
            SlideItem(
                slide_number=0,
                kind="cheat_sheet",
                section_tag="QUICK REVIEW",
                title="Summary Cheat Sheet",
                bullets=[item[:160] for item in pkg.cheat_sheet[:6]],
            )
        )

    # 6. Self-Quiz & Answer Key slides
    if pkg.quiz:
        _add(
            SlideItem(
                slide_number=0,
                kind="quiz",
                section_tag="SELF-TEST",
                title="Revision Quiz",
                quiz_items=pkg.quiz[:3],
            )
        )
        _add(
            SlideItem(
                slide_number=0,
                kind="answers",
                section_tag="ANSWER KEY",
                title="Quiz Answer Key",
                bullets=[
                    f"Q{idx}: {q.answer[:160]}" for idx, q in enumerate(pkg.quiz[:5], start=1)
                ],
            )
        )

    return slides


def render_notes_markdown(pkg: StructuredStudyPackage) -> str:
    """Render book-style Markdown study notes (notes.md)."""
    assets_by_chapter: dict[int, list[VisualAsset]] = {}
    for asset in pkg.visual_assets:
        assets_by_chapter.setdefault(asset.chapter_index, []).append(asset)

    lines: list[str] = [
        f"# {pkg.title}",
        "",
        f"> **Channel:** {pkg.author_name}  ",
        f"> **Source:** [{pkg.url}]({pkg.url})  ",
        f"> **Duration:** {pkg.duration_label or 'N/A'}  ",
        f"> **Synthesized With:** `{pkg.model_used}`  ",
        f"> **Generated:** {pkg.generated_at}",
        "",
        "## Executive Summary",
        "",
        pkg.executive_summary or "_No executive summary available._",
        "",
        "## Table of Contents",
        "",
    ]

    for ch in pkg.chapters:
        anchor = re.sub(r"[^a-z0-9]+", "-", f"chapter-{ch.chapter_number}-{ch.title.lower()}").strip("-")
        lines.append(f"- [Chapter {ch.chapter_number}: {ch.title}](#{anchor}) (`{ch.timestamp_range}`)")
    if pkg.web_sources:
        lines.append("- [Web Enrichment Supplement](#web-enrichment-supplement)")
    if pkg.cheat_sheet:
        lines.append("- [Summary Cheat Sheet](#summary-cheat-sheet)")
    if pkg.quiz:
        lines.append("- [Revision Quiz & Answer Key](#revision-quiz--answer-key)")
    lines.append("")

    for ch in pkg.chapters:
        lines.extend(
            [
                "---",
                "",
                f"## Chapter {ch.chapter_number}: {ch.title}",
                "",
                f"**Timestamp:** `{ch.timestamp_range}`",
                "",
                ch.overview,
                "",
            ]
        )

        if ch.definitions:
            lines.append("### Key Definitions")
            lines.append("")
            for d in ch.definitions:
                lines.append(f"- **{d.get('term', 'Term')}**: {d.get('definition', '')}")
            lines.append("")

        for sub in ch.subsections:
            lines.append(f"### {sub.heading}")
            lines.append("")
            if sub.summary:
                lines.append(sub.summary)
                lines.append("")
            for b in sub.bullets:
                lines.append(f"- {b}")
            if sub.bullets:
                lines.append("")

        if ch.formulas:
            lines.append("### Key Formulas")
            lines.append("")
            for f in ch.formulas:
                label = f"**{f.label}:** " if f.label else ""
                lines.append(f"- {label}`{f.expression}`" + (f" — {f.explanation}" if f.explanation else ""))
            lines.append("")

        if ch.code_snippets:
            lines.append("### Code & Implementation")
            lines.append("")
            for cs in ch.code_snippets:
                if cs.caption:
                    lines.append(f"**{cs.caption}**")
                    lines.append("")
                lines.append(f"```{cs.language}")
                lines.append(cs.code)
                lines.append("```")
                lines.append("")

        if ch.examples:
            lines.append("> **Worked Examples**")
            for ex in ch.examples:
                lines.append(f"> - {ex}")
            lines.append("")

        for asset in assets_by_chapter.get(ch.chapter_number, []):
            if asset.mode == "generated" and asset.image_filename:
                lines.append(f"![{asset.title}]({asset.image_filename})")
                lines.append("")
            else:
                lines.append(f"> **Visual Prompt Card — {asset.title}**")
                lines.append(f"> Concept: {asset.concept}")
                lines.append(f"> Prompt: `{asset.prompt}`")
                lines.append("")

        if ch.visual_gaps:
            lines.append("> **Referenced Visuals Flagged**")
            for g in ch.visual_gaps:
                lines.append(f"> - {g}")
            lines.append("")

        if ch.key_takeaways:
            lines.append("### Key Takeaways")
            lines.append("")
            for tk in ch.key_takeaways:
                lines.append(f"- {tk}")
            lines.append("")

    if pkg.web_sources:
        lines.extend(["---", "", "## Web Enrichment Supplement", ""])
        for src in pkg.web_sources:
            ts = f" (`{src.timestamp_label}`)" if src.timestamp_label else ""
            lines.append(f"### {src.tag} {src.title}{ts}")
            lines.append("")
            lines.append(src.snippet)
            if src.url:
                lines.append("")
                lines.append(f"Source: {src.url}")
            lines.append("")

    if pkg.cheat_sheet:
        lines.extend(["---", "", "## Summary Cheat Sheet", ""])
        for idx, item in enumerate(pkg.cheat_sheet, start=1):
            lines.append(f"{idx}. {item}")
        lines.append("")

    if pkg.quiz:
        lines.extend(["---", "", "## Revision Quiz & Answer Key", ""])
        for idx, q in enumerate(pkg.quiz, start=1):
            lines.append(f"### Q{idx}. {q.question}")
            if q.options:
                lines.append("")
                for opt in q.options:
                    lines.append(f"- {opt}")
            lines.append("")
        lines.append("### Answer Key")
        lines.append("")
        for idx, q in enumerate(pkg.quiz, start=1):
            exp = f" — *{q.explanation}*" if q.explanation else ""
            lines.append(f"- **Q{idx}:** {q.answer}{exp}")
        lines.append("")

    return "\n".join(lines)


class StudyMaterialGenerator:
    """Orchestrates chunk-budget map-reduce synthesis, web enrichment, assets, and PDF rendering."""

    def __init__(
        self,
        cfg: Settings | None = None,
        *,
        llm: LLMGateway | None = None,
        web_searcher: WebSearcher | None = None,
        image_service: ImageAssetService | None = None,
    ) -> None:
        self.cfg = cfg or default_settings
        self.llm = llm or LLMGateway(self.cfg)
        self.web_searcher = web_searcher or WebSearcher()
        self.image_service = image_service or ImageAssetService(self.cfg)

    def generate(
        self,
        metadata: VideoMetadata,
        segments: list[TranscriptSegment],
        *,
        include_web_search: bool = True,
        include_images: bool = True,
        force_local: bool = False,
        pdf_theme: str = "modern-academic",
        render_pdfs: bool = True,
        output_dir: Path | None = None,
        on_progress: ProgressCallback | None = None,
    ) -> tuple[StructuredStudyPackage, dict[str, Path]]:
        """Run the full end-to-end study material pipeline and return package + file paths."""

        def emit(stage: str, label: str, pct: int, msg: str) -> None:
            if on_progress is not None:
                on_progress(stage, label, pct, msg)

        if not segments:
            raise ValueError(f"No transcript segments available for '{metadata.video_id}'.")

        target_dir = output_dir or self.cfg.video_output_dir(metadata.video_id)
        target_dir.mkdir(parents=True, exist_ok=True)
        duration_label = format_timestamp(metadata.duration_seconds or compute_duration_seconds(segments))

        # 1. Sectioning within active model char budget
        char_budget = self.llm.active_budget(force_local=force_local)
        emit("segmenting", "Segmenting transcript", 12, f"Grouping transcript into sections (budget: {char_budget} chars/section)...")
        sections = group_segments_into_sections(segments, char_budget=char_budget, max_sections=8)
        emit("segmenting", "Segmenting transcript", 18, f"Created {len(sections)} timestamped lecture sections.")

        # 2. Map phase: extract structured chapters
        chapters: list[ChapterSummary] = []
        models_seen: list[str] = []
        for idx, section in enumerate(sections, start=1):
            pct = 20 + int((idx / max(1, len(sections))) * 32)
            emit("chapters", "Extracting chapters", pct, f"Synthesizing chapter {idx}/{len(sections)} ({section.timestamp_range})...")
            prompt = (
                f"You are an expert academic textbook author.\n"
                f"Lecture Title: {metadata.title}\n"
                f"Section {section.index} Timestamp: {section.timestamp_range}\n\n"
                "Analyze this timestamped transcript excerpt and return ONLY valid JSON with this exact schema:\n"
                "{\n"
                '  "title": "Concise chapter title",\n'
                '  "overview": "2-3 sentence textbook overview",\n'
                '  "subsections": [{"heading": "...", "summary": "...", "bullets": ["..."]}],\n'
                '  "definitions": [{"term": "...", "definition": "..."}],\n'
                '  "formulas": [{"label": "...", "expression": "...", "explanation": "..."}],\n'
                '  "code_snippets": [{"language": "python", "caption": "...", "code": "..."}],\n'
                '  "examples": ["..."],\n'
                '  "key_takeaways": ["..."],\n'
                '  "visual_gaps": ["Concepts or diagrams referenced on screen but not fully explained in words"],\n'
                '  "suggested_visual": "Short title for one diagram that clarifies this chapter",\n'
                '  "image_prompt": "Clean detailed textbook diagram prompt"\n'
                "}\n"
                "Rules: omit empty entries if not present; do not invent facts outside the transcript; output JSON only.\n\n"
                f"TRANSCRIPT EXCERPT:\n{section.text}"
            )
            try:
                res = self.llm.generate(
                    prompt,
                    system_prompt="Return strictly valid JSON only without markdown commentary.",
                    force_local=force_local,
                    temperature=0.2,
                    max_output_tokens=1600,
                )
                models_seen.append(res.model_used)
                parsed = extract_json_payload(res.text)
                chapters.append(_coerce_chapter(parsed, section, metadata.title))
            except Exception as exc:
                logger.warning("Chapter %d LLM/JSON parse fallback: %s", section.index, exc)
                chapters.append(_fallback_chapter_from_section(section, metadata.title))

        # 3. Visual-gap detection & web enrichment
        web_sources: list[WebEnrichmentSource] = []
        if include_web_search:
            emit("web_search", "Filling visual gaps", 58, "Scanning transcript for unshown diagrams & visual cues...")
            gaps = detect_visual_gaps(segments, video_title=metadata.title, max_gaps=6)
            extra_topics = [g for c in chapters for g in c.visual_gaps][:4]
            if gaps or extra_topics:
                web_sources = self.web_searcher.enrich_gaps(
                    gaps,
                    extra_topics=extra_topics,
                    video_title=metadata.title,
                    max_queries=4,
                    results_per_query=2,
                )
                emit("web_search", "Filling visual gaps", 65, f"Found {len(web_sources)} [Web Enrichment] references.")
            else:
                emit("web_search", "Filling visual gaps", 65, "No major visual gaps flagged in transcript.")
        else:
            emit("web_search", "Filling visual gaps", 65, "Web enrichment skipped.")

        # 4. Reduce phase: Executive summary, Cheat Sheet, Revision Quiz
        emit("synthesizing", "Synthesizing study guide", 72, "Drafting executive summary, cheat sheet, and revision quiz...")
        chapter_digest = "\n".join(
            f"- Ch {c.chapter_number}: {c.title} ({c.timestamp_range}) — {c.overview[:180]}"
            for c in chapters
        )
        reduce_prompt = (
            f"Lecture: {metadata.title} by {metadata.author_name}\n"
            f"Chapter Summaries:\n{chapter_digest}\n\n"
            "Return ONLY valid JSON with this schema:\n"
            "{\n"
            '  "executive_summary": "Concise 3-4 sentence overview of the entire lecture",\n'
            '  "cheat_sheet": ["6-8 punchy one-line revision bullets"],\n'
            '  "quiz": [{"question": "...", "options": ["A. ...", "B. ...", "C. ...", "D. ..."], "answer": "...", "explanation": "..."}]\n'
            "}\n"
            "Provide 4-5 high-value quiz questions grounded in the chapter summaries."
        )
        exec_summary, cheat_sheet, quiz = _fallback_synthesis(chapters, metadata.title)
        try:
            red_res = self.llm.generate(
                reduce_prompt,
                system_prompt="Return strictly valid JSON only.",
                force_local=force_local,
                temperature=0.25,
                max_output_tokens=1200,
            )
            models_seen.append(red_res.model_used)
            red_json = extract_json_payload(red_res.text)
            if isinstance(red_json, dict):
                if red_json.get("executive_summary"):
                    exec_summary = str(red_json["executive_summary"]).strip()
                if isinstance(red_json.get("cheat_sheet"), list) and red_json["cheat_sheet"]:
                    cheat_sheet = [str(x).strip() for x in red_json["cheat_sheet"] if str(x).strip()][:10]
                if isinstance(red_json.get("quiz"), list) and red_json["quiz"]:
                    parsed_quiz: list[QuizItem] = []
                    for q in red_json["quiz"][:6]:
                        if isinstance(q, dict) and q.get("question") and q.get("answer"):
                            parsed_quiz.append(
                                QuizItem(
                                    question=str(q["question"]).strip(),
                                    options=[str(o).strip() for o in (q.get("options") or [])][:4],
                                    answer=str(q["answer"]).strip(),
                                    explanation=str(q.get("explanation") or "").strip(),
                                )
                            )
                    if parsed_quiz:
                        quiz = parsed_quiz
        except Exception as exc:
            logger.warning("Reduce-phase synthesis fallback: %s", exc)

        # Dominant model label
        if models_seen:
            model_used = models_seen[0] if len(set(models_seen)) == 1 else f"{models_seen[0]} + {models_seen[-1]}"
        else:
            model_used = "Qwen Local" if force_local else f"Gemini ({self.cfg.gemini_model})"

        # 5. Generate visual assets or prompt cards
        emit("visuals", "Generating visuals & prompts", 80, "Creating visual diagram assets / styled prompt cards...")
        visual_assets, prompts_path = self.image_service.generate_assets(
            metadata.video_id,
            metadata.title,
            chapters,
            enabled=include_images,
            output_dir=target_dir,
            max_assets=4,
        )

        # 6. Assemble study package, slides, notes.md, study_package.json
        pkg = StructuredStudyPackage(
            video_id=metadata.video_id,
            title=metadata.title,
            author_name=metadata.author_name,
            url=metadata.url,
            thumbnail_url=metadata.thumbnail_url,
            duration_label=duration_label,
            model_used=model_used,
            generated_at=utc_now_iso(),
            executive_summary=exec_summary,
            chapters=chapters,
            cheat_sheet=cheat_sheet,
            quiz=quiz,
            web_sources=web_sources,
            visual_assets=visual_assets,
        )
        pkg.slides = build_slide_deck(pkg)

        notes_md_path = target_dir / "notes.md"
        notes_md_path.write_text(render_notes_markdown(pkg), encoding="utf-8")

        package_json_path = target_dir / "study_package.json"
        package_json_path.write_text(json.dumps(pkg.model_dump(), indent=2), encoding="utf-8")

        output_files: dict[str, Path] = {
            "notes.md": notes_md_path,
            "image_prompts.md": prompts_path,
            "study_package.json": package_json_path,
        }

        # 7. Render Chrome Headless PDFs (A4 notes + 16:9 lecture slides)
        if render_pdfs:
            browser = find_browser_binary()
            if browser:
                emit("pdf", "Rendering PDFs", 90, "Rendering A4 book notes & 16:9 slide deck via headless Chrome...")
                pdf_paths = render_study_pdfs(pkg, target_dir, theme=pdf_theme, browser_binary=browser)
                output_files.update(pdf_paths)
                emit("pdf", "Rendering PDFs", 97, "Injected clickable PDF bookmarks into notes.pdf & lecture.pdf.")
            else:
                emit("pdf", "Rendering PDFs", 95, "No Chrome/Edge binary found; skipped PDF export (Markdown ready).")

        emit("done", "Complete", 100, f"Generated {len(output_files)} study artifacts with {model_used}.")
        return pkg, output_files
