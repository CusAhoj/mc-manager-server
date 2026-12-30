"""Append-only audit log of every remote command."""

from __future__ import annotations

import json
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from shared.config import get_log_dir


class AuditLog:
    """JSON-lines audit trail. Never stores command output, only metadata."""

    def __init__(self, path: Path | None = None, max_entries: int = 50_000):
        self._path = path or (get_log_dir() / "audit.jsonl")
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._max_entries = max_entries

    def record(
        self,
        *,
        action: str,
        user_id: int | str | None = None,
        user_name: str | None = None,
        device_id: str | None = None,
        device_name: str | None = None,
        success: bool = True,
        detail: str | None = None,
    ) -> None:
        entry: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "action": action,
            "user_id": str(user_id) if user_id is not None else None,
            "user_name": user_name,
            "device_id": device_id,
            "device_name": device_name,
            "success": success,
            "detail": detail[:500] if detail else None,
        }
        line = json.dumps(entry, ensure_ascii=False)
        with self._lock, open(self._path, "a", encoding="utf-8") as f:
            f.write(line + "\n")

    def tail(self, count: int = 20) -> list[dict[str, Any]]:
        if not self._path.exists():
            return []
        with self._lock, open(self._path, encoding="utf-8") as f:
            lines = f.readlines()[-count:]
        entries = []
        for line in lines:
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return entries

    def rotate_if_needed(self) -> None:
        """Trim the log to max_entries, keeping the newest entries."""
        if not self._path.exists():
            return
        with self._lock:
            with open(self._path, encoding="utf-8") as f:
                lines = f.readlines()
            if len(lines) <= self._max_entries:
                return
            keep = lines[-self._max_entries :]
            with open(self._path, "w", encoding="utf-8") as f:
                f.writelines(keep)
