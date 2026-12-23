import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class TestDockerConfig(unittest.TestCase):
    def test_dockerignore_excludes_secrets_and_state(self):
        path = ROOT / ".dockerignore"
        self.assertTrue(path.is_file(), ".dockerignore missing")
        lines = {line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip() and not line.strip().startswith("#")}
        for required in (".env", "data/", "outputs/", "extension/", "tests/", "docs/", ".git/"):
            self.assertIn(required, lines, f"Missing {required} in .dockerignore")

    def test_dockerfile_configures_chromium_and_nonroot_user(self):
        path = ROOT / "Dockerfile"
        self.assertTrue(path.is_file(), "Dockerfile missing")
        content = path.read_text(encoding="utf-8")
        for needle in (
            "chromium",
            "fonts-liberation",
            "fonts-dejavu-core",
            "libgomp1",
            "CHROME_PATH=/usr/bin/chromium",
            "USER appuser",
            "HEALTHCHECK",
            "0.0.0.0",
            "8765",
        ):
            self.assertIn(needle, content, f"Missing {needle!r} in Dockerfile")

    def test_compose_binds_localhost_and_overrides_linux_paths(self):
        path = ROOT / "docker-compose.yml"
        self.assertTrue(path.is_file(), "docker-compose.yml missing")
        content = path.read_text(encoding="utf-8")
        for needle in (
            "127.0.0.1:8765:8765",
            "HOST=0.0.0.0",
            "LOCAL_QWEN_PATH=/models/qwen",
            "CHROME_PATH=/usr/bin/chromium",
            "./data:/app/data",
            "./outputs:/app/outputs",
            "hf_cache:/home/appuser/.cache/huggingface",
            "shm_size:",
            "restart: unless-stopped",
        ):
            self.assertIn(needle, content, f"Missing {needle!r} in docker-compose.yml")

    def test_gpu_override_reserves_nvidia_device(self):
        path = ROOT / "docker-compose.gpu.yml"
        self.assertTrue(path.is_file(), "docker-compose.gpu.yml missing")
        content = path.read_text(encoding="utf-8")
        self.assertIn("cu124", content)
        self.assertIn("driver: nvidia", content)
        self.assertIn("gpu", content)


if __name__ == "__main__":
    unittest.main()
