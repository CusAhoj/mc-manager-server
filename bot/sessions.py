"""Bot-side bookkeeping of interactive terminal sessions.

Sessions are keyed by (user, device) so commands issued against different
machines can never land in the wrong shell.
"""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass


@dataclass
class TerminalSession:
    session_id: str
    user_id: int
    device_id: str
    device_name: str
    opened_at: float


class SessionTracker:
    def __init__(self, max_per_user: int = 5):
        self._sessions: dict[str, TerminalSession] = {}
        self._max_per_user = max_per_user

    @staticmethod
    def key(user_id: int, device_id: str) -> str:
        """Stable, short session id derived from the user and device."""
        digest = hashlib.sha256(f"{user_id}:{device_id}".encode()).hexdigest()
        return f"s-{digest[:12]}"

    def open(
        self, *, user_id: int, device_id: str, device_name: str, session_id: str
    ) -> TerminalSession:
        session = TerminalSession(
            session_id=session_id,
            user_id=user_id,
            device_id=device_id,
            device_name=device_name,
            opened_at=time.time(),
        )
        self._sessions[session_id] = session
        return session

    def get(self, session_id: str) -> TerminalSession | None:
        return self._sessions.get(session_id)

    def for_user(self, user_id: int) -> list[TerminalSession]:
        return sorted(
            (s for s in self._sessions.values() if s.user_id == user_id),
            key=lambda s: s.opened_at,
        )

    def resolve(self, user_id: int, device: str | None) -> TerminalSession | None:
        """Find a user's session, optionally narrowed to one device.

        Returns None when there is no match, or when the user has sessions on
        several devices and named none - the caller must then disambiguate.
        """
        sessions = self.for_user(user_id)
        if not sessions:
            return None
        if device:
            lowered = device.strip().lower()
            for session in sessions:
                if session.device_name.lower() == lowered:
                    return session
                if session.device_id.lower().startswith(lowered):
                    return session
            return None
        if len(sessions) == 1:
            return sessions[0]
        return None

    def close(self, session_id: str) -> bool:
        return self._sessions.pop(session_id, None) is not None

    def close_device(self, device_id: str) -> int:
        """Drop every session for a device (used when it goes offline)."""
        stale = [sid for sid, s in self._sessions.items() if s.device_id == device_id]
        for sid in stale:
            del self._sessions[sid]
        return len(stale)

    def count_for_user(self, user_id: int) -> int:
        return len(self.for_user(user_id))

    def at_limit(self, user_id: int) -> bool:
        return self.count_for_user(user_id) >= self._max_per_user
