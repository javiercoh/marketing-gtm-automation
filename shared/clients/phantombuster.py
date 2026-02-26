"""PhantomBuster API client.

Wraps the PhantomBuster v2 REST API.  Handles:
* launching 7 phantom types (Starter plan: 5 slots, 20 h exec, 500 email credits)
* slot management (waits for a free slot before launching)
* polling for completion
* downloading result CSVs from the S3 URL
* email credit tracking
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
    # High-level phantom launchers (v3)
    # ------------------------------------------------------------------

    def launch_profile_scraper(
        self, linkedin_urls: list[str], enable_email_discovery: bool = True
    ) -> str:
        """Launch LinkedIn Profile Scraper with optional email discovery.

        Uses 1 PB email credit per profile when *enable_email_discovery* is True.
        """
        agent_id = os.environ.get("PB_PROFILE_SCRAPER_AGENT_ID", "")
        arguments = {
            "spreadsheetUrl": "\n".join(linkedin_urls),
            "emailDiscovery": enable_email_discovery,
        }
        return self.launch_phantom(agent_id, arguments=arguments)

    def launch_sales_nav_export(
        self, search_url: str, max_results: int = 100
    ) -> str:
        """Launch Sales Navigator Search Export phantom."""
        agent_id = os.environ.get("PB_SALES_NAV_EXPORT_AGENT_ID", "")
        arguments = {
            "searchUrl": search_url,
            "numberOfResultsPerLaunch": max_results,
        }
        return self.launch_phantom(agent_id, arguments=arguments)

    def launch_connections_to_emails(self, max_per_day: int = 40) -> str:
        """Extract personal emails from 1st connections.

        40/day on basic LinkedIn, 75/day with Sales Navigator.
        """
        agent_id = os.environ.get("PB_CONNECTIONS_EMAILS_AGENT_ID", "")
        arguments = {
            "numberOfProfilesPerLaunch": max_per_day,
        }
        return self.launch_phantom(agent_id, arguments=arguments)

    def launch_email_finder(self, contacts: list[dict]) -> str:
        """Launch Professional Email Finder phantom.

        Each entry in *contacts* should have ``firstName``, ``lastName``,
        ``companyDomain``.  Uses 1 email credit per lookup.
        """
        from shared.utils.csv_handler import rows_to_csv_text

        agent_id = os.environ.get("PB_EMAIL_FINDER_AGENT_ID", "")
        csv_text = rows_to_csv_text(
            contacts, headers=["firstName", "lastName", "companyDomain"]
        )
        arguments = {"spreadsheetUrl": csv_text}
        return self.launch_phantom(agent_id, arguments=arguments)

    # ------------------------------------------------------------------
    # Email credit tracking
    # ------------------------------------------------------------------

    def get_remaining_email_credits(self) -> int:
        """Return remaining email credits for the current billing period."""
        data = self._request("GET", "/users/fetch")
        email_credits = data.get("emailCredits", {})
        remaining = email_credits.get("remaining", 0)
        logger.info("PhantomBuster email credits remaining: %d", remaining)
        return remaining

    # ------------------------------------------------------------------
    # Slot management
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
