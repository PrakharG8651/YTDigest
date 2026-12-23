import hashlib
import tempfile
import unittest
from pathlib import Path

from langchain_core.embeddings import Embeddings

from backend.config import Settings
from backend.schemas import ChatMessage, TranscriptSegment, VideoMetadata
from backend.vectorstore import VideoVectorStore, build_timestamped_documents


class FakeEmbeddings(Embeddings):
    """Deterministic lightweight embeddings for fast offline FAISS tests."""

    def _vec(self, text: str) -> list[float]:
        dims = 16
        vec = [0.0] * dims
        for word in text.lower().split():
            h = int(hashlib.md5(word.encode("utf-8")).hexdigest()[:8], 16)
            vec[h % dims] += 1.0
        norm = sum(x * x for x in vec) ** 0.5 or 1.0
        return [x / norm for x in vec]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._vec(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._vec(text)


class TestVectorStore(unittest.TestCase):
    def _sample_segments(self) -> list[TranscriptSegment]:
        return [
            TranscriptSegment(
                text="Welcome to the neural networks lecture. Today we cover backpropagation and gradient descent.",
                start=0.0,
                duration=8.0,
            ),
            TranscriptSegment(
                text="The chain rule lets us propagate error gradients backward through each hidden layer efficiently.",
                start=45.0,
                duration=9.0,
            ),
            TranscriptSegment(
                text="Learning rate schedules such as cosine annealing stabilize convergence during late epochs.",
                start=120.0,
                duration=10.0,
            ),
        ]

    def test_timestamped_chunking_preserves_bounds(self):
        segs = self._sample_segments()
        docs = build_timestamped_documents("vid12345678", segs, chunk_size=140, chunk_overlap=30)
        self.assertGreaterEqual(len(docs), 2)
        self.assertEqual(docs[0].metadata["video_id"], "vid12345678")
        self.assertEqual(docs[0].metadata["start_time"], 0.0)
        self.assertGreater(docs[-1].metadata["start_time"], 0.0)
        for doc in docs:
            self.assertLessEqual(doc.metadata["start_time"], doc.metadata["end_time"])

    def test_faiss_persistence_search_and_chat_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Settings(
                data_dir=Path(tmp) / "data",
                outputs_dir=Path(tmp) / "outputs",
                retrieval_chunk_size=140,
                retrieval_chunk_overlap=30,
            )
            store = VideoVectorStore(cfg, embeddings=FakeEmbeddings())
            meta = VideoMetadata(
                video_id="vid12345678",
                url="https://www.youtube.com/watch?v=vid12345678",
                title="Backprop Basics",
                author_name="ML Channel",
            )
            saved = store.index_video(meta, self._sample_segments())
            self.assertTrue(store.exists("vid12345678"))
            self.assertGreater(saved.chunk_count, 0)

            hits = store.similarity_search("vid12345678", "cosine annealing learning rate", k=2)
            self.assertEqual(len(hits), 2)
            self.assertTrue(all(h.timestamp_label for h in hits))

            # Library listing
            videos = store.list_videos()
            self.assertEqual(len(videos), 1)
            self.assertEqual(videos[0].title, "Backprop Basics")

            # Chat history append / get / clear
            store.append_chat_messages(
                "vid12345678",
                [
                    ChatMessage(role="user", content="What is cosine annealing?"),
                    ChatMessage(role="assistant", content="A schedule [02:00].", model_used="Qwen Local"),
                ],
            )
            self.assertEqual(len(store.get_chat_history("vid12345678")), 2)
            store.clear_chat_history("vid12345678")
            self.assertEqual(store.get_chat_history("vid12345678"), [])


if __name__ == "__main__":
    unittest.main()
