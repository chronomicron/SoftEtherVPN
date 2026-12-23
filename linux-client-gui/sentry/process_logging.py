"""Bounded process-output logging for the per-user Sentry preview."""

from __future__ import annotations

import logging
import sys
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import TextIO, cast

DEFAULT_LOG_MAX_BYTES = 1024 * 1024
DEFAULT_LOG_BACKUP_COUNT = 1


class _LogStream:
    def __init__(self, logger: logging.Logger, level: int) -> None:
        self._logger = logger
        self._level = level
        self._buffer = ""
        self._lock = threading.Lock()

    @property
    def encoding(self) -> str:
        return "utf-8"

    def writable(self) -> bool:
        return True

    def isatty(self) -> bool:
        return False

    def write(self, text: str) -> int:
        if not isinstance(text, str):
            raise TypeError("process log stream accepts text only")
        with self._lock:
            self._buffer += text
            lines = self._buffer.split("\n")
            self._buffer = lines.pop()
            for line in lines:
                if line.endswith("\r"):
                    line = line[:-1]
                if line:
                    self._logger.log(self._level, line)
        return len(text)

    def flush(self) -> None:
        with self._lock:
            if self._buffer:
                self._logger.log(self._level, self._buffer.rstrip("\r"))
                self._buffer = ""


def create_rotating_logger(
    path: Path,
    *,
    max_bytes: int = DEFAULT_LOG_MAX_BYTES,
    backup_count: int = DEFAULT_LOG_BACKUP_COUNT,
) -> logging.Logger:
    """Create a dedicated logger with bounded active and backup log files."""
    if max_bytes <= 0 or backup_count < 0:
        raise ValueError("log size must be positive and backup count cannot be negative")
    path.parent.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger(f"softether_sentry_process.{path.resolve()}")
    for old_handler in logger.handlers[:]:
        old_handler.flush()
        old_handler.close()
        logger.removeHandler(old_handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    handler = RotatingFileHandler(
        path,
        maxBytes=max_bytes,
        backupCount=backup_count,
        encoding="utf-8",
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger.addHandler(handler)
    return logger


def redirect_process_output(logger: logging.Logger) -> None:
    """Route Python stdout/stderr (including tracebacks) through log rotation."""
    sys.stdout = cast(TextIO, _LogStream(logger, logging.INFO))
    sys.stderr = cast(TextIO, _LogStream(logger, logging.ERROR))
