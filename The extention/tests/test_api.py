import hashlib
import tempfile
import time
import unittest
from pathlib import Path

from fastapi.testclient import TestClient
from langchain_core.embeddings import Embeddings

from backend.app import create_app
from backend.config import Settings
from backend.llm import LLMGateway
from backend.schemas import TranscriptSegment, VideoMetadata
from backend.vectorstore import VideoVectorStore


class FakeEmbeddings(Embeddings):
    def _vec(self, text: str) -> list[float]:
        vec = [0.0] * 12
        for token in text.lower().split():
            vec[int(hashlib.md5(token.encode()).hexdigest()[:8], 16) % 12] += 1.0
        norm = sum(v * v for v in vec) ** 0.5 or 1.0
        return [v / norm for v in vec]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._vec(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._vec(text)


class TestFastAPIEndpoints(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        self.cfg = Settings(
            data_dir=root / "data",
            outputs_dir=root / "outputs",
            google_api_key="test-key",
        )
        self.store = VideoVectorStore(self.cfg, embeddings=FakeEmbeddings())
        self.llm = LLMGateway(self.cfg, gemini_caller=lambda *_a: "Grounded answer citing [00:05].")

        class FakeGen:
            def generate(self, metadata, _segments, **kwargs):
                out_dir = root / "outputs" / metadata.video_id
                out_dir.mkdir(parents=True, exist_ok=True)
                notes_md = out_dir / "notes.md"
                notes_md.write_text("# Sample Notes", encoding="utf-8")
                if kwargs.get("on_progress"):
                    kwargs["on_progress"]("chapters", "Extracting chapters", 50, "Halfway done")
                from backend.schemas import StructuredStudyPackage

                pkg = StructuredStudyPackage(
                    video_id=metadata.video_id,
                    title=metadata.title,
                    author_name=metadata.author_name,
                    url=metadata.url,
                    model_used="Gemini (test)",
                )
                return pkg, {"notes.md": notes_md}

        self.app = create_app(
            self.cfg,
            vectorstore=self.store,
            llm=self.llm,
            generator=FakeGen(),
            metadata_fetcher=lambda vid: VideoMetadata(
                video_id=vid,
                url=f"https://www.youtube.com/watch?v={vid}",
                title="Test Lecture",
                author_name="Test Channel",
            ),
            transcript_fetcher=lambda _vid, languages=None: (
                [
                    TranscriptSegment(text="Gradient descent minimizes the loss function step by step.", start=5.0, duration=6.0),
                    TranscriptSegment(text="Learning rate controls the step size during updates.", start=20.0, duration=5.0),
                ],
                "en",
            ),
        )
        self.client = TestClient(self.app)

    def tearDown(self):
        self._tmp.cleanup()

    def test_health_and_settings(self):
        r = self.client.get("/api/health")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["status"], "ok")

        s = self.client.get("/api/settings")
        self.assertEqual(s.status_code, 200)
        self.assertNotIn("google_api_key", s.json())

        u = self.client.post("/api/settings", json={"retrieval_chunk_size": 1200, "retrieval_top_k": 6})
        self.assertEqual(u.status_code, 200)
        self.assertEqual(u.json()["retrieval_chunk_size"], 1200)
        self.assertEqual(u.json()["retrieval_top_k"], 6)

    def test_index_chat_generate_and_file_serving(self):
        # Index
        idx = self.client.post("/api/videos/index", json={"url": "https://youtu.be/abc12345678"})
        self.assertEqual(idx.status_code, 200)
        vid = idx.json()["video_id"]
        self.assertEqual(vid, "abc12345678")

        # Library
        lib = self.client.get("/api/videos")
        self.assertEqual(len(lib.json()["videos"]), 1)

        # Chat
        chat = self.client.post(f"/api/videos/{vid}/chat", json={"question": "What does gradient descent do?"})
        self.assertEqual(chat.status_code, 200)
        self.assertIn("[00:05]", chat.json()["answer"])
        self.assertGreaterEqual(len(chat.json()["citations"]), 1)

        hist = self.client.get(f"/api/videos/{vid}/chat")
        self.assertEqual(len(hist.json()["messages"]), 2)

        cleared = self.client.delete(f"/api/videos/{vid}/chat")
        self.assertTrue(cleared.json()["cleared"])
        self.assertEqual(len(self.client.get(f"/api/videos/{vid}/chat").json()["messages"]), 0)

        # Async generate & poll
        start = self.client.post(f"/api/videos/{vid}/generate", json={"include_web_search": False, "include_images": False})
        self.assertEqual(start.status_code, 200)
        job_id = start.json()["job_id"]

        status = None
        for _ in range(30):
            job_resp = self.client.get(f"/api/jobs/{job_id}")
            status = job_resp.json()["status"]
            if status in {"completed", "failed"}:
                break
            time.sleep(0.05)
        self.assertEqual(status, "completed")

        # Valid file serving
        f_ok = self.client.get(f"/api/videos/{vid}/files/notes.md")
        self.assertEqual(f_ok.status_code, 200)
        self.assertIn("Sample Notes", f_ok.text)

    def test_path_traversal_protection(self):
        for bad_name in ("..%2F..%2F.env", "..\\secret.txt", "notes/../../etc/passwd", ".."):
            resp = self.client.get(f"/api/videos/abc12345678/files/{bad_name}")
            self.assertIn(resp.status_code, (400, 403, 404))


if __name__ == "__main__":
    unittest.main()
