"""Message template engine with personalization and length enforcement.

Templates live in ``shared/templates/*.txt`` and use ``{variable}``
placeholders resolved via :py:meth:`str.format_map`.
"""

from __future__ import annotations

import os
from pathlib import Path

from shared.utils.logger import get_logger

logger = get_logger(__name__)

_TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"

FALLBACK_VALUES: dict[str, str] = {
    "first_name": "there",
    "last_name": "",
    "company": "your company",
    "job_title": "your role",
    "industry": "your industry",
}

# Hard character limits per LinkedIn surface.
LIMITS = {
    "connection_request": 300,
    "linkedin_message": 8000,
    "linkedin_first_comment": 1250,
}


class _FallbackDict(dict):
    """dict subclass that returns a fallback for missing keys."""

    def __missing__(self, key: str) -> str:
        return FALLBACK_VALUES.get(key, "")


class MessageTemplateEngine:
    """Load ``.txt`` templates and render them with contact variables."""

    def __init__(self, templates_dir: str | Path | None = None) -> None:
        self._dir = Path(templates_dir) if templates_dir else _TEMPLATES_DIR

    def render(self, template_name: str, variables: dict[str, str]) -> str:
        """Render *template_name* with *variables* (fallbacks for missing keys)."""
        path = self._dir / template_name
        if not path.exists():
            raise FileNotFoundError(f"Template not found: {path}")

        raw = path.read_text(encoding="utf-8")
        return raw.format_map(_FallbackDict(variables))

    @staticmethod
    def validate_length(text: str, limit: int) -> bool:
        """Return ``True`` if *text* is within *limit* characters."""
        return len(text) <= limit

    @staticmethod
    def truncate_safe(text: str, limit: int) -> str:
        """Truncate *text* at the last word boundary before *limit*, adding ``...``."""
        if len(text) <= limit:
            return text
        truncated = text[: limit - 3]
        # Find last space to avoid cutting mid-word.
        last_space = truncated.rfind(" ")
        if last_space > 0:
            truncated = truncated[:last_space]
        return truncated + "..."
