"""PhantomBuster API client.

Wraps the PhantomBuster v2 REST API.  Handles:
* launching phantoms (with single-slot management for free tier)
* polling for completion
* downloading result CSVs from the S3 URL
"""

from __future__ import annotations

import os
import time

import requests
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from shared.utils.csv_handler import csv_text_to_rows
from shared.utils.logger import get_logger

logger = get_logger(__name__)

BASE_URL = "https://api.phantombuster.com/api/v2"

# Retryable HTTP status codes.
_RETRYABLE_STATUSES = {429, 500, 502, 503, 504}


class PhantomBusterError(Exception):
    """Raised for non-retryable PhantomBuster API errors."""


class SlotBusyError(Exception):
    """Raised when no execution slot is available."""


class PhantomBusterClient:
    """Interact with the PhantomBuster v2 API."""

    def __init__(self, api_key: str | None = None) -> None:
        self._api_key = api_key or os.environ.get("PHANTOMBUSTER_API_KEY", "")
        self._session = requests.Session()
        self._session.headers.update({
            "X-Phantombuster-Key-1": self._api_key,
            "Content-Type": "application/json",
        })

    # ------------------------------------------------------------------
    # Low-level request helper
    # ------------------------------------------------------------------

    @retry(
        retry=retry_if_exception_type(requests.HTTPError),
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=2, min=2, max=8),
        reraise=True,
    )
    def _request(self, method: str, path: str, **kwargs) -> dict:
        url = f"{BASE_URL}{path}"
        resp = self._session.request(method, url, **kwargs)

        if resp.status_code in _RETRYABLE_STATUSES:
            resp.raise_for_status()  # triggers retry

        if not resp.ok:
            raise PhantomBusterError(
                f"PhantomBuster {method} {path} → {resp.status_code}: {resp.text}"
            )

        return resp.json() if resp.text else {}

    # ------------------------------------------------------------------
    # Agent info
    # ------------------------------------------------------------------

    def get_agent_info(self, agent_id: str) -> dict:
        """Return metadata about a phantom agent."""
        return self._request("GET", "/agents/fetch", params={"id": agent_id})

    # ------------------------------------------------------------------
    # Launch
    # ------------------------------------------------------------------

    def launch_phantom(
        self, agent_id: str, arguments: dict | None = None
    ) -> str:
        """Launch a phantom and return its *container_id*.

        Before launching, ensures no other phantom is running
        (free-tier slot management).
        """
        self._wait_for_free_slot(agent_id)

        payload: dict = {"id": agent_id}
        if arguments:
            payload["arguments"] = arguments

        data = self._request("POST", "/agents/launch", json=payload)
        container_id = str(data.get("containerId", ""))
        logger.info("Launched phantom %s → container %s", agent_id, container_id)
        return container_id

    # ------------------------------------------------------------------
    # Run status
    # ------------------------------------------------------------------

    def get_run_status(self, container_id: str) -> dict:
        """Return the current status of a container."""
        return self._request(
            "GET", "/containers/fetch", params={"id": container_id}
        )

    # ------------------------------------------------------------------
    # Wait for completion
    # ------------------------------------------------------------------

    def wait_for_completion(
        self, container_id: str, timeout: int = 600, poll_interval: int = 15
    ) -> dict:
        """Block until *container_id* finishes (or *timeout* seconds elapse)."""
        start = time.monotonic()
        while True:
            status = self.get_run_status(container_id)
            state = status.get("status", "")
            if state in ("finished", "error"):
                return status
            if time.monotonic() - start > timeout:
                logger.warning("Timeout waiting for container %s", container_id)
                return status
            time.sleep(poll_interval)

    # ------------------------------------------------------------------
    # Download results
    # ------------------------------------------------------------------

    def download_results(self, container_id: str) -> list[dict]:
        """Fetch the result CSV for a finished container and parse rows."""
        status = self.get_run_status(container_id)
        result_object = status.get("resultObject", "")

        if not result_object:
            logger.warning("No resultObject for container %s", container_id)
            return []

        resp = requests.get(result_object)
        resp.raise_for_status()

        rows = csv_text_to_rows(resp.text)
        logger.info(
            "Downloaded %d rows from container %s (free tier may cap at 10)",
            len(rows), container_id,
        )
        return rows

    # ------------------------------------------------------------------
    # Free-tier slot management
    # ------------------------------------------------------------------

    def _wait_for_free_slot(
        self, agent_id: str, timeout: int = 600, poll_interval: int = 15
    ) -> None:
        """Block until the PhantomBuster execution slot is free."""
        start = time.monotonic()
        while True:
            info = self.get_agent_info(agent_id)
            last_status = info.get("lastEndMessage", "finished")
            running = info.get("running", False)

            if not running:
                return

            if time.monotonic() - start > timeout:
                raise SlotBusyError(
                    f"Slot still busy after {timeout}s for agent {agent_id}"
                )

            logger.info("Slot busy — waiting %ds before re-checking…", poll_interval)
            time.sleep(poll_interval)
