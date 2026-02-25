"""Shared pytest fixtures.

Provides a fake in-memory blob store that mirrors the BlobCSVStore API
but avoids needing Azure credentials or Azurite during CI.
"""

import csv
import io
import json
import os
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest

from shared.storage.blob_csv import (
    CAMPAIGN_LOG_HEADERS,
    CONTACTS_HEADERS,
    POLLS_HEADERS,
    BlobCSVStore,
)


class FakeBlobCSVStore(BlobCSVStore):
    """In-memory replacement for BlobCSVStore — no Azure calls."""

    def __init__(self) -> None:  # noqa: D107
        # Skip real __init__ entirely; store blobs in a plain dict.
        self._blobs: dict[str, bytes] = {}

    # -- Override low-level helpers to use in-memory dict --

    def _ensure_container(self) -> None:
        pass

    def _download_text(self, blob_path: str) -> str:
        if blob_path not in self._blobs:
            raise FileNotFoundError(blob_path)
        return self._blobs[blob_path].decode("utf-8")

    def _upload_text(self, blob_path: str, text: str) -> None:
        self._blobs[blob_path] = text.encode("utf-8")

    @contextmanager
    def write_lock(self, blob_path: str, timeout: int = 30):
        # No actual locking needed in tests.
        yield

    def list_blobs(self, prefix: str) -> list[str]:
        return sorted(k for k in self._blobs if k.startswith(prefix))


@pytest.fixture
def store() -> FakeBlobCSVStore:
    """Return a fresh in-memory blob store for each test."""
    return FakeBlobCSVStore()
