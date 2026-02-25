"""Getlate.dev API client.

Supports creating LinkedIn posts with text, images, and auto-first-comments.
Does NOT support polls (manual LinkedIn-only operation).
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

BASE_URL = "https://getlate.dev/api/v1"

_RETRYABLE_STATUSES = {429, 500, 502, 503, 504}


class GetlateError(Exception):
    """Non-retryable Getlate API error."""


class GetlateClient:
    """Interact with the Getlate.dev REST API for LinkedIn posting."""

    def __init__(
        self,
        api_key: str | None = None,
        linkedin_account_id: str | None = None,
    ) -> None:
        self._api_key = api_key or os.environ.get("GETLATE_API_KEY", "")
        self._linkedin_account_id = linkedin_account_id or os.environ.get(
            "GETLATE_LINKEDIN_ACCOUNT_ID", ""
        )
        self._session = requests.Session()
        self._session.headers.update({
            "Authorization": f"Bearer {self._api_key}",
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
            resp.raise_for_status()

        if not resp.ok:
            raise GetlateError(
                f"Getlate {method} {path} → {resp.status_code}: {resp.text}"
            )

        return resp.json() if resp.text else {}

    # ------------------------------------------------------------------
    # Post creation
    # ------------------------------------------------------------------

    def create_linkedin_post(
        self,
        text: str,
        image_url: str | None = None,
        first_comment: str | None = None,
        schedule_time: str | None = None,
        publish_now: bool = False,
    ) -> dict:
        """Create a LinkedIn post via Getlate.

        Parameters
        ----------
        text:
            Post body text (required).
        image_url:
            Publicly accessible image URL (optional).
        first_comment:
            Auto-first-comment text, max 1 250 chars (optional).
        schedule_time:
            ISO 8601 datetime to schedule the post (optional).
        publish_now:
            If ``True``, publish immediately instead of scheduling.
        """
        platform_data: dict = {}
        if first_comment:
            platform_data["firstComment"] = first_comment[:1250]

        payload: dict = {
            "content": text,
            "platforms": [
                {
                    "platform": "linkedin",
                    "accountId": self._linkedin_account_id,
                    "platformSpecificData": platform_data,
                }
            ],
        }

        if image_url:
            payload["mediaItems"] = [{"type": "image", "url": image_url}]

        if schedule_time and not publish_now:
            payload["scheduledFor"] = schedule_time

        if publish_now:
            payload["publishNow"] = True

        data = self._request("POST", "/posts", json=payload)
        logger.info("Getlate post created: %s", data.get("id", "?"))
        return {
            "post_id": data.get("id", ""),
            "status": "published" if publish_now else "scheduled",
        }

    # ------------------------------------------------------------------
    # Status & accounts
    # ------------------------------------------------------------------

    def get_post_status(self, post_id: str) -> dict:
        """Check whether a post was published successfully."""
        return self._request("GET", f"/posts/{post_id}")

    def get_accounts(self) -> list[dict]:
        """List connected social accounts to find the LinkedIn account ID."""
        data = self._request("GET", "/accounts")
        return data.get("accounts", data) if isinstance(data, dict) else data
