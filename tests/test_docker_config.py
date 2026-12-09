"""Validation tests for Ubuntu Linux Server Docker development setup."""

from __future__ import annotations

import unittest
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]


class DockerDevSetupTests(unittest.TestCase):
    def test_dockerfile_uses_non_root_user_healthcheck_and_proxy_headers(self) -> None:
        dockerfile = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("FROM python:3.12-slim", dockerfile)
        self.assertIn("USER appuser", dockerfile)
        self.assertIn("HEALTHCHECK", dockerfile)
        self.assertIn("--reload", dockerfile)
        self.assertIn("--proxy-headers", dockerfile)

    def test_docker_compose_binds_localhost_for_cloudflare_tunnel_and_mounts_volumes(self) -> None:
        compose = yaml.safe_load((REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
        service = compose["services"]["taiwan-daily"]
        self.assertIn("127.0.0.1:${TAIWAN_DAILY_PORT:-8088}:8000", service["ports"])
        self.assertIn("host.docker.internal:host-gateway", service["extra_hosts"])
        self.assertIn("./instance:/app/instance", service["volumes"])
        self.assertIn("./taiwan_daily:/app/taiwan_daily", service["volumes"])
        self.assertIn(".env", service["env_file"])
        self.assertEqual(service["restart"], "unless-stopped")

    def test_dockerignore_excludes_secrets_and_git(self) -> None:
        dockerignore = (REPO_ROOT / ".dockerignore").read_text(encoding="utf-8")
        self.assertIn(".env", dockerignore)
        self.assertIn(".git", dockerignore)
        self.assertIn(".venv", dockerignore)

    def test_requirements_include_defusedxml_for_docker_runtime(self) -> None:
        reqs = (REPO_ROOT / "requirements.txt").read_text(encoding="utf-8")
        self.assertIn("defusedxml", reqs)
        self.assertIn("fastapi", reqs)
        self.assertIn("uvicorn", reqs)
        self.assertIn("psycopg[binary]", reqs)

    def test_docker_disables_hy_mt_auto_and_includes_ollama_scripts(self) -> None:
        dockerfile = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("COPY scripts /app/scripts", dockerfile)
        self.assertIn("TAIWAN_DAILY_ENABLE_HY_MT_AUTO=false", dockerfile)

        compose = yaml.safe_load((REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
        service = compose["services"]["taiwan-daily"]
        self.assertIn("./scripts:/app/scripts", service["volumes"])
        self.assertEqual(
            str(service["environment"].get("TAIWAN_DAILY_ENABLE_HY_MT_AUTO", "")).lower(),
            "false",
        )
        self.assertNotIn("TAIWAN_DAILY_LLAMA_ENDPOINT", service["environment"])


if __name__ == "__main__":
    unittest.main()
