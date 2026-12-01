"""Background export generation and the periodic cleanup sweep (Module 16).

One ``ExportJobRunner`` per process (``app.state.export_runner``). ``submit``
schedules a queued export as an asyncio task on the application's event loop;
the task opens its own database session, builds the same services the request
path uses (``build_export_service``) and calls ``ExportService.run_background``,
which re-checks permissions before generating. Heavy work runs in a worker
thread, so the event loop stays responsive.

The cleanup loop runs every ``EXPORT_CLEANUP_INTERVAL_SECONDS``: it expires
files past their retention, marks interrupted jobs failed (for example after a
restart) and deletes files that no export references.

Limitations: tasks live in this process. A restart interrupts running exports
(the sweep marks them failed and the user creates them again), and with several
backend processes each must share the same ``EXPORT_STORAGE_DIR``.
"""

import asyncio
import logging
import uuid
from collections.abc import Callable
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.exports.service import ExportService

logger = logging.getLogger("app.exports")

ServiceFactory = Callable[[AsyncSession, "ExportJobRunner"], ExportService]


class ExportJobRunner:
    def __init__(self, database: Any, factory: ServiceFactory, *, cleanup_interval_seconds: int = 300) -> None:
        self._database = database
        self._factory = factory
        self._interval = cleanup_interval_seconds
        self._tasks: set[asyncio.Task[None]] = set()
        self._cleanup_task: asyncio.Task[None] | None = None

    # --- jobs ---------------------------------------------------------------------------------------

    def submit(self, export_id: uuid.UUID) -> None:
        task = asyncio.get_running_loop().create_task(self._run(export_id), name=f"export-{export_id}")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _run(self, export_id: uuid.UUID) -> None:
        try:
            async with self._database.session() as session:
                await self._factory(session, self).run_background(export_id)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            # The error type only: a message or traceback could quote result values.
            logger.error("Background export crashed", extra={"event": "exports.runner_error",
                                                            "export_id": str(export_id), "error_type": type(exc).__name__})

    async def wait_idle(self, timeout: float = 30.0) -> None:
        """Wait for queued exports to finish (tests and graceful shutdown)."""
        if self._tasks:
            await asyncio.wait(set(self._tasks), timeout=timeout)

    # --- cleanup ------------------------------------------------------------------------------------

    async def cleanup_now(self) -> Any:
        async with self._database.session() as session:
            return await self._factory(session, self).cleanup()

    async def _cleanup_loop(self) -> None:
        while True:
            try:
                await self.cleanup_now()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.error("Export cleanup failed", extra={"event": "exports.cleanup_error",
                                                             "error_type": type(exc).__name__})
            await asyncio.sleep(self._interval)

    def start(self) -> None:
        if self._interval > 0 and self._cleanup_task is None:
            self._cleanup_task = asyncio.get_running_loop().create_task(self._cleanup_loop(), name="export-cleanup")

    async def stop(self) -> None:
        if self._cleanup_task is not None:
            self._cleanup_task.cancel()
            try:
                await self._cleanup_task
            except (asyncio.CancelledError, Exception):
                pass
            self._cleanup_task = None
        await self.wait_idle(timeout=10)
        for task in list(self._tasks):
            task.cancel()
