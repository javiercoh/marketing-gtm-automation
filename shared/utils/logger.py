"""Centralised logging setup.

Azure Functions captures Python ``logging`` output and forwards it to
Application Insights automatically.  This module provides a single
``get_logger`` helper so every module uses a consistent format.
"""

from __future__ import annotations

import logging
import os

_LOG_LEVEL = os.environ.get("LOG_LEVEL", "INFO").upper()


def get_logger(name: str) -> logging.Logger:
    """Return a named logger with a console handler (if none exists)."""
    logger = logging.getLogger(name)

    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(
            logging.Formatter(
                "[%(asctime)s] %(levelname)s %(name)s — %(message)s",
                datefmt="%Y-%m-%d %H:%M:%S",
            )
        )
        logger.addHandler(handler)

    logger.setLevel(getattr(logging, _LOG_LEVEL, logging.INFO))
    return logger
