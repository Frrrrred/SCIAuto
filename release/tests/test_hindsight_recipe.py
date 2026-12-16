"""Check the bundled Hindsight recipe without a Docker daemon or user credentials."""
import json
from pathlib import Path
import re
import unittest
from unittest.mock import Mock, call, patch


RECIPE = Path(__file__).resolve().parents[1] / "desktop" / "Dockerfile.hindsight"


class HindsightRecipe(unittest.TestCase):
    def test_memory_distribution_uses_clean_context_and_identifies_custom_build(self):
        recipe = RECIPE.read_text("utf-8")
        self.assertIn('org.opencontainers.image.title="SCIAutoMemory"', recipe)
        self.assertIn("SCIAutoMemory Control Plane", recipe)
        self.assertIn("Vectorize AI, Inc.", recipe)
        self.assertTrue(all(line.startswith("COPY <<") for line in recipe.splitlines()
                            if line.startswith("COPY")))

    def test_local_install_sources(self):
        recipe = RECIPE.read_text("utf-8")
        self.assertRegex(recipe, r"^ARG PYTHON_BASE=python:3\.12-slim@sha256:[a-f0-9]{64}\n")
        self.assertEqual(re.findall(r"^FROM (\S+)", recipe, re.M), ["${PYTHON_BASE}"])
        for blocked in ("ghcr.io", "git clone", "git+", "docker.sock", "COPY . ", "COPY /"):
            self.assertNotIn(blocked, recipe)
        self.assertIn("hindsight-api-slim==1.1.0 --hash=sha256:", recipe)
        self.assertIn("pg0-embedded==", recipe)
        self.assertIn("hindsight-control-plane-1.1.0.tgz", recipe)
        self.assertIn("sha512sum -c", recipe)
        self.assertIn("USER hindsight", recipe)
        self.assertNotRegex(recipe, r"(?i)(api_key|codex_home|llm_model|access_key|token)=")

    def test_cpu_models_match_hindsight_defaults_without_e5_prefixes(self):
        recipe = RECIPE.read_text("utf-8")
        for role in ("EMBEDDINGS", "RERANKER"):
            self.assertIn(f"HINDSIGHT_API_{role}_PROVIDER=onnx", recipe)
        for slug in ("BAAI/bge-small-en-v1.5", "cross-encoder/ms-marco-MiniLM-L-6-v2"):
            self.assertRegex(recipe, rf"{slug}/resolve/[a-f0-9]{{40}}")
        self.assertIn("HINDSIGHT_API_EMBEDDINGS_ONNX_POOLING=cls", recipe)
        self.assertIn('HINDSIGHT_API_EMBEDDINGS_ONNX_QUERY_PREFIX=""', recipe)
        self.assertIn('HINDSIGHT_API_EMBEDDINGS_ONNX_PASSAGE_PREFIX=""', recipe)
        self.assertIn("HF_HUB_OFFLINE=1", recipe)
        self.assertIn("HINDSIGHT_API_LLM_PROVIDER=none", recipe)

    def test_pg0_can_recognize_its_postgres_process(self):
        recipe = RECIPE.read_text("utf-8")
        self.assertRegex(recipe, r"install -y --no-install-recommends [^\n]*\bprocps\b")
        self.assertIn("ps -p $$ -o comm=", recipe)
        self.assertIn("HINDSIGHT_API_LLM_MAX_CONCURRENT=1", recipe)

    def test_both_services_must_be_ready(self):
        recipe = RECIPE.read_text("utf-8")
        probe = re.search(r"^COPY <<'PROBE' [^\n]+\n(.*?)\nPROBE$", recipe, re.M | re.S)
        self.assertIsNotNone(probe)
        source = compile(probe[1], "health.py", "exec")
        for code, api, web, succeeds in [
            (200, "healthy", 200, True), (200, "healthy", 307, True),
            (200, "healthy", 308, True), (200, "unhealthy", 200, False),
            (503, "healthy", 200, False), (200, "healthy", 500, False),
        ]:
            with self.subTest(code=code, api=api, web=web), patch("http.client.HTTPConnection") as http:
                db, console = Mock(status=code), Mock(status=web)
                db.read.return_value = json.dumps({"status": api}).encode()
                conn = http.return_value
                conn.getresponse.side_effect = [db, console]
                if succeeds:
                    exec(source, {})
                    self.assertEqual(http.call_args_list, [call("127.0.0.1", port, timeout=4) for port in (8888, 9999)])
                    self.assertEqual(conn.request.call_args_list, [call("GET", "/health/ready"), call("GET", "/")])
                    db.read.assert_called_once_with(65536)
                else:
                    with self.assertRaises(SystemExit):
                        exec(source, {})
                self.assertEqual(conn.close.call_count, http.call_count)
