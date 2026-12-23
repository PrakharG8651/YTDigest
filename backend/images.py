"""Visual asset generation via Gemini Imagen/Image API with styled prompt-card fallback."""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any, Callable

from .config import Settings, settings as default_settings
from .schemas import ChapterSummary, VisualAsset

logger = logging.getLogger(__name__)


def _slugify(text: str, max_len: int = 36) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return (slug[:max_len].strip("-")) or "diagram"


def _build_default_prompt(chapter: ChapterSummary, video_title: str) -> str:
    subject = chapter.suggested_visual or chapter.title
    key_terms = ", ".join(chapter.key_takeaways[:3]) if chapter.key_takeaways else chapter.overview[:140]
    return (
        f"Clean editorial textbook vector diagram illustrating '{subject}' "
        f"from the lecture '{video_title}'. "
        f"Highlight core relationships: {key_terms}. "
        f"Flat modern academic illustration, crisp geometric nodes and directional arrows, "
        f"white background, obsidian slate (#0D0E13), rose magenta (#D33184), coral red (#FC3548), "
        f"and orchid violet (#CC5BDF) accents, clear uncluttered visual hierarchy, "
        f"no tiny illegible text."
    )


def build_visual_requests(
    chapters: list[ChapterSummary],
    video_title: str,
    max_assets: int = 4,
) -> list[VisualAsset]:
    """Build up to max_assets VisualAsset specifications from structured chapters."""
    assets: list[VisualAsset] = []
    for idx, ch in enumerate(chapters):
        if len(assets) >= max_assets:
            break
        concept = (ch.suggested_visual or ch.title).strip()
        prompt = (ch.image_prompt or "").strip() or _build_default_prompt(ch, video_title)
        asset_id = f"fig-{idx + 1}-{_slugify(ch.title, 24)}"
        assets.append(
            VisualAsset(
                id=asset_id,
                title=f"Figure {len(assets) + 1}: {ch.title}",
                concept=concept,
                prompt=prompt,
                chapter_index=ch.chapter_number,
                mode="prompt_card",
            )
        )
    return assets


class ImageAssetService:
    """Generates educational diagrams via Gemini API or falls back cleanly to prompt cards."""

    def __init__(
        self,
        cfg: Settings | None = None,
        *,
        image_bytes_fn: Callable[[str], bytes] | None = None,
    ) -> None:
        self.cfg = cfg or default_settings
        self._image_bytes_fn = image_bytes_fn

    def _try_gemini_image(self, prompt: str) -> bytes:
        if self._image_bytes_fn is not None:
            return self._image_bytes_fn(prompt)

        if not self.cfg.has_gemini_key:
            raise RuntimeError("GOOGLE_API_KEY is not configured for image generation.")

        from google import genai
        from google.genai import types

        client = genai.Client(api_key=self.cfg.google_api_key)
        model = self.cfg.gemini_image_model

        # Path 1: Imagen models (generate_images)
        if "imagen" in model.lower() and hasattr(client.models, "generate_images"):
            response = client.models.generate_images(
                model=model,
                prompt=prompt,
                config=types.GenerateImagesConfig(
                    number_of_images=1,
                    output_mime_type="image/png",
                ),
            )
            generated = getattr(response, "generated_images", None) or []
            if generated:
                img_obj = getattr(generated[0], "image", None)
                raw = getattr(img_obj, "image_bytes", None)
                if raw:
                    return bytes(raw)

        # Path 2: Multimodal Gemini image models (generate_content)
        response = client.models.generate_content(
            model=model,
            contents=prompt,
            config=types.GenerateContentConfig(response_modalities=["IMAGE", "TEXT"]),
        )
        for cand in getattr(response, "candidates", None) or []:
            content = getattr(cand, "content", None)
            for part in getattr(content, "parts", None) or []:
                inline = getattr(part, "inline_data", None)
                data = getattr(inline, "data", None) if inline is not None else None
                if data:
                    return bytes(data)

        raise RuntimeError(f"Model '{model}' did not return image bytes.")

    def generate_assets(
        self,
        video_id: str,
        video_title: str,
        chapters: list[ChapterSummary],
        *,
        enabled: bool = True,
        output_dir: Path | None = None,
        max_assets: int = 4,
    ) -> tuple[list[VisualAsset], Path]:
        """Generate images when possible, otherwise save prompt cards and image_prompts.md."""
        target_dir = output_dir or self.cfg.video_output_dir(video_id)
        assets_dir = target_dir / "assets"
        target_dir.mkdir(parents=True, exist_ok=True)

        assets = build_visual_requests(chapters, video_title, max_assets=max_assets)
        can_try_api = enabled and (self.cfg.has_gemini_key or self._image_bytes_fn is not None)

        api_failed_once = False
        for asset in assets:
            if not can_try_api or api_failed_once:
                if not enabled:
                    asset.notes = "Image generation disabled — prompt card ready for any image tool."
                elif not can_try_api:
                    asset.notes = "GOOGLE_API_KEY not configured — prompt card ready for any image tool."
                else:
                    asset.notes = "Image API unavailable — prompt card fallback used."
                continue

            try:
                raw_bytes = self._try_gemini_image(asset.prompt)
                if not raw_bytes:
                    raise RuntimeError("Empty image bytes returned.")
                assets_dir.mkdir(parents=True, exist_ok=True)
                filename = f"{asset.id}.png"
                img_path = assets_dir / filename
                img_path.write_bytes(raw_bytes)
                asset.image_filename = f"assets/{filename}"
                asset.image_path = str(img_path)
                asset.mode = "generated"
                asset.notes = f"Generated via {self.cfg.gemini_image_model}."
            except Exception as exc:
                logger.warning("Image generation failed for %s: %s", asset.id, exc)
                asset.mode = "prompt_card"
                asset.notes = f"Prompt card fallback ({str(exc)[:120]})."
                api_failed_once = True

        prompts_path = target_dir / "image_prompts.md"
        prompts_path.write_text(
            render_image_prompts_markdown(video_title, video_id, assets),
            encoding="utf-8",
        )
        return assets, prompts_path


def render_image_prompts_markdown(video_title: str, video_id: str, assets: list[VisualAsset]) -> str:
    """Create a polished markdown file with ready-to-use diagram generation prompts."""
    lines = [
        f"# Visual Diagram Prompts — {video_title}",
        "",
        f"> **Video ID:** `{video_id}`  ",
        "> Use these prompts in Gemini Imagen, Midjourney, ChatGPT, or Canva Magic Media if images were not auto-generated.",
        "",
    ]
    if not assets:
        lines.append("_No visual diagram prompts were identified for this lecture._")
        return "\n".join(lines) + "\n"

    for asset in assets:
        status_badge = "Generated PNG" if asset.mode == "generated" else "Prompt Card (Ready to Use)"
        lines.extend(
            [
                f"## {asset.title}",
                "",
                f"- **Status:** {status_badge}",
                f"- **Chapter:** {asset.chapter_index}",
                f"- **Concept:** {asset.concept}",
            ]
        )
        if asset.image_filename:
            lines.append(f"- **File:** `{asset.image_filename}`")
        if asset.notes:
            lines.append(f"- **Notes:** {asset.notes}")
        lines.extend(
            [
                "",
                "```text",
                asset.prompt,
                "```",
                "",
                "---",
                "",
            ]
        )
    return "\n".join(lines)
