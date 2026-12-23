"""Chrome/Edge headless HTML-to-PDF renderer with A4 book notes, 16:9 slides, and pypdf bookmarks."""

from __future__ import annotations

import base64
import html
import logging
import subprocess
import tempfile
from pathlib import Path
from typing import Iterable

from .config import find_browser_binary
from .schemas import SlideItem, StructuredStudyPackage, VisualAsset

logger = logging.getLogger(__name__)


def _esc(text: str | None) -> str:
    return html.escape(str(text or ""), quote=True)


def _image_to_data_uri(path_str: str | None) -> str | None:
    if not path_str:
        return None
    p = Path(path_str)
    if not p.is_file():
        return None
    try:
        raw = p.read_bytes()
        mime = "image/png"
        if p.suffix.lower() in {".jpg", ".jpeg"}:
            mime = "image/jpeg"
        elif p.suffix.lower() == ".webp":
            mime = "image/webp"
        b64 = base64.b64encode(raw).decode("ascii")
        return f"data:{mime};base64,{b64}"
    except OSError:
        return None


_BRAND_LOGO_PATH = Path(__file__).resolve().parent / "assets" / "brand_logo.png"


def _load_brand_logo_uri() -> str | None:
    """Return the embedded brand logo as a base64 data URI if available."""
    return _image_to_data_uri(str(_BRAND_LOGO_PATH))


def _prompt_card_svg(accent: str = "#D33184") -> str:
    return (
        f'<svg viewBox="0 0 120 72" width="120" height="72" fill="none" xmlns="http://www.w3.org/2000/svg">'
        f'<defs><linearGradient id="brandGradSvg" x1="0" y1="0" x2="120" y2="72" gradientUnits="userSpaceOnUse">'
        f'<stop offset="0%" stop-color="#FC3548"/><stop offset="52%" stop-color="{accent}"/><stop offset="100%" stop-color="#CC5BDF"/>'
        f'</linearGradient></defs>'
        f'<rect x="6" y="10" width="32" height="22" rx="5" fill="#FC3548" fill-opacity="0.12" stroke="#FC3548" stroke-width="1.6"/>'
        f'<rect x="44" y="40" width="32" height="22" rx="5" fill="{accent}" fill-opacity="0.12" stroke="{accent}" stroke-width="1.6"/>'
        f'<rect x="82" y="10" width="32" height="22" rx="5" fill="#CC5BDF" fill-opacity="0.14" stroke="#CC5BDF" stroke-width="1.6"/>'
        f'<path d="M38 21H82M22 32V51H44M98 32V51H76" stroke="url(#brandGradSvg)" stroke-width="1.8" stroke-linecap="round"/>'
        f'<circle cx="60" cy="21" r="4" fill="url(#brandGradSvg)"/>'
        f'</svg>'
    )


def _theme_tokens(theme: str) -> dict[str, str]:
    if theme == "warm-paper":
        return {
            "bg": "#fffdf9",
            "surface": "#f7f3eb",
            "ink": "#1f1d1a",
            "muted": "#5c574e",
            "border": "#e5dccb",
            "accent": "#9a3412",
            "accent_text": "#9a3412",
            "accent_soft": "#fff1e6",
            "accent_2": "#0f766e",
            "brand_grad": "linear-gradient(135deg, #b45309 0%, #9a3412 100%)",
            "slide_dark": "#1f1a17",
            "slide_dark_2": "#3f2618",
        }
    return {
        "bg": "#F8F7FA",
        "surface": "#FFFFFF",
        "ink": "#14161D",
        "muted": "#55596A",
        "border": "#E5E0EC",
        "accent": "#D33184",
        "accent_text": "#B81D69",
        "accent_soft": "#FBF0F6",
        "accent_2": "#8B3AA8",
        "brand_grad": "linear-gradient(135deg, #FC3548 0%, #D33184 52%, #CC5BDF 100%)",
        "slide_dark": "#0D0E13",
        "slide_dark_2": "#161920",
    }


def _render_visual_block_html(asset: VisualAsset, accent: str, *, compact: bool = False) -> str:
    data_uri = _image_to_data_uri(asset.image_path) if asset.mode == "generated" else None
    if data_uri:
        max_h = "330px" if compact else "360px"
        return (
            f'<figure class="visual-figure">'
            f'<img src="{data_uri}" alt="{_esc(asset.title)}" style="max-height:{max_h};" />'
            f'<figcaption><strong>{_esc(asset.title)}</strong> — {_esc(asset.concept)}</figcaption>'
            f'</figure>'
        )
    return (
        f'<div class="prompt-card{" compact" if compact else ""}">'
        f'<div class="prompt-card-head">'
        f'<div class="prompt-card-meta">'
        f'<span class="pill-tag">Visual Prompt Card</span>'
        f'<h4>{_esc(asset.title)}</h4>'
        f'<p class="prompt-concept">{_esc(asset.concept)}</p>'
        f'</div>'
        f'<div class="prompt-svg">{_prompt_card_svg(accent)}</div>'
        f'</div>'
        f'<div class="prompt-body"><code>{_esc(asset.prompt)}</code></div>'
        f'<div class="prompt-foot">{_esc(asset.notes or "Paste this prompt into an image generator to render this textbook diagram.")}</div>'
        f'</div>'
    )


