"""Semantic version parsing and comparison."""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import total_ordering

_SEMVER_RE = re.compile(
    r"^v?(?P<major>0|[1-9]\d*)"
    r"\.(?P<minor>0|[1-9]\d*)"
    r"\.(?P<patch>0|[1-9]\d*)"
    r"(?:-(?P<prerelease>[0-9A-Za-z.-]+))?"
    r"(?:\+(?P<build>[0-9A-Za-z.-]+))?$"
)


@total_ordering
@dataclass(frozen=True)
class Version:
    major: int
    minor: int
    patch: int
    prerelease: str | None = None
    build: str | None = None

    @classmethod
    def parse(cls, raw: str) -> Version:
        match = _SEMVER_RE.match(raw.strip())
        if not match:
            raise ValueError(f"Invalid semantic version: {raw!r}")
        return cls(
            major=int(match["major"]),
            minor=int(match["minor"]),
            patch=int(match["patch"]),
            prerelease=match["prerelease"],
            build=match["build"],
        )

    @property
    def is_prerelease(self) -> bool:
        return self.prerelease is not None

    def __str__(self) -> str:
        base = f"{self.major}.{self.minor}.{self.patch}"
        if self.prerelease:
            base += f"-{self.prerelease}"
        if self.build:
            base += f"+{self.build}"
        return base

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Version):
            return NotImplemented
        return self._compare_key() == other._compare_key()

    def __lt__(self, other: Version) -> bool:
        if not isinstance(other, Version):
            return NotImplemented
        if (self.major, self.minor, self.patch) != (other.major, other.minor, other.patch):
            return (self.major, self.minor, self.patch) < (other.major, other.minor, other.patch)
        # A prerelease sorts below its corresponding release (semver 11.3).
        if self.prerelease is None and other.prerelease is None:
            return False
        if self.prerelease is None:
            return False
        if other.prerelease is None:
            return True
        return self._prerelease_key() < other._prerelease_key()

    def _compare_key(self) -> tuple:
        return (self.major, self.minor, self.patch, self._prerelease_key())

    def _prerelease_key(self) -> tuple:
        if self.prerelease is None:
            # Sorts above any prerelease identifier list.
            return ((1, 0),)
        parts: list[tuple[int, object]] = []
        for identifier in self.prerelease.split("."):
            if identifier.isdigit():
                parts.append((0, int(identifier)))
            else:
                parts.append((1, identifier))
        return tuple(parts)


def is_newer(candidate: str, current: str) -> bool:
    """Return True if candidate is a strictly newer version than current."""
    try:
        return Version.parse(candidate) > Version.parse(current)
    except ValueError:
        return False
