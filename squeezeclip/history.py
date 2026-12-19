"""Local optimization history (XDG data dir).

Only metadata about files is stored. Clipboard contents are never persisted.
"""

from __future__ import annotations

import json
import os
import tempfile
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone

from .paths import data_dir, ensure_dir
from .pipeline import OptimizeResult

MAX_ENTRIES = 500


@dataclass
class HistoryEntry:
    id: str
    timestamp: str
    input_path: str
    output_path: str | None
    media_type: str
    status: str
    input_bytes: int
    output_bytes: int | None
    target_bytes: int | None
    target_met: bool | None
    error: str | None
    message: str

    @classmethod
    def from_result(cls, result: OptimizeResult) -> "HistoryEntry":
        return cls(
            id=uuid.uuid4().hex,
            timestamp=datetime.now(timezone.utc).isoformat(),
            input_path=result.input_path,
            output_path=result.output_path,
            media_type=result.media_type,
            status=result.status,
            input_bytes=result.input_bytes,
            output_bytes=result.output_bytes,
            target_bytes=result.target_bytes,
            target_met=result.target_met,
            error=result.error,
            message=result.message,
        )


class HistoryStore:
    def __init__(self, path: str | None = None):
        self.path = path or os.path.join(data_dir(), "history.json")
        self._entries: list[HistoryEntry] = []
        self.load()

    def load(self) -> None:
        try:
            with open(self.path, "r", encoding="utf-8") as handle:
                raw = json.load(handle)
        except (OSError, ValueError):
            self._entries = []
            return
        entries: list[HistoryEntry] = []
        if isinstance(raw, list):
            for item in raw:
                if not isinstance(item, dict):
                    continue
                try:
                    entries.append(HistoryEntry(**item))
                except TypeError:
                    continue
        self._entries = entries[-MAX_ENTRIES:]

    def save(self) -> None:
        directory = os.path.dirname(self.path)
        ensure_dir(directory)
        payload = [asdict(entry) for entry in self._entries[-MAX_ENTRIES:]]
        fd, temp_path = tempfile.mkstemp(prefix=".history-", suffix=".json", dir=directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_path, self.path)
        except BaseException:
            try:
                os.unlink(temp_path)
            except OSError:
                pass
            raise

    def add(self, entry: HistoryEntry) -> None:
        self._entries.append(entry)
        self._entries = self._entries[-MAX_ENTRIES:]
        self.save()

    def all(self) -> list[HistoryEntry]:
        return list(reversed(self._entries))

    def clear(self) -> None:
        self._entries = []
        self.save()