def render_notes_html(pkg: StructuredStudyPackage, *, theme: str = "modern-academic") -> str:
    """Render publication-grade A4 textbook HTML for Chrome headless PDF export."""
    t = _theme_tokens(theme)
    brand_logo_uri = _load_brand_logo_uri()
    cover_brand_html = (
        f'<div class="cover-brand">'
        f'<img src="{brand_logo_uri}" alt="Brand Logo" class="cover-logo" />'
        f'<span class="cover-badge">YouTube Lecture Study Notes</span>'
        f'</div>'
        if brand_logo_uri
        else '<span class="cover-badge">YouTube Lecture Study Notes</span>'
    )
    assets_by_chapter: dict[int, list[VisualAsset]] = {}
    for asset in pkg.visual_assets:
        assets_by_chapter.setdefault(asset.chapter_index, []).append(asset)

    # Table of Contents entries
    toc_rows: list[str] = []
    for ch in pkg.chapters:
        toc_rows.append(
            f'<a class="toc-item" href="#chapter-{ch.chapter_number}">'
            f'<span class="toc-num">{ch.chapter_number:02d}</span>'
            f'<span class="toc-title">{_esc(ch.title)}</span>'
            f'<span class="toc-dots"></span>'
            f'<span class="toc-time">{_esc(ch.timestamp_range)}</span>'
            f'</a>'
        )
    if pkg.web_sources:
        toc_rows.append(
            '<a class="toc-item" href="#web-enrichment">'
            '<span class="toc-num">W</span><span class="toc-title">Web Enrichment Supplement</span>'
            '<span class="toc-dots"></span><span class="toc-time">[Web]</span></a>'
        )
    if pkg.cheat_sheet:
        toc_rows.append(
            '<a class="toc-item" href="#cheat-sheet">'
            '<span class="toc-num">CS</span><span class="toc-title">Summary Cheat Sheet</span>'
            '<span class="toc-dots"></span><span class="toc-time">Review</span></a>'
        )
    if pkg.quiz:
        toc_rows.append(
            '<a class="toc-item" href="#revision-quiz">'
            '<span class="toc-num">Q</span><span class="toc-title">Revision Quiz &amp; Answer Key</span>'
            '<span class="toc-dots"></span><span class="toc-time">Self-Test</span></a>'
        )

    # Chapter HTML blocks
    chapter_blocks: list[str] = []
    for ch in pkg.chapters:
        subs_html = ""
        for sub in ch.subsections:
            bullets_html = ""
            if sub.bullets:
                items = "".join(f"<li>{_esc(b)}</li>" for b in sub.bullets)
                bullets_html = f'<ul class="clean-list">{items}</ul>'
            subs_html += (
                f'<section class="subsection">'
                f'<h3>{_esc(sub.heading)}</h3>'
                f'<p>{_esc(sub.summary)}</p>'
                f'{bullets_html}'
                f'</section>'
            )

        defs_html = ""
        if ch.definitions:
            def_cards = "".join(
                f'<div class="def-card"><strong>{_esc(d.get("term", "Concept"))}</strong>'
                f'<span>{_esc(d.get("definition", ""))}</span></div>'
                for d in ch.definitions
                if d.get("term") or d.get("definition")
            )
            if def_cards:
                defs_html = f'<div class="sub-label">Key Definitions</div><div class="def-grid">{def_cards}</div>'

        formulas_html = ""
        if ch.formulas:
            f_cards = "".join(
                f'<div class="formula-box">'
                f'{f"<div class=formula-label>{_esc(f.label)}</div>" if f.label else ""}'
                f'<div class="formula-expr">{_esc(f.expression)}</div>'
                f'{f"<div class=formula-exp>{_esc(f.explanation)}</div>" if f.explanation else ""}'
                f'</div>'
                for f in ch.formulas
            )
            formulas_html = f'<div class="sub-label">Key Formulas</div>{f_cards}'

        code_html = ""
        if ch.code_snippets:
            c_blocks = "".join(
                f'<div class="code-card">'
                f'<div class="code-head"><span>{_esc(cs.caption or "Code Example")}</span>'
                f'<span class="code-lang">{_esc(cs.language)}</span></div>'
                f'<pre><code>{_esc(cs.code)}</code></pre>'
                f'</div>'
                for cs in ch.code_snippets
            )
            code_html = f'<div class="sub-label">Code &amp; Implementation</div>{c_blocks}'

        examples_html = ""
        if ch.examples:
            ex_items = "".join(f"<li>{_esc(ex)}</li>" for ex in ch.examples)
            examples_html = f'<div class="callout example"><div class="callout-title">Worked Examples &amp; Applications</div><ul class="clean-list">{ex_items}</ul></div>'

        takeaways_html = ""
        if ch.key_takeaways:
            tk_items = "".join(f"<li>{_esc(tk)}</li>" for tk in ch.key_takeaways)
            takeaways_html = f'<div class="callout takeaway"><div class="callout-title">Chapter Takeaways</div><ul class="clean-list">{tk_items}</ul></div>'

        gaps_html = ""
        if ch.visual_gaps:
            gp_items = "".join(f"<li>{_esc(g)}</li>" for g in ch.visual_gaps)
            gaps_html = f'<div class="callout gap"><div class="callout-title">Referenced Visuals Flagged</div><ul class="clean-list">{gp_items}</ul></div>'

        visuals_html = "".join(
            _render_visual_block_html(asset, t["accent"])
            for asset in assets_by_chapter.get(ch.chapter_number, [])
        )

        chapter_blocks.append(
            f'<article class="chapter" id="chapter-{ch.chapter_number}">'
            f'<div class="chapter-header">'
            f'<div class="chapter-eyebrow">CHAPTER {ch.chapter_number:02d} &middot; {_esc(ch.timestamp_range)}</div>'
            f'<h2>{_esc(ch.title)}</h2>'
            f'</div>'
            f'<p class="chapter-overview">{_esc(ch.overview)}</p>'
            f'{defs_html}{subs_html}{formulas_html}{code_html}{examples_html}{visuals_html}{gaps_html}{takeaways_html}'
            f'</article>'
        )

    # Web enrichment supplement
    web_html = ""
    if pkg.web_sources:
        cards = "".join(
            f'<div class="web-card">'
            f'<div class="web-card-head"><span class="pill-tag web">{_esc(src.tag)}</span>'
            f'{f"<span class=web-ts>{_esc(src.timestamp_label)}</span>" if src.timestamp_label else ""}</div>'
            f'<h4>{_esc(src.title)}</h4>'
            f'<p>{_esc(src.snippet)}</p>'
            f'{f"<a class=web-url href={_esc(src.url)}>{_esc(src.url)}</a>" if src.url else ""}'
            f'</div>'
            for src in pkg.web_sources
        )
        web_html = (
            '<section class="chapter page-break" id="web-enrichment">'
            '<div class="chapter-header"><div class="chapter-eyebrow">SUPPLEMENTARY RESEARCH</div>'
            '<h2>Web Enrichment Supplement</h2></div>'
            '<p class="chapter-overview">External references retrieved to fill in diagrams, charts, or concepts briefly referenced on screen during the lecture.</p>'
            f'<div class="web-grid">{cards}</div>'
            '</section>'
        )

    # Cheat sheet
    cheat_html = ""
    if pkg.cheat_sheet:
        cards = "".join(
            f'<div class="cheat-item"><span class="cheat-idx">{i + 1:02d}</span><p>{_esc(item)}</p></div>'
            for i, item in enumerate(pkg.cheat_sheet)
        )
        cheat_html = (
            '<section class="chapter page-break" id="cheat-sheet">'
            '<div class="chapter-header"><div class="chapter-eyebrow">RAPID REVISION</div>'
            '<h2>Summary Cheat Sheet</h2></div>'
            f'<div class="cheat-grid">{cards}</div>'
            '</section>'
        )

    # Quiz + answer key
    quiz_html = ""
    if pkg.quiz:
        q_cards = []
        a_cards = []
        for idx, q in enumerate(pkg.quiz, start=1):
            opts = ""
            if q.options:
                opts = "<ol class='quiz-options'>" + "".join(f"<li>{_esc(opt)}</li>" for opt in q.options) + "</ol>"
            q_cards.append(
                f'<div class="quiz-card"><h4>Q{idx}. {_esc(q.question)}</h4>{opts}</div>'
            )
            a_cards.append(
                f'<div class="answer-card"><strong>Q{idx}:</strong> {_esc(q.answer)}'
                f'{f"<p>{_esc(q.explanation)}</p>" if q.explanation else ""}</div>'
            )
        quiz_html = (
            '<section class="chapter page-break" id="revision-quiz">'
            '<div class="chapter-header"><div class="chapter-eyebrow">SELF-ASSESSMENT</div>'
            '<h2>Revision Quiz &amp; Answer Key</h2></div>'
            f'{"".join(q_cards)}'
            '<div class="answer-key"><h3>Answer Key</h3>'
            f'{"".join(a_cards)}</div>'
            '</section>'
        )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>{_esc(pkg.title)} — Study Notes</title>
