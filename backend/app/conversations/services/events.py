"""Status events of assistant messages and in-process wake-ups for the status stream.

Events are rows (``chat_message_events``), written and committed as each stage
starts, so the stream can replay them after a reconnect and the final state is
in the database whatever happens to the connection. ``ChatNotifier`` only makes
an open stream notice a new event sooner; without it the stream still polls.
"""

import asyncio
import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.conversations.repositories.chat_repository import ChatRepository
from app.database.transaction import transaction
from app.models.chat import ChatMessage, ChatMessageEvent


class ChatNotifier:
    """Per-message wake-ups for open status streams in this process (bounded: entries die with their waiters)."""

    def __init__(self) -> None:
        self._events: dict[uuid.UUID, asyncio.Event] = {}

    def notify(self, message_id: uuid.UUID) -> None:
        event = self._events.pop(message_id, None)
        if event is not None:
            event.set()

    async def wait(self, message_id: uuid.UUID, timeout: float) -> None:
        event = self._events.setdefault(message_id, asyncio.Event())
        try:
            await asyncio.wait_for(event.wait(), timeout=timeout)
        except TimeoutError:
            pass
        finally:
            if self._events.get(message_id) is event and not event.is_set():
                self._events.pop(message_id, None)


class EventRecorder:
    def __init__(self, session: AsyncSession, notifier: ChatNotifier | None) -> None:
        self._session = session
        self._repo = ChatRepository(session)
        self._notifier = notifier

    async def emit(self, message: ChatMessage, event_type: str, payload: dict[str, Any] | None = None, *,
                   commit: bool = True) -> ChatMessageEvent:
        """Append one event and set the message's stage. Committed immediately unless ``commit`` is False."""
        async with transaction(self._session):
            sequence = await self._repo.next_event_sequence(message.id)
            event = ChatMessageEvent(message_id=message.id, sequence=sequence, event_type=event_type,
                                     payload=payload or {})
            self._session.add(event)
            message.stage = event_type
            await self._session.flush()
        if commit and self._notifier is not None:
            self._notifier.notify(message.id)
        return event
