"""Logging configuration with secret redaction."""

from __future__ import annotations

import logging
import logging.handlers
import re
from pathlib import Path

from shared.config import get_log_dir

# Patterns whose matches must never reach a log file.
_REDACTION_PATTERNS = [
    # Discord bot tokens
    (re.compile(r"\b[\w-]{24,28}\.[\w-]{6}\.[\w-]{27,40}\b"), "<DISCORD_TOKEN>"),
    # Bearer / token= style secrets
    (
        re.compile(r"(?i)\b(token|secret|password|passwd|api[_-]?key)\b\s*[=:]\s*\S+"),
        r"\1=<REDACTED>",
    ),
    # Fernet payloads
    (re.compile(r"\bgAAAAA[\w\-=]{20,}"), "<ENCRYPTED_PAYLOAD>"),
]


class RedactingFormatter(logging.Formatter):
    """Formatter that strips credentials from log records."""

    def format(self, record: logging.LogRecord) -> str:
        message = super().format(record)
        for pattern, replacement in _REDACTION_PATTERNS:
            message = pattern.sub(replacement, message)
        return message


def setup_logging(
    name: str,
    level: str = "INFO",
    log_dir: Path | None = None,
    max_file_size_mb: int = 10,
    max_files: int = 5,
    console: bool = True,
) -> logging.Logger:
    logger = logging.getLogger(name)
    logger.setLevel(getattr(logging, level.upper(), logging.INFO))
    logger.handlers.clear()
    logger.propagate = False

    formatter = RedactingFormatter(
        "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    target_dir = log_dir or get_log_dir()
    file_handler = logging.handlers.RotatingFileHandler(
        target_dir / f"{name}.log",
        maxBytes=max_file_size_mb * 1024 * 1024,
        backupCount=max_files,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)

    if console:
        stream_handler = logging.StreamHandler()
        stream_handler.setFormatter(formatter)
        logger.addHandler(stream_handler)

    return logger
