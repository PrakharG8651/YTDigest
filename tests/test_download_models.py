import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import download_models


class TestDownloadModels(unittest.TestCase):
    def test_update_env_key_preserves_other_entries(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            env_path = Path(tmpdir) / ".env"
            env_path.write_text(
                "GOOGLE_API_KEY=secret-keep-me\nLOCAL_QWEN_PATH=old\nPORT=8765\n",
                encoding="utf-8",
            )
            download_models.update_env_key(env_path, "LOCAL_QWEN_PATH", r"C:\Models\Qwen")
            download_models.update_env_key(env_path, "LOCAL_EMBEDDING_MODEL", "sentence-transformers/all-MiniLM-L6-v2")

            content = env_path.read_text(encoding="utf-8")
            self.assertIn("GOOGLE_API_KEY=secret-keep-me", content)
            self.assertIn(r"LOCAL_QWEN_PATH=C:\Models\Qwen", content)
            self.assertIn("LOCAL_EMBEDDING_MODEL=sentence-transformers/all-MiniLM-L6-v2", content)
            self.assertNotIn("LOCAL_QWEN_PATH=old", content)

    def test_download_qwen_skips_when_config_exists(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            target = Path(tmpdir)
            (target / "config.json").write_text("{}", encoding="utf-8")
            with patch("huggingface_hub.snapshot_download") as mock_dl:
                result = download_models.download_qwen("Qwen/Qwen2.5-1.5B-Instruct", target)
            mock_dl.assert_not_called()
            self.assertEqual(result, target.resolve())

    def test_main_write_env_uses_resolved_paths(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            qwen_dir = root / "models" / "Qwen"
            qwen_dir.mkdir(parents=True)
            (qwen_dir / "config.json").write_text("{}", encoding="utf-8")

            with patch.object(download_models, "PROJECT_ROOT", root), patch.object(
                download_models, "download_embeddings", return_value="sentence-transformers/all-MiniLM-L6-v2"
            ):
                rc = download_models.main(["--qwen-dir", str(qwen_dir), "--write-env"])

            self.assertEqual(rc, 0)
            env_text = (root / ".env").read_text(encoding="utf-8")
            self.assertIn(f"LOCAL_QWEN_PATH={qwen_dir.resolve()}", env_text)
            self.assertIn("LOCAL_EMBEDDING_MODEL=sentence-transformers/all-MiniLM-L6-v2", env_text)


if __name__ == "__main__":
    unittest.main()