<style>
  @page {{
    size: A4 portrait;
    margin: 18mm 16mm 18mm 16mm;
    @top-left {{
      content: "{_esc(pkg.title[:58])}";
      font-family: "Segoe UI", system-ui, sans-serif;
      font-size: 8pt;
      color: #64748b;
    }}
    @top-right {{
      content: "Study Companion";
      font-family: "Segoe UI", system-ui, sans-serif;
      font-size: 8pt;
      color: #94a3b8;
    }}
    @bottom-left {{
      content: "{_esc(pkg.author_name)}";
      font-family: "Segoe UI", system-ui, sans-serif;
      font-size: 8pt;
      color: #94a3b8;
    }}
    @bottom-right {{
      content: "Page " counter(page) " of " counter(pages);
      font-family: "Segoe UI", system-ui, sans-serif;
      font-size: 8pt;
      color: #64748b;
    }}
  }}
  @page :first {{
    margin: 0;
    @top-left {{ content: none; }}
    @top-right {{ content: none; }}
    @bottom-left {{ content: none; }}
    @bottom-right {{ content: none; }}
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    padding: 0;
    background: {t["bg"]};
    color: {t["ink"]};
    font-family: "Segoe UI", -apple-system, BlinkMacSystemFont, "Helvetica Neue", Arial, sans-serif;
    font-size: 10pt;
    line-height: 1.58;
  }}
  .cover {{
    position: relative;
    width: 210mm;
    height: 296mm;
    padding: 24mm 22mm 22mm 22mm;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
    background:
      radial-gradient(circle at 92% 8%, rgba(204, 91, 223, 0.24) 0%, rgba(204, 91, 223, 0) 42%),
      radial-gradient(circle at 6% 96%, rgba(252, 53, 72, 0.22) 0%, rgba(252, 53, 72, 0) 44%),
      linear-gradient(155deg, {t["slide_dark"]} 0%, {t["slide_dark_2"]} 100%);
    color: #F5F6FA;
    page-break-after: always;
    overflow: hidden;
  }}
  .cover::before {{
    content: "";
    position: absolute;
    top: 0; left: 0; right: 0;
    height: 7px;
    background: {t["brand_grad"]};
  }}
  .cover-brand {{
    display: flex;
    align-items: center;
    gap: 14px;
    margin-bottom: 10px;
  }}
  .cover-logo {{
    width: 52px;
    height: 52px;
    border-radius: 13px;
    display: block;
    box-shadow: 0 8px 24px rgba(211, 49, 132, 0.34);
  }}
  .cover-badge {{
    display: inline-block;
    padding: 6px 14px;
    border-radius: 999px;
    background: rgba(211, 49, 132, 0.16);
    border: 1px solid rgba(234, 76, 154, 0.38);
    color: #F5F6FA;
    font-size: 8.5pt;
    font-weight: 600;
    letter-spacing: 0.08em;
    text-transform: uppercase;
  }}
  .cover h1 {{
    font-family: Georgia, "Cambria", "Times New Roman", serif;
    font-size: 32pt;
    line-height: 1.15;
    margin: 18px 0 14px 0;
    font-weight: 700;
  }}
  .cover-author {{
    font-size: 13pt;
    color: #cbd5e1;
    margin: 0 0 28px 0;
  }}
  .cover-summary {{
    background: rgba(255,255,255,0.08);
    border: 1px solid rgba(255,255,255,0.18);
    border-radius: 14px;
    padding: 20px 22px;
    font-size: 10.5pt;
    line-height: 1.6;
    color: #e2e8f0;
  }}
  .cover-meta-grid {{
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: 14px;
    border-top: 1px solid rgba(255,255,255,0.2);
    padding-top: 18px;
  }}
  .cover-meta-item .label {{
    font-size: 7.5pt;
    text-transform: uppercase;
    letter-spacing: 0.09em;
    color: #94a3b8;
  }}
  .cover-meta-item .val {{
    font-size: 10.5pt;
    font-weight: 600;
    color: #ffffff;
    margin-top: 3px;
  }}
  .toc-page {{
    page-break-after: always;
  }}
  .toc-page h2 {{
    font-family: Georgia, serif;
    font-size: 22pt;
    margin: 6px 0 18px 0;
    color: {t["ink"]};
    border-bottom: 2px solid {t["accent"]};
    padding-bottom: 8px;
  }}
  .toc-item {{
    display: flex;
    align-items: baseline;
    gap: 10px;
    text-decoration: none;
    color: {t["ink"]};
    padding: 9px 10px;
    border-radius: 8px;
    margin-bottom: 4px;
    background: {t["surface"]};
    border: 1px solid {t["border"]};
  }}
  .toc-num {{
    display: inline-block;
    min-width: 28px;
    text-align: center;
    padding: 2px 6px;
    border-radius: 5px;
    background: {t["brand_grad"]};
    color: #fff;
    font-size: 8pt;
    font-weight: 700;
  }}
  .toc-title {{ font-weight: 600; font-size: 10pt; }}
  .toc-dots {{ flex: 1; border-bottom: 1px dotted #cbd5e1; margin: 0 6px; }}
  .toc-time {{ font-size: 8.5pt; color: {t["muted"]}; font-family: "Cascadia Code", Consolas, monospace; }}
  .chapter {{ margin-bottom: 26px; }}
  .page-break {{ page-break-before: always; }}
  .chapter-header {{
    border-left: 4px solid {t["accent"]};
    padding-left: 14px;
    margin-bottom: 14px;
    page-break-after: avoid;
  }}
  .chapter-eyebrow {{
    font-size: 7.8pt;
    font-weight: 700;
    letter-spacing: 0.1em;
    color: {t["accent_text"]};
    margin-bottom: 4px;
  }}
  .chapter h2 {{
    font-family: Georgia, "Cambria", serif;
    font-size: 19pt;
    line-height: 1.22;
    margin: 0;
    color: {t["ink"]};
  }}
  .chapter-overview {{
    font-size: 10.3pt;
    color: {t["muted"]};
    margin: 0 0 14px 0;
  }}
  .subsection {{ margin: 14px 0; page-break-inside: avoid; }}
  .subsection h3 {{
    font-size: 12pt;
    margin: 0 0 5px 0;
    color: {t["ink"]};
  }}
  .sub-label {{
    font-size: 8pt;
    font-weight: 700;
    letter-spacing: 0.08em;
    text-transform: uppercase;
    color: {t["muted"]};
    margin: 14px 0 7px 0;
  }}
  ul.clean-list {{ margin: 6px 0 8px 0; padding-left: 18px; }}
  ul.clean-list li {{ margin-bottom: 4px; }}
  .def-grid {{
    display: grid;
    grid-template-columns: repeat(2, 1fr);
    gap: 10px;
    margin-bottom: 12px;
  }}
  .def-card {{
    background: {t["surface"]};
    border: 1px solid {t["border"]};
    border-radius: 8px;
    padding: 9px 12px;
    page-break-inside: avoid;
  }}
  .def-card strong {{ display: block; color: {t["accent"]}; font-size: 9.2pt; margin-bottom: 3px; }}
  .def-card span {{ font-size: 8.9pt; color: {t["ink"]}; }}
  .formula-box {{
    background: {t["accent_soft"]};
    border: 1px solid {t["border"]};
    border-left: 3px solid {t["accent"]};
    border-radius: 8px;
    padding: 10px 14px;
    margin-bottom: 8px;
    page-break-inside: avoid;
  }}
  .formula-label {{ font-size: 8pt; font-weight: 700; color: {t["accent"]}; margin-bottom: 3px; }}
  .formula-expr {{ font-family: "Cascadia Code", Consolas, monospace; font-size: 10.5pt; font-weight: 600; }}
  .formula-exp {{ font-size: 8.8pt; color: {t["muted"]}; margin-top: 4px; }}
  .code-card {{
    border: 1px solid #cbd5e1;
    border-radius: 8px;
    overflow: hidden;
    margin-bottom: 10px;
    page-break-inside: avoid;
  }}
  .code-head {{
    display: flex;
    justify-content: space-between;
    background: #161920;
    color: #F5F6FA;
    padding: 5px 12px;
    font-size: 8pt;
    font-weight: 600;
  }}
  .code-lang {{ color: #EA4C9A; text-transform: uppercase; }}
  pre {{
    margin: 0;
    padding: 10px 12px;
    background: #0D0E13;
    color: #F5F6FA;
    font-family: "Cascadia Code", Consolas, monospace;
    font-size: 8.4pt;
    white-space: pre-wrap;
    word-break: break-word;
  }}
  .callout {{
    border-radius: 9px;
    padding: 11px 14px;
    margin: 12px 0;
    page-break-inside: avoid;
    border: 1px solid {t["border"]};
  }}
  .callout.example {{ background: #F7F1FA; border-color: #E6CFEA; border-left: 3px solid #CC5BDF; }}
  .callout.takeaway {{ background: {t["accent_soft"]}; border-color: #F0C4DC; border-left: 3px solid {t["accent"]}; }}
  .callout.gap {{ background: #FFF5F5; border-color: #FBD0D5; border-left: 3px solid #FC3548; }}
  .callout-title {{
    font-size: 8.3pt;
    font-weight: 700;
    letter-spacing: 0.05em;
    text-transform: uppercase;
    margin-bottom: 4px;
    color: {t["ink"]};
  }}
  .visual-figure {{
    margin: 14px 0;
    padding: 12px;
    border: 1px solid {t["border"]};
    border-radius: 10px;
    background: {t["surface"]};
    text-align: center;
    page-break-inside: avoid;
  }}
  .visual-figure img {{ max-width: 100%; border-radius: 6px; }}
  .visual-figure figcaption {{ font-size: 8.5pt; color: {t["muted"]}; margin-top: 8px; }}
  .prompt-card {{
    margin: 14px 0;
    border: 1px dashed {t["accent"]};
    border-radius: 10px;
    background: {t["accent_soft"]};
    padding: 13px 15px;
    page-break-inside: avoid;
  }}
  .prompt-card-head {{ display: flex; justify-content: space-between; align-items: center; gap: 12px; }}
  .prompt-card-meta h4 {{ margin: 5px 0 2px 0; font-size: 10.5pt; color: {t["ink"]}; }}
  .prompt-concept {{ margin: 0; font-size: 8.7pt; color: {t["muted"]}; }}
  .prompt-body {{
    margin-top: 9px;
    background: #ffffff;
    border: 1px solid {t["border"]};
    border-radius: 7px;
    padding: 8px 10px;
    font-size: 8.4pt;
    color: #334155;
  }}
  .prompt-body code {{ font-family: "Segoe UI", sans-serif; white-space: pre-wrap; }}
  .prompt-foot {{ margin-top: 6px; font-size: 7.7pt; color: {t["muted"]}; font-style: italic; }}
  .pill-tag {{
    display: inline-block;
    padding: 2px 8px;
    border-radius: 999px;
    background: {t["brand_grad"]};
    color: #fff;
    font-size: 7.2pt;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.06em;
  }}
  .pill-tag.web {{ background: {t["accent_2"]}; }}
  .web-grid {{ display: grid; grid-template-columns: 1fr; gap: 10px; }}
  .web-card {{
    border: 1px solid {t["border"]};
    border-left: 3px solid {t["accent_2"]};
    border-radius: 8px;
    padding: 10px 13px;
    background: {t["surface"]};
    page-break-inside: avoid;
  }}
  .web-card-head {{ display: flex; justify-content: space-between; align-items: center; }}
  .web-ts {{ font-size: 8pt; color: {t["muted"]}; font-family: Consolas, monospace; }}
  .web-card h4 {{ margin: 5px 0 4px 0; font-size: 10.2pt; }}
  .web-card p {{ margin: 0 0 5px 0; font-size: 9pt; color: {t["muted"]}; }}
  .web-url {{ font-size: 7.8pt; color: {t["accent_2"]}; text-decoration: none; word-break: break-all; }}
  .cheat-grid {{ display: grid; grid-template-columns: repeat(2, 1fr); gap: 10px; }}
  .cheat-item {{
    display: flex;
    gap: 10px;
    align-items: flex-start;
    padding: 10px 12px;
    border: 1px solid {t["border"]};
    border-radius: 8px;
    background: {t["surface"]};
    page-break-inside: avoid;
  }}
  .cheat-idx {{
    font-weight: 800;
    font-size: 9pt;
    color: {t["accent"]};
    font-family: Consolas, monospace;
  }}
  .cheat-item p {{ margin: 0; font-size: 9.1pt; }}
  .quiz-card {{
    border: 1px solid {t["border"]};
    border-radius: 8px;
    padding: 10px 14px;
    margin-bottom: 9px;
    background: {t["surface"]};
    page-break-inside: avoid;
  }}
  .quiz-card h4 {{ margin: 0 0 6px 0; font-size: 10pt; }}
  .quiz-options {{ margin: 0; padding-left: 18px; font-size: 9.2pt; }}
  .answer-key {{
    margin-top: 16px;
    border-top: 2px solid {t["accent"]};
    padding-top: 10px;
  }}
  .answer-key h3 {{ margin: 0 0 8px 0; font-size: 13pt; color: {t["accent"]}; }}
  .answer-card {{
    padding: 7px 10px;
    margin-bottom: 6px;
    border-radius: 6px;
    background: {t["accent_soft"]};
    font-size: 8.9pt;
    page-break-inside: avoid;
  }}
  .answer-card p {{ margin: 3px 0 0 0; color: {t["muted"]}; }}
</style>
</head>
<body>
  <section class="cover">
    <div>
      {cover_brand_html}
      <h1>{_esc(pkg.title)}</h1>
      <p class="cover-author">{_esc(pkg.author_name)}</p>
      <div class="cover-summary">
        <strong>Executive Summary</strong><br /><br />
        {_esc(pkg.executive_summary or "Structured chapter-by-chapter study guide synthesized from the lecture transcript with timestamps, visual prompts, cheat sheet, and self-test quiz.")}
      </div>
    </div>
    <div class="cover-meta-grid">
      <div class="cover-meta-item">
        <div class="label">Duration</div>
        <div class="val">{_esc(pkg.duration_label or "N/A")}</div>
      </div>
      <div class="cover-meta-item">
        <div class="label">Chapters</div>
        <div class="val">{len(pkg.chapters)} Chapters</div>
      </div>
      <div class="cover-meta-item">
        <div class="label">Synthesized With</div>
        <div class="val">{_esc(pkg.model_used or "AI Pipeline")}</div>
      </div>
    </div>
  </section>

  <section class="toc-page">
    <div class="chapter-eyebrow">NAVIGATION</div>
    <h2>Table of Contents</h2>
    {"".join(toc_rows)}
  </section>

  {"".join(chapter_blocks)}
  {web_html}
  {cheat_html}
  {quiz_html}
</body>
</html>
"""


def render_slides_html(pkg: StructuredStudyPackage, *, theme: str = "modern-academic") -> str:
    """Render 16:9 landscape PPT-style slide deck HTML for Chrome headless PDF export."""
    t = _theme_tokens(theme)
    brand_logo_uri = _load_brand_logo_uri()
    footer_brand_html = (
        f'<span class="footer-brand"><img src="{brand_logo_uri}" alt="" class="footer-logo" />{_esc(pkg.title[:60])}</span>'
        if brand_logo_uri
        else f'<span>{_esc(pkg.title[:64])}</span>'
    )
    title_brand_html = (
        f'<div class="title-brand">'
        f'<img src="{brand_logo_uri}" alt="Brand Logo" class="title-logo" />'
        f'<div class="slide-pill">Lecture Deck &middot; {_esc(pkg.duration_label or "Study Edition")}</div>'
        f'</div>'
        if brand_logo_uri
        else f'<div class="slide-pill">Lecture Deck &middot; {_esc(pkg.duration_label or "Study Edition")}</div>'
    )
    assets_by_id = {a.id: a for a in pkg.visual_assets}
    total = max(1, len(pkg.slides))

    slide_sections: list[str] = []
    for slide in pkg.slides:
        footer = (
            f'<div class="slide-footer">'
            f'{footer_brand_html}'
            f'<span class="slide-num">{slide.slide_number:02d} / {total:02d}</span>'
            f'</div>'
        )
        if slide.kind == "title":
            slide_sections.append(
                f'<section class="slide slide-title">'
                f'{title_brand_html}'
                f'<h1>{_esc(slide.title)}</h1>'
                f'<p class="slide-subtitle">{_esc(slide.subtitle)}</p>'
                f'<div class="title-meta">'
                f'<span>{len(pkg.chapters)} Chapters</span>'
                f'<span>{len(pkg.slides)} Slides</span>'
                f'<span>{_esc(pkg.model_used)}</span>'
                f'</div>'
                f'</section>'
            )
            continue

        if slide.kind == "agenda":
            items = "".join(
                f'<div class="agenda-item"><span class="agenda-idx">{i + 1:02d}</span><span>{_esc(b)}</span></div>'
                for i, b in enumerate(slide.bullets[:8])
            )
            slide_sections.append(
                f'<section class="slide">'
                f'<div class="slide-top"><span class="slide-tag">{_esc(slide.section_tag or "OVERVIEW")}</span></div>'
                f'<h2>{_esc(slide.title)}</h2>'
                f'<div class="agenda-grid">{items}</div>'
                f'{f"<div class=takeaway-bar>{_esc(slide.takeaway)}</div>" if slide.takeaway else ""}'
                f'{footer}'
                f'</section>'
            )
            continue

        if slide.kind == "web_enrichment":
            cards = "".join(
                f'<div class="s-web-card">'
                f'<div class="s-web-tag">[Web Enrichment] {_esc(s.timestamp_label)}</div>'
                f'<h4>{_esc(s.title)}</h4>'
                f'<p>{_esc(s.snippet[:220])}</p>'
                f'</div>'
                for s in slide.sources[:4]
            )
            slide_sections.append(
                f'<section class="slide">'
                f'<div class="slide-top"><span class="slide-tag web">WEB ENRICHMENT</span></div>'
                f'<h2>{_esc(slide.title)}</h2>'
                f'<div class="s-web-grid">{cards}</div>'
                f'{f"<div class=takeaway-bar>{_esc(slide.takeaway)}</div>" if slide.takeaway else ""}'
                f'{footer}'
                f'</section>'
            )
            continue

        if slide.kind == "cheat_sheet":
            cards = "".join(
                f'<div class="s-cheat-card"><span class="s-cheat-idx">{i + 1:02d}</span><p>{_esc(b)}</p></div>'
                for i, b in enumerate(slide.bullets[:6])
            )
            slide_sections.append(
                f'<section class="slide">'
                f'<div class="slide-top"><span class="slide-tag">CHEAT SHEET</span></div>'
                f'<h2>{_esc(slide.title)}</h2>'
                f'<div class="s-cheat-grid">{cards}</div>'
                f'{footer}'
                f'</section>'
            )
            continue

        if slide.kind in {"quiz", "answers"}:
            if slide.kind == "quiz":
                cards = "".join(
                    f'<div class="s-quiz-card"><h4>Q{i + 1}. {_esc(q.question)}</h4>'
                    f'{"<ul>" + "".join(f"<li>{_esc(o)}</li>" for o in q.options[:4]) + "</ul>" if q.options else ""}'
                    f'</div>'
                    for i, q in enumerate(slide.quiz_items[:3])
                )
            else:
                cards = "".join(
                    f'<div class="s-quiz-card ans"><h4>{_esc(b)}</h4></div>'
                    for b in slide.bullets[:6]
                )
            slide_sections.append(
                f'<section class="slide">'
                f'<div class="slide-top"><span class="slide-tag">{"SELF-QUIZ" if slide.kind == "quiz" else "ANSWER KEY"}</span></div>'
                f'<h2>{_esc(slide.title)}</h2>'
                f'<div class="s-quiz-grid">{cards}</div>'
                f'{footer}'
                f'</section>'
            )
            continue

        # Standard concept / visual slide
        bullets_html = "".join(f"<li>{_esc(b)}</li>" for b in slide.bullets[:5])
        right_panel = ""
        asset = assets_by_id.get(slide.visual_asset_id or "")
        if asset is not None:
            right_panel = _render_visual_block_html(asset, t["accent"], compact=True)
        elif slide.code_snippet is not None:
            right_panel = (
                f'<div class="s-code-card">'
                f'<div class="code-head"><span>{_esc(slide.code_snippet.caption or "Code")}</span>'
                f'<span>{_esc(slide.code_snippet.language)}</span></div>'
                f'<pre><code>{_esc(slide.code_snippet.code[:520])}</code></pre>'
                f'</div>'
            )
        elif slide.formula is not None:
            right_panel = (
                f'<div class="s-formula-card">'
                f'<span class="pill-tag">Key Formula</span>'
                f'<div class="s-formula-expr">{_esc(slide.formula.expression)}</div>'
                f'<p>{_esc(slide.formula.explanation)}</p>'
                f'</div>'
            )
        elif slide.visual_prompt:
            right_panel = (
                f'<div class="prompt-card compact">'
                f'<div class="prompt-card-head"><span class="pill-tag">Visual Cue</span>{_prompt_card_svg(t["accent"])}</div>'
                f'<div class="prompt-body"><code>{_esc(slide.visual_prompt)}</code></div>'
                f'</div>'
            )

        body_class = "slide-cols" if right_panel else "slide-single"
        slide_sections.append(
            f'<section class="slide">'
            f'<div class="slide-top">'
            f'<span class="slide-tag">{_esc(slide.section_tag or "KEY CONCEPT")}</span>'
            f'{f"<span class=slide-ts>{_esc(slide.timestamp_range)}</span>" if slide.timestamp_range else ""}'
            f'</div>'
            f'<h2>{_esc(slide.title)}</h2>'
            f'<div class="{body_class}">'
            f'<div class="col-main"><ul class="slide-bullets">{bullets_html}</ul></div>'
            f'{f"<div class=col-side>{right_panel}</div>" if right_panel else ""}'
            f'</div>'
            f'{f"<div class=takeaway-bar><strong>Takeaway:</strong> {_esc(slide.takeaway)}</div>" if slide.takeaway else ""}'
            f'{footer}'
            f'</section>'
        )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>{_esc(pkg.title)} — Lecture Slides</title>
<style>
  @page {{
    size: 1280px 720px;
    margin: 0;
  }}
  * {{ box-sizing: border-box; }}
  html, body {{
    margin: 0;
    padding: 0;
    background: {t["bg"]};
    font-family: "Segoe UI", -apple-system, BlinkMacSystemFont, Arial, sans-serif;
    color: {t["ink"]};
  }}
  .slide {{
    position: relative;
    width: 1280px;
    height: 720px;
    padding: 46px 64px 64px 64px;
    overflow: hidden;
    page-break-after: always;
    display: flex;
    flex-direction: column;
    background: {t["bg"]};
  }}
  .slide:last-child {{ page-break-after: auto; }}
  .slide-title {{
    justify-content: center;
    background:
      radial-gradient(circle at 90% 14%, rgba(204, 91, 223, 0.28) 0%, rgba(204, 91, 223, 0) 38%),
      radial-gradient(circle at 8% 90%, rgba(252, 53, 72, 0.22) 0%, rgba(252, 53, 72, 0) 40%),
      linear-gradient(135deg, {t["slide_dark"]} 0%, {t["slide_dark_2"]} 100%);
    color: #F5F6FA;
    padding: 72px 86px;
  }}
  .slide-title::before {{
    content: "";
    position: absolute;
    top: 0; left: 0; right: 0;
    height: 8px;
    background: {t["brand_grad"]};
  }}
  .title-brand {{
    display: flex;
    align-items: center;
    gap: 18px;
    margin-bottom: 24px;
  }}
  .title-logo {{
    width: 64px;
    height: 64px;
    border-radius: 16px;
    display: block;
    box-shadow: 0 10px 28px rgba(211, 49, 132, 0.36);
  }}
  .slide-pill {{
    display: inline-block;
    align-self: center;
    padding: 8px 18px;
    border-radius: 999px;
    background: rgba(211, 49, 132, 0.16);
    border: 1px solid rgba(234, 76, 154, 0.40);
    font-size: 14px;
    font-weight: 600;
    letter-spacing: 0.08em;
    text-transform: uppercase;
  }}
  .slide-title h1 {{
    font-family: Georgia, "Cambria", serif;
    font-size: 52px;
    line-height: 1.12;
    margin: 0 0 18px 0;
    max-width: 1020px;
  }}
  .slide-subtitle {{ font-size: 24px; color: #cbd5e1; margin: 0 0 42px 0; }}
  .title-meta {{
    display: flex;
    gap: 28px;
    font-size: 16px;
    color: #e2e8f0;
    border-top: 1px solid rgba(255,255,255,0.22);
    padding-top: 22px;
  }}
  .slide-top {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin-bottom: 12px;
  }}
  .slide-tag {{
    display: inline-block;
    padding: 5px 13px;
    border-radius: 999px;
    background: {t["accent_soft"]};
    color: {t["accent_text"]};
    font-size: 12px;
    font-weight: 800;
    letter-spacing: 0.09em;
    text-transform: uppercase;
  }}
  .slide-tag.web {{ background: #F7F1FA; color: {t["accent_2"]}; }}
  .slide-ts {{ font-family: Consolas, monospace; font-size: 13px; color: {t["muted"]}; }}
  .slide h2 {{
    font-family: Georgia, "Cambria", serif;
    font-size: 34px;
    line-height: 1.18;
    margin: 0 0 22px 0;
    color: {t["ink"]};
    border-bottom: 2px solid {t["border"]};
    padding-bottom: 12px;
  }}
  .slide-cols {{
    display: grid;
    grid-template-columns: 1.15fr 0.85fr;
    gap: 34px;
    flex: 1;
    align-items: start;
  }}
  .slide-single {{ flex: 1; }}
  .slide-bullets {{
    margin: 4px 0 0 0;
    padding-left: 26px;
    font-size: 21px;
    line-height: 1.5;
  }}
  .slide-bullets li {{ margin-bottom: 14px; color: {t["ink"]}; }}
  .takeaway-bar {{
    margin-top: auto;
    margin-bottom: 12px;
    padding: 13px 18px;
    border-left: 5px solid {t["accent"]};
    background: {t["accent_soft"]};
    border-radius: 8px;
    font-size: 17px;
    color: {t["ink"]};
  }}
  .slide-footer {{
    position: absolute;
    bottom: 20px;
    left: 64px;
    right: 64px;
    display: flex;
    justify-content: space-between;
    align-items: center;
    font-size: 12px;
    color: #7B8094;
    border-top: 1px solid {t["border"]};
    padding-top: 8px;
  }}
  .footer-brand {{
    display: inline-flex;
    align-items: center;
    gap: 8px;
  }}
  .footer-logo {{
    width: 16px;
    height: 16px;
    border-radius: 4px;
    display: block;
  }}
  .slide-num {{ font-weight: 700; color: {t["accent_text"]}; font-family: Consolas, monospace; }}
  .agenda-grid {{
    display: grid;
    grid-template-columns: repeat(2, 1fr);
    gap: 16px;
    flex: 1;
    align-content: start;
  }}
  .agenda-item {{
    display: flex;
    align-items: center;
    gap: 14px;
    padding: 16px 20px;
    background: {t["surface"]};
    border: 1px solid {t["border"]};
    border-radius: 12px;
    font-size: 19px;
    font-weight: 600;
  }}
  .agenda-idx {{
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 38px;
    height: 38px;
    border-radius: 10px;
    background: {t["brand_grad"]};
    color: #fff;
    font-size: 15px;
    font-weight: 800;
    flex-shrink: 0;
  }}
  .visual-figure {{
    margin: 0;
    padding: 12px;
    border: 1px solid {t["border"]};
    border-radius: 12px;
    background: {t["surface"]};
    text-align: center;
  }}
  .visual-figure img {{ max-width: 100%; border-radius: 8px; }}
  .visual-figure figcaption {{ font-size: 13px; color: {t["muted"]}; margin-top: 8px; }}
  .prompt-card {{
    border: 2px dashed {t["accent"]};
    border-radius: 14px;
    background: {t["accent_soft"]};
    padding: 16px;
  }}
  .prompt-card-head {{ display: flex; justify-content: space-between; align-items: center; gap: 10px; }}
  .prompt-card-meta h4 {{ margin: 6px 0 4px 0; font-size: 17px; }}
  .prompt-concept {{ margin: 0; font-size: 13px; color: {t["muted"]}; }}
  .prompt-body {{
    margin-top: 10px;
    background: #fff;
    border: 1px solid {t["border"]};
    border-radius: 9px;
    padding: 10px 12px;
    font-size: 13px;
    line-height: 1.45;
    color: #334155;
  }}
  .prompt-body code {{ font-family: "Segoe UI", sans-serif; white-space: pre-wrap; }}
  .prompt-foot {{ margin-top: 8px; font-size: 11px; color: {t["muted"]}; font-style: italic; }}
  .pill-tag {{
    display: inline-block;
    padding: 3px 9px;
    border-radius: 999px;
    background: {t["brand_grad"]};
    color: #fff;
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 0.06em;
    text-transform: uppercase;
  }}
  .s-code-card {{ border-radius: 12px; overflow: hidden; border: 1px solid rgba(255,255,255,0.12); }}
  .code-head {{
    display: flex;
    justify-content: space-between;
    background: #161920;
    color: #F5F6FA;
    padding: 8px 14px;
    font-size: 12px;
    font-weight: 600;
  }}
  pre {{
    margin: 0;
    padding: 14px;
    background: #0D0E13;
    color: #F5F6FA;
    font-family: "Cascadia Code", Consolas, monospace;
    font-size: 13px;
    white-space: pre-wrap;
    word-break: break-word;
  }}
  .s-formula-card {{
    background: {t["accent_soft"]};
    border: 1px solid {t["border"]};
    border-top: 5px solid {t["accent"]};
    border-radius: 14px;
    padding: 24px;
  }}
  .s-formula-expr {{ font-family: Consolas, monospace; font-size: 24px; font-weight: 700; margin: 14px 0 10px 0; }}
  .s-formula-card p {{ margin: 0; font-size: 16px; color: {t["muted"]}; }}
  .s-web-grid, .s-cheat-grid {{
    display: grid;
    grid-template-columns: repeat(2, 1fr);
    gap: 18px;
    flex: 1;
    align-content: start;
  }}
  .s-web-card {{
    background: {t["surface"]};
    border: 1px solid {t["border"]};
    border-left: 4px solid {t["accent_2"]};
    border-radius: 12px;
    padding: 18px;
  }}
  .s-web-tag {{ font-size: 11px; font-weight: 800; color: {t["accent_2"]}; text-transform: uppercase; }}
  .s-web-card h4 {{ margin: 6px 0 8px 0; font-size: 18px; }}
  .s-web-card p {{ margin: 0; font-size: 14px; color: {t["muted"]}; line-height: 1.45; }}
  .s-cheat-card {{
    display: flex;
    gap: 14px;
    background: {t["surface"]};
    border: 1px solid {t["border"]};
    border-radius: 12px;
    padding: 18px;
  }}
  .s-cheat-idx {{ font-family: Consolas, monospace; font-size: 20px; font-weight: 800; color: {t["accent"]}; }}
  .s-cheat-card p {{ margin: 0; font-size: 16px; line-height: 1.45; }}
  .s-quiz-grid {{ display: grid; grid-template-columns: 1fr; gap: 14px; flex: 1; align-content: start; }}
  .s-quiz-card {{
    background: {t["surface"]};
    border: 1px solid {t["border"]};
    border-radius: 12px;
    padding: 16px 20px;
  }}
  .s-quiz-card.ans {{ background: {t["accent_soft"]}; border-color: #F0C4DC; }}
  .s-quiz-card h4 {{ margin: 0 0 8px 0; font-size: 18px; }}
  .s-quiz-card ul {{ margin: 0; padding-left: 22px; font-size: 15px; display: grid; grid-template-columns: repeat(2, 1fr); gap: 6px; }}
</style>
</head>
<body>
  {"".join(slide_sections)}
</body>
</html>
"""


def inject_pdf_bookmarks(pdf_path: Path, bookmark_targets: list[tuple[str, str]]) -> bool:
    """Inject clickable outline bookmarks into pdf_path using pypdf text matching."""
    if not bookmark_targets or not pdf_path.is_file():
        return False
    try:
        from pypdf import PdfReader, PdfWriter

        reader = PdfReader(str(pdf_path))
        total_pages = len(reader.pages)
        if total_pages == 0:
            return False

        page_texts = [(page.extract_text() or "").lower() for page in reader.pages]
        writer = PdfWriter()
        writer.append(reader)

        last_found = 0
        added = 0
        for label, needle in bookmark_targets:
            probe = " ".join(needle.lower().split())[:42]
            found_idx = None
            if probe:
                for i in range(last_found, total_pages):
                    if probe in " ".join(page_texts[i].split()):
                        found_idx = i
                        break
                if found_idx is None:
                    for i in range(total_pages):
                        if probe in " ".join(page_texts[i].split()):
                            found_idx = i
                            break
            target_idx = found_idx if found_idx is not None else min(last_found, total_pages - 1)
            writer.add_outline_item(title=label, page_number=target_idx)
            last_found = target_idx
            added += 1

        if added == 0:
            return False

        tmp_pdf = pdf_path.with_suffix(".bookmarked.tmp.pdf")
        with tmp_pdf.open("wb") as fh:
            writer.write(fh)
        tmp_pdf.replace(pdf_path)
        return True
    except Exception as exc:
        logger.warning("Failed to inject PDF bookmarks for %s: %s", pdf_path, exc)
        return False


def render_html_to_pdf(
    html_content: str,
    output_pdf: Path,
    *,
    browser_binary: str | None = None,
    timeout: float = 90.0,
) -> Path:
    """Render an HTML document to PDF using Chrome or Edge headless."""
    binary = browser_binary or find_browser_binary()
    if not binary:
        raise RuntimeError("No Chrome or Edge executable found for headless PDF rendering.")

    output_pdf.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="yt_notes_chrome_") as tmpdir:
        tmp_path = Path(tmpdir)
        html_file = tmp_path / "document.html"
        html_file.write_text(html_content, encoding="utf-8")
        user_data_dir = tmp_path / "profile"
        user_data_dir.mkdir(parents=True, exist_ok=True)

        last_err = ""
        for headless_flag in ("--headless=new", "--headless"):
            cmd = [
                binary,
                headless_flag,
                "--disable-gpu",
                "--no-sandbox",
                "--disable-dev-shm-usage",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-extensions",
                "--no-pdf-header-footer",
                f"--user-data-dir={user_data_dir}",
                f"--print-to-pdf={output_pdf}",
                html_file.as_uri(),
            ]
            try:
                proc = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    timeout=timeout,
                    check=False,
                )
                if output_pdf.is_file() and output_pdf.stat().st_size > 500:
                    return output_pdf
                last_err = (proc.stderr or proc.stdout or f"exit code {proc.returncode}").strip()
            except Exception as exc:
                last_err = str(exc)

        raise RuntimeError(f"Chrome headless PDF export failed: {last_err}")


def render_study_pdfs(
    pkg: StructuredStudyPackage,
    output_dir: Path,
    *,
    theme: str = "modern-academic",
    browser_binary: str | None = None,
) -> dict[str, Path]:
    """Render both notes.pdf (A4 book) and lecture.pdf (16:9 PPT slides) with bookmarks."""
    output_dir.mkdir(parents=True, exist_ok=True)

    notes_html = render_notes_html(pkg, theme=theme)
    slides_html = render_slides_html(pkg, theme=theme)

    notes_pdf = output_dir / "notes.pdf"
    lecture_pdf = output_dir / "lecture.pdf"

    render_html_to_pdf(notes_html, notes_pdf, browser_binary=browser_binary)
    notes_bookmarks: list[tuple[str, str]] = [("Cover", pkg.title), ("Table of Contents", "Table of Contents")]
    for ch in pkg.chapters:
        notes_bookmarks.append((f"{ch.chapter_number}. {ch.title}", ch.title))
    if pkg.web_sources:
        notes_bookmarks.append(("Web Enrichment Supplement", "Web Enrichment Supplement"))
    if pkg.cheat_sheet:
        notes_bookmarks.append(("Summary Cheat Sheet", "Summary Cheat Sheet"))
    if pkg.quiz:
        notes_bookmarks.append(("Revision Quiz & Answer Key", "Revision Quiz"))
    inject_pdf_bookmarks(notes_pdf, notes_bookmarks)

    render_html_to_pdf(slides_html, lecture_pdf, browser_binary=browser_binary)
    slide_bookmarks: list[tuple[str, str]] = [
        (f"Slide {s.slide_number}: {s.title[:52]}", s.title) for s in pkg.slides
    ]
    inject_pdf_bookmarks(lecture_pdf, slide_bookmarks)

    return {"notes.pdf": notes_pdf, "lecture.pdf": lecture_pdf}
