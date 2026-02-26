"""Tests for shared.workflows.retargeting."""

from unittest.mock import patch

import pytest

from shared.workflows.retargeting import run_retargeting_sync


@pytest.fixture
def seeded_store(store):
    """Store with contacts that have personal emails."""
    for i in range(3):
        store.upsert_contact({
            "linkedin_url": f"https://linkedin.com/in/user{i}",
            "first_name": f"User{i}",
            "last_name": "Test",
            "personal_email": f"user{i}@gmail.com",
        })
    # Contact without personal email — should be excluded from export.
    store.upsert_contact({
        "linkedin_url": "https://linkedin.com/in/nopersonal",
        "first_name": "NoPE",
        "corporate_email": "nope@acme.com",
    })
    return store


class TestRunRetargetingSync:
    @pytest.mark.asyncio
    @patch("shared.workflows.retargeting._get_store")
    async def test_exports_all_platforms(self, mock_store_fn, seeded_store):
        mock_store_fn.return_value = seeded_store

        result = await run_retargeting_sync()

        assert result["exported"] == 3
        assert "meta" in result["platforms"]
        assert "linkedin" in result["platforms"]
        assert "google" in result["platforms"]

        # Verify actual CSV content for each platform.
        meta_csv = seeded_store._download_text("retargeting/meta_audience_latest.csv")
        assert "user0@gmail.com" in meta_csv
        assert "fn" in meta_csv  # Meta header

        li_csv = seeded_store._download_text("retargeting/linkedin_audience_latest.csv")
        assert "user1@gmail.com" in li_csv

        google_csv = seeded_store._download_text("retargeting/google_audience_latest.csv")
        assert "user2@gmail.com" in google_csv
        assert "First Name" in google_csv  # Google header

    @pytest.mark.asyncio
    @patch("shared.workflows.retargeting._get_store")
    async def test_no_personal_emails(self, mock_store_fn, store):
        mock_store_fn.return_value = store
        result = await run_retargeting_sync()
        assert result["exported"] == 0
        assert result["reason"] == "no_personal_emails"
