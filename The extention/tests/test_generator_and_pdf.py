import json
import tempfile
import unittest
from pathlib import Path

from backend.config import Settings, find_browser_binary
from backend.generator import StudyMaterialGenerator, group_segments_into_sections
from backend.images import ImageAssetService
from backend.llm import LLMGateway
from backend.pdf_chrome import render_notes_html, render_slides_html, render_study_pdfs
from backend.schemas import TranscriptSegment, VideoMetadata
from backend.web_search import WebSearcher


class TestGeneratorAndPDF(unittest.TestCase):
    def _segments(self) -> list[TranscriptSegment]:
        return [
            TranscriptSegment(
                text="Attention lets every token attend to all previous tokens using queries, keys, and values.",
                start=0.0,
                duration=8.0,
            ),
            TranscriptSegment(
                text="As you can see in this diagram, scaled dot-product attention divides by sqrt(d_k).",
                start=40.0,
                duration=9.0,
            ),
            TranscriptSegment(
                text="Multi-head attention runs several attention heads in parallel and concatenates their outputs.",
                start=95.0,
                duration=9.0,
            ),
        ]

    def test_section_budget_respects_qwen_vs_gemini(self):
        long_segs = [
            TranscriptSegment(text=("Token sequence explanation sentence. " * 25), start=i * 30.0, duration=20.0)
            for i in range(8)
        ]
        gemini_secs = group_segments_into_sections(long_segs, char_budget=9000, max_sections=12)
        qwen_secs = group_segments_into_sections(long_segs, char_budget=2600, max_sections=12)
        self.assertGreater(len(qwen_secs), len(gemini_secs))
        for sec in qwen_secs:
            self.assertLessEqual(len(sec.text), 2700)

    def test_end_to_end_generation_markdown_html_and_prompt_cards(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Settings(
                data_dir=Path(tmp) / "data",
                outputs_dir=Path(tmp) / "outputs",
                google_api_key="fake-key",
            )

            def fake_gemini(prompt: str, *_a) -> str:
                if "executive_summary" in prompt:
                    return json.dumps(
                        {
                            "executive_summary": "A concise guide to scaled dot-product and multi-head attention.",
                            "cheat_sheet": ["Scale dot products by sqrt(d_k)", "Parallel heads capture diverse relations"],
                            "quiz": [
                                {
                                    "question": "Why scale dot-product attention?",
                                    "options": ["A. Prevent softmax saturation", "B. Increase memory", "C. Remove keys", "D. Skip values"],
                                    "answer": "A. Prevent softmax saturation",
                                    "explanation": "Large magnitudes push softmax gradients toward zero.",
                                }
                            ],
                        }
                    )
                return json.dumps(
                    {
                        "title": "Scaled Dot-Product Attention",
                        "overview": "Explains Q, K, V projections and the scaling factor.",
                        "subsections": [
                            {
                                "heading": "Query-Key Similarity",
                                "summary": "Computes compatibility scores between tokens.",
                                "bullets": ["Multiply Q by K^T", "Divide by sqrt(d_k)", "Apply softmax"],
                            }
                        ],
                        "definitions": [{"term": "Self-Attention", "definition": "Relates positions within one sequence."}],
                        "formulas": [{"label": "Attention", "expression": "softmax(QK^T / sqrt(d_k)) V", "explanation": "Weighted value sum."}],
                        "code_snippets": [{"language": "python", "caption": "Attention score", "code": "scores = (Q @ K.T) / (d_k ** 0.5)"}],
                        "key_takeaways": ["Scaling keeps gradients well-behaved."],
                        "visual_gaps": ["Attention matrix diagram"],
                        "suggested_visual": "Scaled Dot-Product Attention Flowchart",
                        "image_prompt": "Clean vector flowchart showing Q, K, V entering MatMul, Scale, Softmax, and MatMul.",
                    }
                )

            gen = StudyMaterialGenerator(
                cfg,
                llm=LLMGateway(cfg, gemini_caller=fake_gemini),
                web_searcher=WebSearcher(
                    search_fn=lambda _q, _k: [
                        {"title": "Illustrated Transformer", "snippet": "Visual walkthrough.", "url": "https://example.com/transformer"}
                    ]
                ),
                image_service=ImageAssetService(cfg),  # falls back cleanly to prompt cards (no real API call)
            )
            meta = VideoMetadata(
                video_id="att12345678",
                url="https://www.youtube.com/watch?v=att12345678",
                title="Attention Mechanism Explained",
                author_name="AI Academy",
                duration_seconds=104.0,
            )

            pkg, files = gen.generate(
                meta,
                self._segments(),
                include_web_search=True,
                include_images=False,
                render_pdfs=False,
            )

            self.assertIn("notes.md", files)
            self.assertIn("image_prompts.md", files)
            self.assertTrue(files["notes.md"].is_file())
            self.assertTrue(files["image_prompts.md"].is_file())

            md_text = files["notes.md"].read_text(encoding="utf-8")
            self.assertIn("## Table of Contents", md_text)
            self.assertIn("[Web Enrichment]", md_text)
            self.assertIn("Visual Prompt Card", md_text)

            notes_html = render_notes_html(pkg)
            slides_html = render_slides_html(pkg)
            self.assertIn('href="#chapter-1"', notes_html)
            self.assertIn("1280px 720px", slides_html)
            self.assertIn("Visual Prompt Card", notes_html)

            # Real Chrome headless PDF smoke test if browser binary exists
            browser = find_browser_binary()
            if browser:
                try:
                    pdfs = render_study_pdfs(pkg, cfg.video_output_dir(meta.video_id), browser_binary=browser)
                    self.assertTrue(pdfs["notes.pdf"].is_file())
                    self.assertTrue(pdfs["lecture.pdf"].is_file())
                    self.assertGreater(pdfs["notes.pdf"].stat().st_size, 1000)
                    self.assertGreater(pdfs["lecture.pdf"].stat().st_size, 1000)
                except RuntimeError as exc:
                    # Standard sandbox environments may restrict browser subprocess launch.
                    self.skipTest(f"Chrome headless unavailable in current sandbox: {exc}")


if __name__ == "__main__":
    unittest.main()
