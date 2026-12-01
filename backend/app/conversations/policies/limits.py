"""Conversation limits, from the effective settings (Module 17 administrators can only tighten them)."""

from dataclasses import dataclass
from typing import Any

MAX_PAGE_SIZE = 100


@dataclass(frozen=True, slots=True)
class ChatLimits:
    max_message_chars: int = 1000
    rate_limit_per_user: int = 10
    context_max_turns: int = 3
    context_max_chars: int = 4000
    context_max_age_minutes: int = 1440
    clarification_ttl_minutes: int = 60
    max_clarification_rounds: int = 3
    processing_timeout_seconds: int = 600
    stream_max_seconds: int = 300
    max_sessions_per_user: int = 500

    @classmethod
    def from_settings(cls, settings: Any) -> "ChatLimits":
        return cls(
            max_message_chars=settings.chat_max_message_chars,
            rate_limit_per_user=settings.chat_rate_limit_per_user,
            context_max_turns=settings.chat_context_max_turns,
            context_max_chars=settings.chat_context_max_chars,
            context_max_age_minutes=settings.chat_context_max_age_minutes,
            clarification_ttl_minutes=settings.chat_clarification_ttl_minutes,
            max_clarification_rounds=settings.chat_max_clarification_rounds,
            processing_timeout_seconds=settings.chat_processing_timeout_seconds,
            stream_max_seconds=settings.chat_stream_max_seconds,
            max_sessions_per_user=settings.chat_max_sessions_per_user,
        )
