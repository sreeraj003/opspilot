"""The controlled export file store (Module 16).

Files live in one directory (``EXPORT_STORAGE_DIR``) under names the server
generates: ``<file_key>.<extension>``, where ``file_key`` is 32 random bytes in
hex (``secrets.token_hex``). No name or path ever comes from a request, a
database value is accepted only if it matches that exact pattern, and every
resolved path must sit directly inside the store (symbolic links are refused).
Writes go to a temporary file first and are renamed into place, so a reader
never sees a partial file. Files are created readable by the service user only.
"""

import hashlib
import logging
import os
import re
import secrets
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger("app.exports")

_KEY_RE = re.compile(r"^[0-9a-f]{64}$")
EXTENSIONS = frozenset({"csv", "xlsx", "pdf", "png"})


class StorageError(Exception):
    """A file could not be stored or read safely. The message never contains a path."""


@dataclass(frozen=True, slots=True)
class StoredFile:
    key: str
    size: int
    sha256: str


def default_root() -> Path:
    return Path(tempfile.gettempdir()) / "opspilot-exports"


class ExportStorage:
    def __init__(self, root: str | Path | None = None) -> None:
        self._root = Path(root) if root else default_root()

    @property
    def root(self) -> Path:
        return self._root

    def _ensure_root(self) -> Path:
        self._root.mkdir(mode=0o700, parents=True, exist_ok=True)
        resolved = self._root.resolve(strict=True)
        if not resolved.is_dir():
            raise StorageError("The export storage location is not a directory.")
        return resolved

    @staticmethod
    def new_key() -> str:
        return secrets.token_hex(32)

    def path_for(self, key: str, extension: str) -> Path:
        """The file's path, only for a well-formed key and a known extension, and only inside the store."""
        if not isinstance(key, str) or not _KEY_RE.fullmatch(key) or extension not in EXTENSIONS:
            raise StorageError("Invalid export file reference.")
        root = self._ensure_root()
        candidate = root / f"{key}.{extension}"
        if candidate.parent != root:
            raise StorageError("Invalid export file reference.")
        return candidate

    def write(self, body: bytes, extension: str) -> StoredFile:
        key = self.new_key()
        target = self.path_for(key, extension)
        root = target.parent
        fd, temporary = tempfile.mkstemp(prefix=".tmp-", dir=root)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(body)
                handle.flush()
                os.fsync(handle.fileno())
            os.chmod(temporary, 0o600)
            os.replace(temporary, target)
        except OSError:
            try:
                os.unlink(temporary)
            except OSError:
                pass
            raise StorageError("The export file could not be stored.") from None
        return StoredFile(key=key, size=len(body), sha256=hashlib.sha256(body).hexdigest())

    def read(self, key: str, extension: str, *, expected_sha256: str, expected_size: int) -> bytes:
        path = self.path_for(key, extension)
        if path.is_symlink() or not path.is_file():
            raise FileNotFoundError("export file missing")
        if path.resolve(strict=True).parent != self._ensure_root():
            raise StorageError("Invalid export file reference.")
        body = path.read_bytes()
        if len(body) != expected_size or hashlib.sha256(body).hexdigest() != expected_sha256:
            raise StorageError("The export file failed its integrity check.")
        return body

    def delete(self, key: str | None, extension: str | None) -> bool:
        if not key or not extension:
            return False
        try:
            path = self.path_for(key, extension)
        except StorageError:
            return False
        try:
            path.unlink()
            return True
        except FileNotFoundError:
            return False
        except OSError:
            logger.warning("Export file could not be deleted", extra={"event": "exports.delete_failed"})
            return False

    def sweep_orphans(self, known_keys: set[str], *, older_than_seconds: int) -> int:
        """Delete files (and stale temporary files) that no export references. Returns how many were deleted."""
        try:
            root = self._ensure_root()
        except (OSError, StorageError):
            return 0
        cutoff = time.time() - older_than_seconds
        removed = 0
        for entry in os.scandir(root):
            name = entry.name
            stem, _, extension = name.partition(".")
            temporary = name.startswith(".tmp-")
            ours = temporary or (_KEY_RE.fullmatch(stem) is not None and extension in EXTENSIONS)
            if not ours or (not temporary and stem in known_keys):
                continue
            try:
                if entry.is_symlink() or not entry.is_file() or entry.stat().st_mtime > cutoff:
                    continue
                os.unlink(entry.path)
                removed += 1
            except OSError:
                continue
        return removed

    def keys_on_disk(self) -> set[str]:
        try:
            root = self._ensure_root()
        except (OSError, StorageError):
            return set()
        return {e.name.split(".", 1)[0] for e in os.scandir(root) if _KEY_RE.fullmatch(e.name.split(".", 1)[0])}
