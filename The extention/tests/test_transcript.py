import unittest
from unittest.mock import patch

from backend.transcript import (
    NO_CAPTIONS_MESSAGE,
    NoCaptionsError,
    _is_no_captions_error,
    compute_duration_seconds,
    extract_video_id,
    fetch_transcript,
    format_timestamp,
    parse_timestamp,
)
from backend.schemas import TranscriptSegment


class TestTranscriptUtils(unittest.TestCase):
    def test_extract_video_id_variants(self):
        expected = "dQw4w9WgXcQ"
        samples = [
            "dQw4w9WgXcQ",
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=42s",
            "https://youtu.be/dQw4w9WgXcQ?si=abc123",
            "https://www.youtube.com/shorts/dQw4w9WgXcQ",
            "https://www.youtube.com/embed/dQw4w9WgXcQ?rel=0",
            "https://m.youtube.com/live/dQw4w9WgXcQ",
            "youtube.com/watch?v=dQw4w9WgXcQ",
        ]
        for url in samples:
            with self.subTest(url=url):
                self.assertEqual(extract_video_id(url), expected)

    def test_extract_video_id_invalid(self):
        for bad in ("", "not-a-url", "https://example.com/watch?v=short"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    extract_video_id(bad)

    def test_timestamp_roundtrip(self):
        self.assertEqual(format_timestamp(0), "00:00")
        self.assertEqual(format_timestamp(252), "04:12")
        self.assertEqual(format_timestamp(3725), "1:02:05")
        self.assertEqual(parse_timestamp("04:12"), 252.0)
        self.assertEqual(parse_timestamp("[1:02:05]"), 3725.0)

    def test_compute_duration(self):
        segs = [
            TranscriptSegment(text="Intro", start=0.0, duration=4.5),
            TranscriptSegment(text="Outro", start=120.0, duration=5.5),
        ]
        self.assertAlmostEqual(compute_duration_seconds(segs), 125.5)

    def test_no_captions_detection_and_message(self):
        class TranscriptsDisabled(Exception):
            pass

        self.assertTrue(_is_no_captions_error(TranscriptsDisabled("disabled")))
        self.assertTrue(_is_no_captions_error(RuntimeError("Subtitles are disabled for this video")))
        self.assertFalse(_is_no_captions_error(RuntimeError("HTTP 503 transient failure")))

        class FakeYTT:
            def list(self, _video_id):
                return []

        with patch("youtube_transcript_api.YouTubeTranscriptApi", FakeYTT):
            with self.assertRaises(NoCaptionsError) as ctx:
                fetch_transcript("dQw4w9WgXcQ")
        self.assertEqual(str(ctx.exception), NO_CAPTIONS_MESSAGE)


if __name__ == "__main__":
    unittest.main()
