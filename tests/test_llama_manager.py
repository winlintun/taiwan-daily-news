"""TDD tests for 1-hour LlamaServerManager lifecycle and webpage trigger."""

from __future__ import annotations

import asyncio
import sys
import unittest
from unittest.mock import MagicMock

from fastapi.testclient import TestClient

from taiwan_daily.app import create_app
from taiwan_daily.llama_manager import LlamaServerManager


class LlamaServerManagerTests(unittest.TestCase):
    def test_default_duration_is_one_hour(self) -> None:
        manager = LlamaServerManager(start_cmd="")
        self.assertEqual(manager.duration_seconds, 3600.0)
        status = manager.get_status()
        self.assertFalse(status["running"])
        self.assertEqual(status["duration_seconds"], 3600)

    def test_starts_on_open_stays_alive_until_timer_ends_then_shuts_down_and_restarts(
        self,
    ) -> None:
        cmd = f"{sys.executable} -c 'import time; time.sleep(30)'"

        async def exercise() -> None:
            manager = LlamaServerManager(start_cmd=cmd, duration_seconds=0.25)
            try:
                started = await manager.ensure_running()
                self.assertTrue(started)
                self.assertTrue(manager.is_running())
                first_pid = manager.pid
                self.assertIsNotNone(first_pid)

                # Calling ensure_running again before timer ends keeps the same running process
                await asyncio.sleep(0.08)
                reused = await manager.ensure_running()
                self.assertTrue(reused)
                self.assertTrue(manager.is_running())
                self.assertEqual(manager.pid, first_pid)

                # After timer ends, llama-server shuts down automatically
                await asyncio.sleep(0.30)
                self.assertFalse(manager.is_running())
                self.assertIsNone(manager.pid)

                # Opening webpage again re-runs llama-server with a fresh timer
                restarted = await manager.ensure_running()
                self.assertTrue(restarted)
                self.assertTrue(manager.is_running())
                self.assertIsNotNone(manager.pid)
                self.assertNotEqual(manager.pid, first_pid)
            finally:
                await manager.shutdown()

        asyncio.run(exercise())

    def test_opening_webpages_triggers_llama_manager_and_status_endpoint(self) -> None:
        fake_manager = MagicMock()
        fake_manager.ensure_running_soon = MagicMock()
        fake_manager.get_status.return_value = {
            "running": True,
            "remaining_seconds": 3590,
            "duration_seconds": 3600,
            "configured": True,
        }
        client = TestClient(create_app(llama_manager=fake_manager))

        self.assertEqual(client.get("/").status_code, 200)
        self.assertEqual(client.get("/school").status_code, 200)
        self.assertEqual(client.get("/translated").status_code, 200)
        self.assertEqual(fake_manager.ensure_running_soon.call_count, 3)

        status_resp = client.get("/api/llama/status")
        self.assertEqual(status_resp.status_code, 200)
        self.assertTrue(status_resp.json()["running"])
        self.assertEqual(status_resp.json()["duration_seconds"], 3600)


if __name__ == "__main__":
    unittest.main()
