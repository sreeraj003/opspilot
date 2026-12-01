"""Shared generator rules: deadlines, size ceilings and generation errors (Module 16)."""

import io
import time
from dataclasses import dataclass


class GenerationError(Exception):
    """A generation failed for a reason the user can act on. ``code`` and ``message`` are safe to show."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class GenerationTimeoutError(GenerationError):
    def __init__(self) -> None:
        super().__init__("EXPORT_GENERATION_TIMEOUT",
                         "The export took longer than this installation allows and was stopped.")


class FileTooLargeError(GenerationError):
    def __init__(self) -> None:
        super().__init__("EXPORT_FILE_TOO_LARGE",
                         "The generated file is larger than this installation allows. Export fewer rows or another "
                         "format.")


class GenerationCancelledError(Exception):
    """The export was cancelled while it was being generated."""


@dataclass(slots=True)
class Deadline:
    """Cooperative time limit and cancellation check for long loops (generators call ``check`` per row batch)."""

    seconds: float
    started: float = 0.0
    cancelled: bool = False

    def __post_init__(self) -> None:
        self.started = time.monotonic()

    def check(self) -> None:
        if self.cancelled:
            raise GenerationCancelledError()
        if time.monotonic() - self.started > self.seconds:
            raise GenerationTimeoutError()


class BoundedBuffer(io.BytesIO):
    """An in-memory file that refuses to grow past ``limit`` bytes (checked on every write)."""

    def __init__(self, limit: int) -> None:
        super().__init__()
        self._limit = limit

    def write(self, data: bytes) -> int:  # type: ignore[override]
        if self.tell() + len(data) > self._limit:
            raise FileTooLargeError()
        return super().write(data)


@dataclass(frozen=True, slots=True)
class GeneratedFile:
    body: bytes
    content_type: str
    extension: str
