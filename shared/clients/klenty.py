"""Klenty API client.

Handles prospect CRUD, cadence management, and bulk import.
Auth: ``Key`` header.  All paths include ``/user/{username}/``.
"""

from __future__ import annotations

import os

import requests
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from shared.utils.logger import get_logger

logger = get_logger(__name__)

BASE_URL = "https://api.klenty.com/apis/v1"

_RETRYABLE_STATUSES = {429, 500, 502, 503, 504}


class KlentyError(Exception):
    """Non-retryable Klenty API error."""


class KlentyClient:
    """Interact with the Klenty REST API."""

    def __init__(
        self,
        api_key: str | None = None,
        username: str | None = None,
    ) -> None:
        self._api_key = api_key or os.environ.get("KLENTY_API_KEY", "")
        self._username = username or os.environ.get("KLENTY_USERNAME", "")
        self._session = requests.Session()
        self._session.headers.update({
            "Key": self._api_key,
            "Content-Type": "application/json",
        })

    def _user_url(self, path: str) -> str:
        return f"{BASE_URL}/user/{self._username}{path}"

    @retry(
        retry=retry_if_exception_type(requests.HTTPError),
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=2, min=2, max=8),
        reraise=True,
    )
    def _request(self, method: str, url: str, **kwargs) -> dict:
        resp = self._session.request(method, url, **kwargs)

        if resp.status_code in _RETRYABLE_STATUSES:
            resp.raise_for_status()

        if not resp.ok:
            raise KlentyError(
                f"Klenty {method} {url} → {resp.status_code}: {resp.text}"
            )

        return resp.json() if resp.text else {}

    # ------------------------------------------------------------------
    # Prospect CRUD
    # ------------------------------------------------------------------

    def create_prospect(self, data: dict) -> dict:
        """Create (or upsert) a prospect.  *data* must include ``Email``."""
        url = self._user_url("/prospects")
        return self._request("POST", url, json=data)

    def update_prospect(self, email: str, data: dict) -> dict:
        """Update a prospect (same endpoint, upserts by email)."""
        data["Email"] = email
        return self.create_prospect(data)

    def get_prospect(self, email: str) -> dict:
        """Fetch a prospect by email."""
        url = self._user_url("/prospects")
        return self._request("GET", url, params={"email": email})

    def get_prospect_status(self, email: str) -> dict:
        """Return cadence/prospect status for *email*."""
        url = self._user_url("/prospect-status")
        return self._request("GET", url, params={"id": email})

    # ------------------------------------------------------------------
    # Cadence management
    # ------------------------------------------------------------------

    def start_cadence(self, email: str, cadence_name: str) -> dict:
        """Start a cadence for a prospect."""
        url = self._user_url("/startCadence")
        return self._request("POST", url, json={
            "Email": email,
            "cadenceName": cadence_name,
        })

    def stop_cadence(self, email: str, cadence_name: str | None = None) -> dict:
        """Stop a cadence for a prospect (all cadences if *cadence_name* is None)."""
        url = self._user_url("/stopCadence")
        payload: dict = {"Email": email}
        if cadence_name:
            payload["cadenceName"] = cadence_name
        return self._request("POST", url, json=payload)

    def get_cadences(self) -> list[dict]:
        """List all team cadences."""
        url = self._user_url("/team/cadences")
        data = self._request("GET", url)
        return data if isinstance(data, list) else data.get("cadences", [])

    def get_cadence_metrics(
        self, cadence_name: str, start_date: str, end_date: str
    ) -> dict:
        """Return metrics for a cadence over a date range."""
        url = self._user_url("/cadence/metrics")
        return self._request("POST", url, json={
            "cadenceName": cadence_name,
            "startDate": start_date,
            "endDate": end_date,
        })

    # ------------------------------------------------------------------
    # Bulk operations
    # ------------------------------------------------------------------

    def import_prospects_to_list(
        self, contacts: list[dict], list_name: str
    ) -> dict:
        """Add multiple prospects to a Klenty list.

        If the list is linked to a cadence, prospects auto-start.
        """
        url = self._user_url("/prospects")
        results = []
        for c in contacts:
            c["List"] = list_name
            result = self._request("POST", url, json=c)
            results.append(result)
        return {"imported": len(results), "results": results}
