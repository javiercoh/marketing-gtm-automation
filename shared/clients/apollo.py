"""Apollo.io API client — v3 (search-only).

People Search is free and unlimited.  Enrichment costs 1 of 100 lifetime
credits — use as LAST RESORT only (engagement_score >= 20).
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

BASE_URL = "https://api.apollo.io"

_RETRYABLE_STATUSES = {429, 500, 502, 503, 504}


class ApolloError(Exception):
    """Non-retryable Apollo API error."""


class ApolloClient:
    """Interact with the Apollo.io REST API (search + emergency enrich only)."""

    def __init__(self, api_key: str | None = None) -> None:
        self._api_key = api_key or os.environ.get("APOLLO_API_KEY", "")
        self._session = requests.Session()

    @retry(
        retry=retry_if_exception_type(requests.HTTPError),
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=2, min=2, max=8),
        reraise=True,
    )
    def _request(self, method: str, path: str, **kwargs) -> dict:
        url = f"{BASE_URL}{path}"
        kwargs.setdefault("headers", {})
        kwargs["headers"]["Content-Type"] = "application/json"
        kwargs["headers"]["Cache-Control"] = "no-cache"

        if method.upper() in ("POST", "PUT", "PATCH"):
            body = kwargs.get("json", {})
            body["api_key"] = self._api_key
            kwargs["json"] = body
        else:
            params = kwargs.get("params", {})
            params["api_key"] = self._api_key
            kwargs["params"] = params

        resp = self._session.request(method, url, **kwargs)

        if resp.status_code in _RETRYABLE_STATUSES:
            resp.raise_for_status()

        if not resp.ok:
            raise ApolloError(
                f"Apollo {method} {path} → {resp.status_code}: {resp.text}"
            )

        return resp.json() if resp.text else {}

    # ------------------------------------------------------------------
    # People Search (FREE — no credits)
    # ------------------------------------------------------------------

    def search_people(
        self,
        filters: dict | None = None,
        page: int = 1,
        per_page: int = 25,
    ) -> list[dict]:
        """Search Apollo's 275 M+ person database.  Free, no credits consumed."""
        payload: dict = {
            "page": page,
            "per_page": per_page,
        }
        if filters:
            payload.update(filters)

        data = self._request("POST", "/v1/mixed_people/search", json=payload)
        people = data.get("people", [])
        logger.info("Apollo search returned %d people (page %d)", len(people), page)
        return people

    # ------------------------------------------------------------------
    # Enrichment — EMERGENCY ONLY (costs 1 of 100 lifetime credits)
    # ------------------------------------------------------------------

    def enrich_person(
        self,
        linkedin_url: str | None = None,
        first_name: str | None = None,
        last_name: str | None = None,
        domain: str | None = None,
    ) -> dict:
        """Enrich a person.  Costs 1 credit.  Use as LAST RESORT only."""
        payload: dict = {}
        if linkedin_url:
            payload["linkedin_url"] = linkedin_url
        if first_name:
            payload["first_name"] = first_name
        if last_name:
            payload["last_name"] = last_name
        if domain:
            payload["organization_name"] = domain

        data = self._request("POST", "/v1/people/match", json=payload)
        person = data.get("person", {})
        logger.info("Apollo emergency enrich: %s", person.get("name", "unknown"))
        return person
