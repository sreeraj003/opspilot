"""Background processing of conversation turns, and the periodic housekeeping sweep (Module 14).

One ``ConversationRunner`` per process (``app.state.chat_runner``). ``submit_turn``
schedules an asyncio task on the application's event loop; the task opens its
own database session, builds the module services with the **effective**
settings (Module 17 overrides) and runs ``ConversationOrchestrator.run_turn``.
The HTTP request that submitted the message has already returned, so a slow
model or company API never holds a request open, and the outcome is in the
database whether or not anyone is watching.

Disconnect policy: closing the browser or the status stream neither cancels nor
continues anything by itself. A turn that started runs to its end; only an
explicit cancel request (before the query is sent) stops it.

Limitations: tasks live in this process (the backend runs one process). A
restart interrupts running turns; the sweep then marks them failed without
re-running them.
"""

import asyncio
import contextlib
import logging
import uuid
from typing import Any

from app.conversations.orchestrators.conversation_orchestrator import ConversationOrchestrator
from app.conversations.orchestrators.services import build_pipeline_services
from app.conversations.policies.limits import ChatLimits
from app.conversations.services.events import ChatNotifier
from app.conversations.services.retention import ConversationMaintenance, SweepResult
from app.core.config import Settings

logger = logging.getLogger("app.conversations")


class ConversationRunner:
    def __init__(self, database: Any, state: Any, base_settings: Settings, notifier: ChatNotifier, *,
                 sweep_interval_seconds: int) -> None:
        self._database = database
        self._state = state
        self._base = base_settings
        self._notifier = notifier
        self._interval = sweep_interval_seconds
        self._tasks: set[asyncio.Task[None]] = set()
        self._active: set[uuid.UUID] = set()
        self._sweep_task: asyncio.Task[None] | None = None

    async def _settings(self) -> Settings:
        overrides = getattr(self._state, "installation_overrides", None)
        if overrides is None:
            return self._base
        return await overrides.effective(self._base, self._database, getattr(self._state, "connector_cipher", None))

    # --- turns --------------------------------------------------------------------------------------

    def submit_turn(self, message_id: uuid.UUID) -> None:
        self._submit(message_id, regenerate=False)

    def submit_answer_regeneration(self, message_id: uuid.UUID) -> None:
        self._submit(message_id, regenerate=True)

    def _submit(self, message_id: uuid.UUID, *, regenerate: bool) -> None:
        task = asyncio.get_running_loop().create_task(self._run(message_id, regenerate), name=f"chat-{message_id}")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _run(self, message_id: uuid.UUID, regenerate: bool) -> None:
        self._active.add(message_id)
        try:
            settings = await self._settings()
            async with self._database.session() as session:
                services = build_pipeline_services(self._state, settings, session)
                orchestrator = ConversationOrchestrator(session, services, limits=ChatLimits.from_settings(settings),
                                                        notifier=self._notifier,
                                                        clock=getattr(self._state, "chat_clock", None))
                if regenerate:
                    await orchestrator.regenerate_answer(message_id)
                else:
                    await orchestrator.run_turn(message_id)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - the sweep records the message as failed; nothing is re-run
            logger.error("Conversation turn crashed", extra={"event": "chat.runner_error", "message_id": str(message_id),
                                                             "error_type": type(exc).__name__})
        finally:
            self._active.discard(message_id)
            self._notifier.notify(message_id)

    async def wait_idle(self, timeout: float = 30.0) -> None:
        """Wait for running turns to finish (tests and graceful shutdown)."""
        if self._tasks:
            await asyncio.wait(set(self._tasks), timeout=timeout)

    # --- housekeeping -------------------------------------------------------------------------------

    async def sweep_now(self) -> SweepResult:
        settings = await self._settings()
        async with self._database.session() as session:
            return await ConversationMaintenance(session, settings, notifier=self._notifier,
                                                 clock=getattr(self._state, "chat_clock", None)
                                                 ).sweep(skip=tuple(self._active))

    async def _sweep_loop(self) -> None:
        while True:
            try:
                await self.sweep_now()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - the loop must survive one failed run
                logger.error("Conversation sweep failed", extra={"event": "chat.sweep_error",
                                                                 "error_type": type(exc).__name__})
            await asyncio.sleep(self._interval)

    def start(self) -> None:
        if self._interval > 0 and self._sweep_task is None:
            self._sweep_task = asyncio.get_running_loop().create_task(self._sweep_loop(), name="chat-sweep")

    async def stop(self) -> None:
        if self._sweep_task is not None:
            self._sweep_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._sweep_task
            self._sweep_task = None
        await self.wait_idle(timeout=10.0)
        for task in list(self._tasks):
            task.cancel()
