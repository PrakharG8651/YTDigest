import unittest

from backend.config import Settings
from backend.llm import LLMGateway, extract_json_payload
from backend.schemas import TranscriptSegment
from backend.web_search import WebSearcher, detect_visual_gaps


class TestLLMAndWebSearch(unittest.TestCase):
    def test_gemini_primary_succeeds(self):
        cfg = Settings(google_api_key="fake-key", gemini_model="gemini-test")
        gateway = LLMGateway(
            cfg,
            gemini_caller=lambda *_a: "Hello from Gemini",
            local_caller=lambda *_a: "Hello from Qwen",
        )
        res = gateway.generate("hi")
        self.assertEqual(res.text, "Hello from Gemini")
        self.assertEqual(res.model_used, "Gemini (gemini-test)")
        self.assertFalse(res.fallback_used)

    def test_gemini_error_falls_back_to_qwen(self):
        cfg = Settings(google_api_key="fake-key", gemini_model="gemini-test")

        def boom(*_a):
            raise RuntimeError("429 Quota exceeded")

        gateway = LLMGateway(
            cfg,
            gemini_caller=boom,
            local_caller=lambda prompt, *_a: f"Qwen handled: {prompt[:20]}",
        )
        res = gateway.generate("explain attention")
        self.assertTrue(res.text.startswith("Qwen handled:"))
        self.assertEqual(res.model_used, "Qwen Local")
        self.assertTrue(res.fallback_used)
        self.assertIn("429", res.error_reason or "")

    def test_force_local_uses_qwen_and_compact_budget(self):
        cfg = Settings(google_api_key="fake-key", qwen_section_char_budget=500)
        captured = {}

        def fake_local(prompt, *_a):
            captured["len"] = len(prompt)
            return "local ok"

        gateway = LLMGateway(
            cfg,
            gemini_caller=lambda *_a: self.fail("Gemini should not be called when force_local=True"),
            local_caller=fake_local,
        )
        long_prompt = "x" * 6000
        res = gateway.generate(long_prompt, force_local=True)
        self.assertEqual(res.model_used, "Qwen Local")
        self.assertFalse(res.fallback_used)
        self.assertLessEqual(captured["len"], 2000)

    def test_extract_json_payload_handles_fences_and_trailing_comma(self):
        raw = 'Sure! Here is JSON:\n```json\n{"title": "Intro", "items": [1, 2,],}\n```\nEnjoy.'
        parsed = extract_json_payload(raw)
        self.assertEqual(parsed["title"], "Intro")
        self.assertEqual(parsed["items"], [1, 2])

    def test_visual_gap_detection_and_enrichment(self):
        segments = [
            TranscriptSegment(text="Today we study transformers.", start=0.0, duration=4.0),
            TranscriptSegment(text="As you can see in this diagram, attention weights flow upward.", start=30.0, duration=6.0),
            TranscriptSegment(text="Look at this equation on the board right here.", start=35.0, duration=4.0),  # too close, deduped
            TranscriptSegment(text="On this chart we compare perplexity across model sizes.", start=90.0, duration=6.0),
        ]
        gaps = detect_visual_gaps(segments, video_title="Transformers Lecture", max_gaps=5)
        self.assertEqual(len(gaps), 2)
        self.assertEqual(gaps[0].timestamp_label, "00:30")
        self.assertEqual(gaps[1].timestamp_label, "01:30")

        searcher = WebSearcher(
            search_fn=lambda q, k: [
                {"title": f"Guide for {q[:20]}", "snippet": "Detailed visual explanation.", "url": f"https://example.com/{abs(hash(q)) % 999}"}
            ]
        )
        sources = searcher.enrich_gaps(gaps, video_title="Transformers Lecture", max_queries=2, results_per_query=1)
        self.assertEqual(len(sources), 2)
        self.assertEqual(sources[0].tag, "[Web Enrichment]")


if __name__ == "__main__":
    unittest.main()
