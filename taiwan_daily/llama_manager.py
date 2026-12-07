"""On-demand 1-hour lifecycle manager for local llama-server."""

from __future__ import annotations

import asyncio
import logging
import os
import shlex
import signal
import time
from pathlib import Path
from typing import Any

from harness.env_loader import load_dotenv_file

logger = logging.getLogger(__name__)
DEFAULT_LLAMA_RUN_SECONDS = 3600.0


class LlamaServerManager:
    """Start llama-server when a user opens the webpage and shut it down after 1 hour."""

    def __init__(
        self,
        *,
        start_cmd: str | None = None,
        duration_seconds: float | None = None,
    ) -> None:
        load_dotenv_file(Path(__file__).resolve().parents[1] / ".env")
        raw_cmd = (
            start_cmd
            if start_cmd is not None
            else os.getenv("TAIWAN_DAILY_LLAMA_START_CMD", "")
        )
        self.start_cmd = raw_cmd.strip()
        if duration_seconds is not None:
            self.duration_seconds = float(duration_seconds)
        else:
            raw_dur = os.getenv(
                "TAIWAN_DAILY_LLAMA_RUN_SECONDS", str(int(DEFAULT_LLAMA_RUN_SECONDS))
            )
            try:
                self.duration_seconds = max(1.0, float(raw_dur))
            except ValueError:
                self.duration_seconds = DEFAULT_LLAMA_RUN_SECONDS
        self._process: asyncio.subprocess.Process | None = None
        self._shutdown_at: float = 0.0
        self._shutdown_task: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()

    @property
    def pid(self) -> int | None:
        if self._process is not None and self._process.returncode is None:
            return self._process.pid
        return None

    def is_running(self) -> bool:
        if self._process is None:
            return False
        if self._process.returncode is not None:
            self._process = None
            self._shutdown_at = 0.0
            return False
        return True

    def get_status(self) -> dict[str, Any]:
        running = self.is_running()
        remaining = max(0, int(self._shutdown_at - time.monotonic())) if running else 0
        return {
            "running": running,
            "pid": self.pid,
            "remaining_seconds": remaining,
            "duration_seconds": int(self.duration_seconds),
            "configured": bool(self.start_cmd),
        }

    def ensure_running_soon(self) -> None:
        """Schedule ensure_running() on the active event loop without blocking page rendering."""
        if not self.start_cmd:
            return
        if self.is_running() and time.monotonic() < self._shutdown_at:
            return
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(self.ensure_running())
        except RuntimeError:
            return

    async def ensure_running(self) -> bool:
        """Start llama-server with a 1-hour timer if not already running."""
        if not self.start_cmd:
            return False
        async with self._lock:
            if self.is_running() and time.monotonic() < self._shutdown_at:
                return True
            args = shlex.split(self.start_cmd)
            if not args:
                return False
            try:
                self._process = await asyncio.create_subprocess_exec(
                    *args,
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL,
                    start_new_session=True,
                )
            except OSError as exc:
                logger.warning("Failed to start llama-server (%s): %s", args[0], exc)
                self._process = None
                self._shutdown_at = 0.0
                return False
            self._shutdown_at = time.monotonic() + self.duration_seconds
            self._schedule_shutdown(self._shutdown_at)
            logger.info(
                "Started llama-server (pid=%s) for %ss",
                self._process.pid,
                int(self.duration_seconds),
            )
            return True

    def _schedule_shutdown(self, expected_deadline: float) -> None:
        if self._shutdown_task is not None and not self._shutdown_task.done():
            self._shutdown_task.cancel()
        delay = max(0.0, expected_deadline - time.monotonic())

        async def _timer() -> None:
            try:
                await asyncio.sleep(delay)
                if self._shutdown_at <= expected_deadline and time.monotonic() >= self._shutdown_at:
                    await self.shutdown()
            except asyncio.CancelledError:
                return

        try:
            self._shutdown_task = asyncio.create_task(_timer())
        except RuntimeError:
            self._shutdown_task = None

    async def shutdown(self) -> None:
        """Terminate the managed llama-server process group cleanly."""
        async with self._lock:
            current_task = asyncio.current_task()
            if (
                self._shutdown_task is not None
                and self._shutdown_task is not current_task
                and not self._shutdown_task.done()
            ):
                self._shutdown_task.cancel()
            self._shutdown_task = None
            proc = self._process
            self._process = None
            self._shutdown_at = 0.0
            if proc is None or proc.returncode is not None:
                return
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                return
            except OSError:
                proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), timeout=5.0)
            except TimeoutError:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except OSError:
                    proc.kill()
                await asyncio.wait_for(proc.wait(), timeout=2.0)
            logger.info("Stopped llama-server (pid=%s) after timer expiry", proc.pid)
