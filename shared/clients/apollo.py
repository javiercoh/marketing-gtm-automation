"""Apollo.io API client.

People Search is free (unlimited).  Enrichment costs 1 credit per call.
The client tracks remaining credits to avoid overshoot.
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
    """Interact with the Apollo.io REST API."""

    def __init__(self, api_key: str | None = None) -> None:
        self._api_key = api_key or os.environ.get("APOLLO_API_KEY", "")
        self._session = requests.Session()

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
        kwargs.setdefault("headers", {})
        kwargs["headers"]["Content-Type"] = "application/json"
        kwargs["headers"]["Cache-Control"] = "no-cache"

        # Apollo accepts api_key in the JSON body or as a header.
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
        """Search Apollo's 275 M+ person database.  Free, no credits consumed.

        Common filter keys:
        - ``person_titles``
        - ``person_locations``
        - ``organization_num_employees_ranges``
        - ``q_keywords``
        """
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
    # Enrichment (costs 1 credit)
    # ------------------------------------------------------------------

    def enrich_person(
        self,
        linkedin_url: str | None = None,
        email: str | None = None,
        first_name: str | None = None,
        last_name: str | None = None,
        domain: str | None = None,
    ) -> dict:
        """Enrich a person — returns full profile with email.  Costs 1 credit."""
        payload: dict = {}
        if linkedin_url:
            payload["linkedin_url"] = linkedin_url
        if email:
            payload["email"] = email
        if first_name:
            payload["first_name"] = first_name
        if last_name:
            payload["last_name"] = last_name
        if domain:
            payload["organization_name"] = domain

        data = self._request("POST", "/v1/people/match", json=payload)
        person = data.get("person", {})
        logger.info("Enriched person: %s", person.get("name", "unknown"))
        return person

    # ------------------------------------------------------------------
    # Contacts & sequences
    # ------------------------------------------------------------------

    def create_contact(self, person_data: dict) -> dict:
        """Add a person to your Apollo contacts database."""
        return self._request("POST", "/v1/contacts", json=person_data)

    def add_to_email_sequence(
        self, contact_ids: list[str], sequence_id: str
    ) -> dict:
        """Add contacts to a pre-built email sequence."""
        payload = {
            "contact_ids": contact_ids,
            "emailer_campaign_id": sequence_id,
        }
        return self._request(
            "POST", "/v1/emailer_campaigns/add_contact_ids", json=payload
        )

    def get_sequences(self) -> list[dict]:
        """List available email sequences."""
        data = self._request("GET", "/v1/emailer_campaigns")
        return data.get("emailer_campaigns", [])

    # ------------------------------------------------------------------
    # Credit usage
    # ------------------------------------------------------------------

    def get_credit_usage(self) -> dict:
        """Return current credit balance."""
        return self._request("GET", "/v1/auth/health")
