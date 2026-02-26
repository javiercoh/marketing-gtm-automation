"""Hunter.io API client.

Backup email finder (waterfall step 2).  Free tier: 25 searches/mo,
50 verifications/mo.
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

BASE_URL = "https://api.hunter.io/v2"

_RETRYABLE_STATUSES = {429, 500, 502, 503, 504}


class HunterError(Exception):
    """Non-retryable Hunter.io API error."""


class HunterClient:
    """Interact with the Hunter.io REST API."""

    def __init__(self, api_key: str | None = None) -> None:
        self._api_key = api_key or os.environ.get("HUNTER_API_KEY", "")
        self._session = requests.Session()

    @retry(
        retry=retry_if_exception_type(requests.HTTPError),
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=2, min=2, max=8),
        reraise=True,
    )
    def _request(self, method: str, path: str, **kwargs) -> dict:
        url = f"{BASE_URL}{path}"
        params = kwargs.pop("params", {})
        params["api_key"] = self._api_key
        resp = self._session.request(method, url, params=params, **kwargs)

        if resp.status_code in _RETRYABLE_STATUSES:
            resp.raise_for_status()

        if not resp.ok:
            raise HunterError(
                f"Hunter {method} {path} → {resp.status_code}: {resp.text}"
            )

        return resp.json() if resp.text else {}

    def find_email(
        self, first_name: str, last_name: str, domain: str
    ) -> dict:
        """Find a corporate email by name + domain.

        Returns dict with ``email``, ``score``, ``position``, ``company``.
        Score > 90 = high confidence.  Costs 1 search credit.
        """
        data = self._request("GET", "/email-finder", params={
            "domain": domain,
            "first_name": first_name,
            "last_name": last_name,
        })
        result = data.get("data", {})
        logger.info(
            "Hunter find_email: %s@%s → %s (score %s)",
            first_name, domain, result.get("email"), result.get("score"),
        )
        return result

    def verify_email(self, email: str) -> dict:
        """Verify deliverability of an email.

        Returns dict with ``result`` (deliverable|undeliverable|risky) and ``score``.
        Costs 1 verification credit.
        """
        data = self._request("GET", "/email-verifier", params={"email": email})
        result = data.get("data", {})
        logger.info("Hunter verify: %s → %s", email, result.get("result"))
        return result

    def get_account_info(self) -> dict:
        """Return account info including remaining credits."""
        data = self._request("GET", "/account")
        return data.get("data", {})
